"""Durable, revision-fenced admin polling projection; legacy reads are fallback.

The trigger only invalidates. Writers publish a projection in their transaction.
An old/external writer therefore cannot make a stale projection appear current.
Private per-session auth slices never enter the public progress payload.
"""
import copy
import hashlib
import json
import os
import re
import threading
import time

from .auth import AuthError, _cookie_token, _token_digest, require_session

FORMAT = 2  # Includes task-specific failure diagnostics in incremental progress.
_SCHEMA_READY = False
_STARTUP_READY = False
_warn_lock = threading.Lock()
_last_warning = 0


def mode(environ=None):
    value = (os.environ if environ is None else environ).get('HXZ_LIGHT_SYNC_MODE', 'on')
    return value if value in ('on', 'shadow', 'off') else 'off'


def configuration_status():
    return {'mode': mode(), 'schema_initialized': _SCHEMA_READY,
            'startup_projection_ready': _STARTUP_READY}


def _warning():
    global _last_warning
    with _warn_lock:
        now = time.monotonic()
        if now - _last_warning >= 60:
            _last_warning = now
            print('[sync-poll] legacy_fallback', flush=True)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _hash(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def build_projection(state):
    from .access_control import scoped_sync_view
    from .sync_transport import compact_view, status_view
    if not isinstance(state, dict):
        raise ValueError('invalid sync state')
    visible = scoped_sync_view(state, {'scope': 'admin'})
    upload_map = visible.get('UPLOADS')
    for uploads in (upload_map.values() if isinstance(upload_map, dict) else []):
        if isinstance(uploads, list):
            for upload in uploads:
                if isinstance(upload, dict):
                    upload.pop('dataUrl', None)
    payload = status_view(compact_view(visible))
    payload.pop('changed')
    auth = {}
    sessions = state.get('AUTH_SESSIONS') or {}
    if not isinstance(sessions, dict):
        raise ValueError('invalid sessions')
    for digest, entry in sessions.items():
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest) or not isinstance(entry, dict):
            continue
        # Keep the complete authority records for this one session/account.
        # Future revocation fields must not be lost through a stale allowlist.
        private = {'AUTH_SESSIONS': {digest: copy.deepcopy(entry)}}
        source, user = entry.get('source'), entry.get('user')
        if source in ('USER_PROFILES', 'CITY_ACCOUNTS') and isinstance(user, str):
            table = state.get(source) or {}
            if not isinstance(table, dict):
                raise ValueError('invalid accounts')
            # Preserve ambiguous case variants: require_session must still deny.
            private[source] = {key: copy.deepcopy(record) for key, record in table.items()
                if isinstance(key, str) and key.strip().casefold() == user}
        auth[digest] = private
    return payload, auth


def initialize(cursor):
    """Additive schema, serialized once per database; no payload backfill in DDL."""
    cursor.execute('SELECT pg_advisory_xact_lock(725490185330)')
    cursor.execute('''CREATE TABLE IF NOT EXISTS sync_poll_meta (
        id INTEGER PRIMARY KEY CHECK(id=1), revision BIGINT NOT NULL DEFAULT 0,
        projection_revision BIGINT, format INTEGER, payload TEXT,
        progress_version TEXT, auth_version TEXT)''')
    cursor.execute('INSERT INTO sync_poll_meta(id) VALUES(1) ON CONFLICT(id) DO NOTHING')
    cursor.execute('''CREATE TABLE IF NOT EXISTS sync_poll_auth (
        digest TEXT PRIMARY KEY, state TEXT NOT NULL)''')
    cursor.execute('''CREATE OR REPLACE FUNCTION public.hxz_poll_invalidate()
        RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
        BEGIN
            INSERT INTO public.sync_poll_meta(id,revision) VALUES(1,1)
            ON CONFLICT(id) DO UPDATE SET revision=sync_poll_meta.revision+1;
            RETURN NULL;
        END; $$''')
    cursor.execute('''DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='hxz_poll_rows'
                       AND tgrelid='sync_data'::regclass) THEN
            CREATE TRIGGER hxz_poll_rows AFTER INSERT OR UPDATE OR DELETE ON sync_data
                FOR EACH ROW EXECUTE FUNCTION public.hxz_poll_invalidate();
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='hxz_poll_truncate'
                       AND tgrelid='sync_data'::regclass) THEN
            CREATE TRIGGER hxz_poll_truncate AFTER TRUNCATE ON sync_data
                FOR EACH STATEMENT EXECUTE FUNCTION public.hxz_poll_invalidate();
        END IF;
        END; $$''')


def _store(cursor, revision, payload, auth):
    cursor.execute('SELECT revision,auth_version FROM sync_poll_meta WHERE id=1 FOR UPDATE')
    row = cursor.fetchone()
    if not row or row[0] != revision:
        return False
    auth_version = _hash(auth)
    if row[1] != auth_version:
        cursor.execute('DELETE FROM sync_poll_auth')
        if auth:
            cursor.executemany('INSERT INTO sync_poll_auth(digest,state) VALUES(%s,%s)',
                               [(key, _json(value)) for key, value in auth.items()])
    cursor.execute('''UPDATE sync_poll_meta SET projection_revision=%s,format=%s,
        payload=%s,progress_version=%s,auth_version=%s WHERE id=1 AND revision=%s''',
        (revision, FORMAT, _json(payload), _hash(payload['requests']), auth_version, revision))
    return cursor.rowcount == 1


