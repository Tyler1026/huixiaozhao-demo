"""Small HTTP boundary for server-owned accounts, sessions and invitations."""
import gzip
import json
import math
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit

from .auth import (AuthError, SESSION_COOKIE_NAME, SESSION_TTL_SECONDS,
                   handle_auth, require_session, session_cookie_scope)
from .admin_invites import manage_invite, manage_monthly_report, remove_member


def _accepts_gzip(headers):
    value = headers.get('Accept-Encoding', '')
    if not isinstance(value, str):
        return False
    accepted = {}
    for item in value.lower().split(','):
        parts = item.strip().split(';')
        coding = parts[0].strip()
        if coding not in ('gzip', '*'):
            continue
        quality = 1.0
        for parameter in parts[1:]:
            name, separator, raw = parameter.strip().partition('=')
            if name == 'q':
                try:
                    value = float(raw) if separator else 0
                except ValueError:
                    value = 0
                quality = min(quality, value if math.isfinite(value) and 0 <= value <= 1 else 0)
        accepted[coding] = min(accepted.get(coding, 1), quality)
    return accepted.get('gzip', accepted.get('*', 0)) > 0


def respond(handler, status, value, *, cookie=None, extra_headers=None):
    data = json.dumps(value, ensure_ascii=False).encode()
    compressed = False
    if len(data) >= 1024 and _accepts_gzip(getattr(handler, 'headers', {})):
        packed = gzip.compress(data, compresslevel=1, mtime=0)
        if len(packed) < len(data):
            data, compressed = packed, True
    handler.send_response(status)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')
    handler.send_header('Content-Length', str(len(data)))
    if compressed:
        handler.send_header('Content-Encoding', 'gzip')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Vary', 'Cookie, Accept-Encoding, X-HXZ-Report-Client, X-HXZ-Sync-View, Sec-Fetch-Site, Sec-Fetch-Dest, Sec-Fetch-Mode')
    for name, header_value in (extra_headers or {}).items():
        handler.send_header(name, header_value)
    if cookie:
        handler.send_header('Set-Cookie', cookie)
    handler.cors()
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        # The browser can close after a committed operation. The lost reply
        # does not reverse that operation or permit a second error response.
        return


def error_response(handler, error):
    return respond(handler, error.status,
                   {'ok': False, 'error': error.code, 'message': error.message})


