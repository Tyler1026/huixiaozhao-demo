"""Real PostgreSQL fences: source/index/auth must be one committed view."""
import copy
import json
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from backend import auth, storage, sync_poll_index as index
from backend.sync_transaction import PostgresSession, postgres_session
from test_auth_http import HttpFixture
from test_sync_poll_index import CONFIG, fixture


@unittest.skipUnless(os.environ.get('HXZ_TEST_DATABASE_URL'), 'isolated PostgreSQL CI fixture only')
class PostgresPollIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2
        url = os.environ['HXZ_TEST_DATABASE_URL']
        assert urlsplit(url).hostname in ('127.0.0.1', 'localhost')
        assert urlsplit(url).path == '/report_ci'
        cls.driver, cls.url = psycopg2, url
        cls.base, cls.admin, cls.member = fixture()

    def connect(self):
        return self.driver.connect(self.url, connect_timeout=3)

    def setUp(self):
        self.state = copy.deepcopy(self.base)
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('CREATE TABLE IF NOT EXISTS sync_data(id INTEGER PRIMARY KEY,data TEXT NOT NULL,updated_at TIMESTAMP DEFAULT NOW())')
                cursor.execute('CREATE TABLE IF NOT EXISTS sync_history(ts BIGINT PRIMARY KEY,data TEXT NOT NULL,created_at TIMESTAMP DEFAULT NOW())')
                index.initialize(cursor)
                cursor.execute('DELETE FROM sync_poll_auth')
                cursor.execute('UPDATE sync_poll_meta SET projection_revision=NULL,payload=NULL,format=NULL,auth_version=NULL WHERE id=1')
                cursor.execute('INSERT INTO sync_data(id,data) VALUES(1,%s) ON CONFLICT(id) DO UPDATE SET data=EXCLUDED.data',
                               (json.dumps(self.state),))
        self.assertTrue(index.initialize_database(connect=self.connect))
        self.assertTrue(index.configuration_status()['startup_projection_ready'])

    def row(self):
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT revision,projection_revision,payload,progress_version FROM sync_poll_meta WHERE id=1')
                return cursor.fetchone()

    def save(self, state, *, maintain=True):
        with PostgresSession(self.connect, lambda _: None,
                poll_index=index.maintain_optional if maintain else None) as session:
            self.assertTrue(session.write(json.dumps(state)))

    def read(self, headers=None, since=''):
        return index.read_admin_status(headers or self.admin, CONFIG, since, connect=self.connect)

    def test_steady_poll_does_not_read_source_parse_payload_or_take_workspace_lock(self):
        before = self.row()
        with patch.object(index, '_source', side_effect=AssertionError('whole store read')), \
             patch.object(index, 'build_projection', side_effect=AssertionError('whole store parse')):
            result = self.read(since=json.loads(before[2])['version'])
        self.assertFalse(result['changed'])
        self.assertEqual(self.row(), before)
        self.assertEqual(result['requests'][0]['done'], 1)

    def test_progress_changes_are_current_without_invalidating_business_data(self):
        original = self.row()
        self.state['REPORT_REQUESTS'][0].update(done=2, status='paused', step='saved checkpoint')
        self.save(self.state)
        current = self.row()
        self.assertEqual(current[0], current[1])
        self.assertNotEqual(current[3], original[3])
        result = self.read(since=json.loads(original[2])['version'])
        self.assertFalse(result['changed'])
        self.assertEqual(result['requests'][0]['status'], 'paused')
        self.assertEqual(result['requests'][0]['done'], 2)

    def test_legacy_sql_writer_invalidates_and_next_read_repairs_the_projection(self):
        version = json.loads(self.row()[2])['version']
        self.state['PROJECTS']['project-a']['new_material'] = 'saved by an older writer'
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('UPDATE sync_data SET data=%s WHERE id=1', (json.dumps(self.state),))
        self.assertNotEqual(*self.row()[:2])
        result = self.read(since=version)
        self.assertTrue(result['changed'])
        self.assertEqual(*self.row()[:2])
        with patch.object(index, '_source', side_effect=AssertionError('repaired index was not reused')):
            self.assertFalse(self.read(since=result['version'])['changed'])

    def test_older_repair_cannot_overwrite_a_newer_committed_projection(self):
        old_revision = self.row()[0]
        old_payload, old_auth = index.build_projection(self.state)
        self.state['PROJECTS']['project-a']['new_material'] = 'newer committed data'
        self.save(self.state)
        expected = self.row()
        self.assertFalse(index.repair(self.connect, old_revision, old_payload, old_auth))
        self.assertEqual(self.row(), expected)

    def test_failed_projection_keeps_source_save_and_fences_stale_auth_and_payload(self):
        version = json.loads(self.row()[2])['version']
        self.state['PROJECTS']['project-a']['new_material'] = 'must still save'
        with patch.object(index, 'build_projection', side_effect=ValueError('offline projection fault')):
            self.save(self.state)
        self.assertNotEqual(*self.row()[:2])
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT data FROM sync_data WHERE id=1')
                self.assertEqual(json.loads(cursor.fetchone()[0]), self.state)
        self.assertTrue(self.read(since=version)['changed'])
        self.assertEqual(*self.row()[:2])

    def test_rollback_hides_both_index_and_source_and_committed_logout_is_immediate(self):
        before = self.row()
        state = copy.deepcopy(self.state)
        state['AUTH_SESSIONS'] = {}
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute('UPDATE sync_data SET data=%s WHERE id=1', (json.dumps(state),))
                index.maintain_optional(cursor, json.dumps(state))
                self.assertEqual(self.read()['requests'][0]['id'], 'rrfixture')
            connection.rollback()
        finally:
            connection.close()
        self.assertEqual(self.row(), before)
        self.save(state)
        with patch.object(index, '_source', side_effect=AssertionError('revoked session fell back')):
            with self.assertRaises(auth.AuthError) as error:
                self.read()
        self.assertEqual(error.exception.status, 401)

    def test_delete_truncate_and_restore_do_not_reuse_old_auth_or_versions(self):
        for sql in ('DELETE FROM sync_data WHERE id=1', 'TRUNCATE sync_data'):
            with self.subTest(sql=sql):
                old_revision = self.row()[0]
                with self.connect() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(sql)
                self.assertGreater(self.row()[0], old_revision)
                with self.assertRaises(auth.AuthError) as error:
                    self.read()
                self.assertEqual(error.exception.status, 401)
                self.state['RESET_GEN'] += '-reset'
                with self.connect() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute('INSERT INTO sync_data(id,data) VALUES(1,%s)', (json.dumps(self.state),))
                result = self.read()
                self.assertEqual(result['resetGen'], self.state['RESET_GEN'])
                self.assertEqual(*self.row()[:2])

    def test_corrupt_payload_and_older_projection_format_recover_without_false_unchanged(self):
        for update in ("payload='broken-json'", 'format=0'):
            with self.connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute('UPDATE sync_poll_meta SET ' + update + ' WHERE id=1')
            self.assertEqual(self.read()['requests'][0]['id'], 'rrfixture')
            self.assertEqual(*self.row()[:2])

    def test_shadow_and_off_modes_remain_reversible_after_new_data_is_saved(self):
        for mode in ('shadow', 'off'):
            with self.subTest(mode=mode):
                self.state['PROJECTS']['project-a']['mode-note'] = mode
                with patch.dict('os.environ', {'HXZ_LIGHT_SYNC_MODE': mode}):
                    self.save(self.state)
                    self.assertIsNone(self.read())
                result = self.read()
                self.assertEqual(result['version'], index.build_projection(self.state)[0]['version'])
                self.assertEqual(*self.row()[:2])

    def test_actual_http_handler_bypasses_generic_whole_state_load_but_enforces_scope(self):
        with HttpFixture() as http:
            http.ns['_PG_AVAIL'], http.ns['DATABASE_URL'] = True, 'isolated-fixture-only'
            http.ns['_db_get'] = Mock(side_effect=AssertionError('generic whole-state loader ran'))
            with patch.object(index, '_connect', self.connect):
                status, _, raw = http.request('GET', '/api/admin/sync-status', cookie=self.admin['Cookie'])
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(raw)['requests'][0]['id'], 'rrfixture')
                for cookie, expected in ((None, 401), ('hxz_session=forged', 401),
                                         (self.member['Cookie'], 403)):
                    status, _, body = http.request('GET', '/api/admin/sync-status', cookie=cookie)
                    self.assertEqual(status, expected)
                    self.assertNotIn('rrfixture', body.decode())
            http.ns['_db_get'].assert_not_called()

    def test_large_report_payload_never_travels_through_a_steady_status_query(self):
        self.state['REPORT_REQUESTS'][0]['files'][0]['b64'] = 'RklYVFVSRQ==' * 250000
        self.state['PROJECTS']['project-a']['large_material'] = 'offline-material ' * 100000
        self.save(self.state)
        sql = []
        test = self
        class Cursor:
            def __init__(self, raw): self.raw = raw
            def execute(self, statement, values=()):
                sql.append(statement)
                if 'sync_data' in statement or '::jsonb' in statement or 'FOR UPDATE' in statement:
                    raise AssertionError('poll accessed or locked the full store')
                return self.raw.execute(statement, values)
            def fetchone(self): return self.raw.fetchone()
            def close(self): self.raw.close()
        class Connection:
            def __init__(self): self.raw = test.connect()
            def cursor(self): return Cursor(self.raw.cursor())
            def close(self): self.raw.close()
        result = index.read_admin_status(self.admin, CONFIG, connect=Connection)
        self.assertLess(len(json.dumps(result)), 10000)
        self.assertTrue(any('FROM sync_poll_meta' in item for item in sql))

    def test_production_session_factory_maintains_projection_before_acknowledgement(self):
        self.state['PROJECTS']['project-a']['factory-note'] = 'production transaction adapter'
        with patch.object(storage, 'psycopg2', self.driver, create=True), \
             patch.object(storage, 'DATABASE_URL', self.url):
            with postgres_session() as session:
                self.assertTrue(session.write(json.dumps(self.state)))
        self.assertEqual(*self.row()[:2])
        self.assertEqual(self.read()['version'], index.build_projection(self.state)[0]['version'])


if __name__ == '__main__':
    unittest.main()