def maintain_optional(cursor, raw):
    """Called after the original UPDATE and before commit. Never hide invalidation."""
    if mode() == 'off':
        return
    cursor.execute('SAVEPOINT hxz_poll_projection')
    try:
        cursor.execute('SELECT revision FROM sync_poll_meta WHERE id=1')
        row = cursor.fetchone()
        if not row or type(row[0]) is not int:
            raise ValueError('index unavailable')
        payload, auth = build_projection(json.loads(raw))
        if not _store(cursor, row[0], payload, auth):
            raise ValueError('index revision changed')
        cursor.execute('RELEASE SAVEPOINT hxz_poll_projection')
    except Exception:
        # The source revision was bumped before this savepoint. Rolling back
        # only the projection keeps it visibly stale; normal saving can finish.
        cursor.execute('ROLLBACK TO SAVEPOINT hxz_poll_projection')
        cursor.execute('RELEASE SAVEPOINT hxz_poll_projection')
        _warning()


def _connect():
    from . import storage
    return storage.psycopg2.connect(storage.DATABASE_URL, connect_timeout=10)


def _read(connect, sql, parameters=()):
    connection = cursor = None
    try:
        connection = connect()
        cursor = connection.cursor()
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        cursor.execute('SET TRANSACTION READ ONLY')
        cursor.execute(sql, parameters)
        return cursor.fetchone()
    finally:
        try:
            if cursor:
                cursor.close()
        finally:
            if connection:
                connection.close()


def _index(connect, digest):
    # One statement gives the payload and current session the same MVCC view.
    return _read(connect, '''SELECT m.revision,m.projection_revision,m.format,m.payload,a.state
        FROM sync_poll_meta m LEFT JOIN sync_poll_auth a ON a.digest=%s WHERE m.id=1''', (digest,))


def _source(connect):
    return _read(connect, '''SELECT m.revision,COALESCE(d.data,'{}')
        FROM sync_poll_meta m LEFT JOIN sync_data d ON d.id=1 WHERE m.id=1''')


def repair(connect, revision, payload, auth):
    connection = cursor = None
    try:
        connection = connect()
        cursor = connection.cursor()
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        if not _store(cursor, revision, payload, auth):
            return False
        connection.commit()
        return True
    finally:
        try:
            if cursor:
                cursor.close()
        finally:
            if connection:
                connection.close()


def _payload(value, since):
    if (not isinstance(value, dict) or value.get('ok') is not True
            or not isinstance(value.get('version'), str)
            or not isinstance(value.get('requests'), list) or 'resetGen' not in value):
        raise ValueError('invalid projection')
    return dict(value, changed=value['version'] != since)


def read_admin_status(headers, admin_config, since='', *, connect=None):
    """None means run the original route. Auth failures remain failures."""
    if mode() != 'on':
        return None
    from .auth_routes import require_admin
    digest = _token_digest(_cookie_token(headers, None))
    if digest is None:
        require_session(headers, {}, admin_config=admin_config)
    connect = connect or _connect
    try:
        row = _index(connect, digest)
    except Exception:
        _warning()
        return None
    if row and row[0] == row[1] and row[2] == FORMAT:
        try:
            result = _payload(json.loads(row[3]), since)
            private = json.loads(row[4]) if row[4] is not None else {}
            if not isinstance(private, dict):
                raise ValueError('invalid auth projection')
        except (ValueError, TypeError):
            pass
        else:
            principal = require_session(headers, private, admin_config=admin_config)
            require_admin(principal)
            return result
    # Initial backfill, old writers, reset, and corrupt/version-mismatched
    # projections all use an authoritative source snapshot, not a guessed 304.
    try:
        source = _source(connect)
        if not source:
            return None
        revision, raw = source
        state = json.loads(raw)
    except Exception:
        _warning()
        return None
    principal = require_session(headers, state, admin_config=admin_config)
    require_admin(principal)
    try:
        payload, auth = build_projection(state)
    except Exception:
        _warning()
        return None
    try:
        repair(connect, revision, payload, auth)
    except Exception:
        _warning()
    return _payload(payload, since)


def initialize_database(*, connect=None):
    """Optional startup migration/backfill. Any failure preserves legacy reads."""
    global _SCHEMA_READY, _STARTUP_READY
    _SCHEMA_READY = _STARTUP_READY = False
    if mode() == 'off':
        return False
    connect = connect or _connect
    connection = cursor = None
    try:
        connection = connect()
        cursor = connection.cursor()
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        initialize(cursor)
        connection.commit()
        _SCHEMA_READY = True
    except Exception:
        _warning()
        return False
    finally:
        try:
            if cursor:
                cursor.close()
        finally:
            if connection:
                connection.close()
    try:
        row = _index(connect, '')
        if row and row[0] == row[1] and row[2] == FORMAT:
            _STARTUP_READY = True
        else:
            revision, raw = _source(connect)
            payload, auth = build_projection(json.loads(raw))
            _STARTUP_READY = repair(connect, revision, payload, auth)
    except Exception:
        _warning()
    return _SCHEMA_READY
