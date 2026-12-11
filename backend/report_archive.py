"""Recoverable admin-only task cleanup; never deletes reports or knowledge."""
import json
import time

from .auth import AuthError, require_session
from .auth_routes import check_origin, error_response, require_admin, respond
from .sync_transport import PROGRESS_FIELDS


def change_archive(body, state, principal, store, *, now=None):
    from report_service.website_queue import ENGINE, TENANT, report_id, valid_request

    require_admin(principal)
    if (not isinstance(body, dict) or type(body.get('archived')) is not bool
            or not isinstance(body.get('items'), list) or not 1 <= len(body['items']) <= 20):
        raise AuthError(400, 'invalid_report_request', '归档参数无效')
    archived = body['archived']
    selected, seen = [], set()
    # Validate the entire selection before touching any row.
    for item in body['items']:
        if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                or item['id'] in seen or type(item.get('version')) is not int
                or not 0 <= item['version'] < 2**53 - 1):
            raise AuthError(400, 'invalid_report_request', '归档参数无效')
        seen.add(item['id'])
        matches = [r for r in state.get('REPORT_REQUESTS', [])
                   if isinstance(r, dict) and r.get('id') == item['id']]
        if len(matches) != 1 or not valid_request(matches[0]) or matches[0].get('engine') != ENGINE:
            raise AuthError(404, 'report_not_found', '未找到对应的独立报告任务')
        row = matches[0]
        version = row.get('archiveVersion', 0)
        identity_matches = all(item.get(k) == row.get(k) for k in ('province', 'city', 'ts', 'status'))
        repeated = version == item['version'] + 1 and row.get('archived', False) is archived
        if (not identity_matches or (version != item['version'] and not repeated)
                or row.get('status') not in ('draft_ready', 'cancelled')
                or row.get('pushed') or row.get('pushRequested') or row.get('files')):
            raise AuthError(409, 'report_state_changed', '任务状态已变化，完整报告和已发布报告不能归档，请刷新列表')
        if archived and not repeated:
            native = store.policy_status(TENANT, report_id(row['id']))
            if not native or native.get('status') != row['status']:
                raise AuthError(409, 'report_state_changed', '执行状态已变化，请刷新列表后重试')
        selected.append((row, version, repeated))
    timestamp = int(time.time() * 1000) if now is None else now
    for row, version, repeated in selected:
        if repeated or row.get('archived', False) is archived:
            continue
        event = dict(version=version + 1, archived=archived, at=timestamp, by=principal['user'])
        row.update(archived=archived, archiveVersion=version + 1,
                   archivedAt=timestamp, archivedBy=principal['user'])
        row.setdefault('archiveHistory', []).append(event)
    return {'ok': True, 'requests': [
        {key: row[key] for key in PROGRESS_FIELDS if key in row}
        for row, _, _ in selected]}


def handle_archive(handler, raw, session_factory, admin_config, store):
    try:
        check_origin(handler.headers)
        if len(raw) > 16 * 1024:
            raise AuthError(413, 'request_too_large', '请求内容过大')
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            raise AuthError(400, 'invalid_json', '请求格式不正确') from None
        with session_factory() as session:
            state = json.loads(session.read())
            principal = require_session(handler.headers, state, admin_config=admin_config)
            result = change_archive(body, state, principal, store)
            if not session.write(json.dumps(state, ensure_ascii=False, allow_nan=False)):
                raise AuthError(503, 'storage_unavailable', '尚未保存，请重试')
        return respond(handler, 200, result)
    except AuthError as error:
        return error_response(handler, error)
    except Exception:
        return error_response(handler, AuthError(503, 'storage_unavailable', '暂时无法确认归档结果，请刷新列表'))