def check_origin(headers):
    if headers.get('Sec-Fetch-Site', '').lower() == 'cross-site':
        raise AuthError(403, 'cross_site_request', '请从本站页面提交')
    origin = headers.get('Origin')
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            raise AuthError(403, 'cross_site_request', '请从本站页面提交') from None
        if (parsed.scheme not in ('http', 'https') or parsed.username or parsed.password
                or parsed.netloc.lower() != headers.get('Host', '').lower()
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
            raise AuthError(403, 'cross_site_request', '请从本站页面提交')


def parse_body(raw):
    if len(raw) > 64 * 1024:
        raise AuthError(413, 'request_too_large', '请求内容过大')
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        raise AuthError(400, 'invalid_json', '请求格式不正确') from None
    if not isinstance(body, dict):
        raise AuthError(400, 'invalid_json', '请求格式不正确')
    return body


def session_cookie(token='', *, secure=True, clear=False, scope=''):
    cookie = SimpleCookie()
    name = SESSION_COOKIE_NAME + '_' + scope if scope else SESSION_COOKIE_NAME
    cookie[name] = token
    item = cookie[name]
    item['path'] = '/'
    item['httponly'] = True
    item['samesite'] = 'Strict'
    item['max-age'] = 0 if clear else SESSION_TTL_SECONDS
    if secure:
        item['secure'] = True
    return item.OutputString()


def load_state(use_database, read, file_path):
    try:
        if use_database:
            raw = read()
            if raw is None:
                raise OSError()
        else:
            try:
                with open(file_path, encoding='utf-8') as source:
                    raw = source.read()
            except FileNotFoundError:
                raw = '{}'
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except Exception:
        raise AuthError(503, 'storage_unavailable', '账户服务暂不可用，请稍后重试') from None


_OPERATIONS = {
    ('GET', '/api/auth/session'): 'session',
    ('POST', '/api/auth/login'): 'login',
    ('POST', '/api/auth/register'): 'register',
    ('POST', '/api/auth/logout'): 'logout',
    ('POST', '/api/auth/invite/validate'): 'validate_invite',
    ('POST', '/api/auth/join'): 'join',
    ('POST', '/api/auth/workspace'): 'switch_workspace',
}


def dispatch_auth(handler, method, path, raw, session_factory, *, admin_config=None, secure=True):
    """Return True for handled auth/admin requests, including safe failures."""
    operation = _OPERATIONS.get((method, path))
    admin_actions = {'/api/admin/invites': manage_invite,
                     '/api/admin/city-workspaces': manage_monthly_report,
                     '/api/auth/members': remove_member}
    admin_action = method == 'POST' and path in admin_actions
    if operation is None and not admin_action:
        if path.startswith('/api/auth/') or path in admin_actions:
            respond(handler, 405, {'ok': False, 'error': 'method_not_allowed', 'message': '请求方式不支持'})
            return True
        return False
    try:
        if method == 'POST':
            check_origin(handler.headers)
        body = parse_body(raw) if method == 'POST' else {}
        if admin_action:
            try:
                with session_factory() as session:
                    action = admin_actions[path]
                    result = action(body, session, headers=handler.headers, admin_config=admin_config)
            except AuthError:
                raise
            except Exception:
                raise AuthError(503, 'storage_unavailable', '尚未保存，请稍后重试') from None
        else:
            factory = (getattr(handler, '_account_read_session', session_factory)
                       if operation in ('session', 'me', 'validate_invite', 'validate-invite') else session_factory)
            result = handle_auth(operation, body, factory, headers=handler.headers,
                                 admin_config=admin_config)
        result = dict(result)
        token = result.pop('session_token', None)
        result.pop('expires_at', None)
        if 'auth' in result:
            result['authenticated'] = True
        scope = session_cookie_scope(handler.headers)
        cookie = (session_cookie(clear=True, secure=secure, scope=scope) if operation == 'logout' else
                  session_cookie(token, secure=secure, scope=scope) if token else None)
        respond(handler, 200, result, cookie=cookie)
    except AuthError as error:
        error_response(handler, error)
    return True


def require_admin(principal):
    if principal.get('scope') != 'admin':
        raise AuthError(403, 'admin_required', '此操作需要管理端权限')


def require_download_session(headers, state, path, admin_config=None):
    """An explicit workbench hint selects a cookie, never grants access.

    Download managers may omit Referer. Only report-file GET uses this hint;
    the actual opaque session, expiry and current admin credentials remain
    mandatory. A project session cannot become an administrator via the URL.
    """
    scope = parse_qs(urlsplit(path).query, keep_blank_values=True).get('downloadScope')
    if scope is None:
        return require_session(headers, state, admin_config=admin_config)
    if scope != ['admin']:
        raise AuthError(400, 'invalid_download_scope', '下载工作台参数不正确')
    principal = require_session(headers, state, admin_config=admin_config, cookie_scope='admin')
    require_admin(principal)
    return principal


def sync_guard(headers, admin_config, access_guard, report_guard):
    """Recheck the live session inside the same lock used to merge the snapshot."""
    def guard(raw, state):
        principal = require_session(headers, state, admin_config=admin_config)
        if b'_hxzReportFile' in raw:
            from .access_control import scoped_sync_view
            from .sync_transport import restore_file_payloads
            raw = restore_file_payloads(raw, scoped_sync_view(state, principal))
        return report_guard(access_guard(raw, state, principal), state)
    return guard
