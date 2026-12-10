import base64
import json
import unittest

from backend import auth
from test_auth import MemoryStore
from test_auth_http import HttpFixture, ADMIN_PASSWORD, PASSWORD


class SyncTransportHttpTests(unittest.TestCase):
    def setUp(self):
        self.http = HttpFixture().__enter__()
        self.addCleanup(self.http.__exit__)
        memory = MemoryStore(self.http.state())
        config = auth.AdminConfig('offline-admin', ADMIN_PASSWORD)
        admin = auth.handle_auth('login', {'username': 'offline-admin', 'password': ADMIN_PASSWORD},
                                 memory.factory, admin_config=config)
        user = auth.handle_auth('register', {'username': 'fixture-member', 'password': PASSWORD,
            'inviteCode': 'TEAM_A'}, memory.factory, admin_config=config)
        self.admin_cookie = 'hxz_session=' + admin['session_token']
        self.user_cookie = 'hxz_session=' + user['session_token']
        state = memory.state
        file = {'kind': 'full', 'name': 'original.docx', 'b64': base64.b64encode(b'original bytes').decode()}
        state['REPORT_REQUESTS'] = [{'id': 'rrfixture', 'city': '测试甲市', 'projectKey': 'project-a',
            'status': 'done', 'files': [file], 'reportText': 'BODY_MUST_NOT_BE_IN_PROGRESS'}]
        state['PROJECTS']['project-a'].update(reportRequestId='rrfixture', reportFiles=[file])
        self.http.replace(state)

    def test_authenticated_small_status_and_unchanged_progress_do_not_return_business_body(self):
        before = self.http.path.read_bytes()
        status, headers, raw = self.http.request('GET', '/api/sync', cookie=self.admin_cookie,
            headers={'X-HXZ-Sync-View': 'compact-v1', 'X-HXZ-Report-Client': 'website'})
        self.assertEqual(status, 200)
        self.assertNotIn('"b64"', raw.decode())
        version = headers['X-HXZ-Sync-Version']
        status, _, raw = self.http.request('GET', '/api/admin/sync-status?since=' + version, cookie=self.admin_cookie)
        projected = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertFalse(projected['changed'])
        for forbidden in ('BODY_MUST_NOT_BE_IN_PROGRESS', 'PROJECTS', 'AUTH_SESSIONS', '"b64"', ADMIN_PASSWORD):
            self.assertNotIn(forbidden, raw.decode())
        self.assertEqual(before, self.http.path.read_bytes())

    def test_legacy_sync_and_original_download_remain_intact(self):
        status, _, raw = self.http.request('GET', '/api/sync', cookie=self.admin_cookie,
            headers={'X-HXZ-Report-Client': 'website'})
        self.assertEqual(status, 200)
        self.assertIn('"b64"', raw.decode())
        status, _, raw = self.http.request('GET', '/api/report-file?requestId=rrfixture&city=%E6%B5%8B%E8%AF%95%E7%94%B2%E5%B8%82&kind=full', cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b'original bytes')

    def test_small_status_never_bypasses_auth_or_government_scope(self):
        for cookie, expected in ((None, 401), ('hxz_session=forged', 401), (self.user_cookie, 403)):
            with self.subTest(expected=expected, cookie_present=bool(cookie)):
                status, _, raw = self.http.request('GET', '/api/admin/sync-status', cookie=cookie)
                self.assertEqual(status, expected)
                self.assertNotIn('rrfixture', raw.decode())

    def test_revoked_session_is_checked_again_even_with_known_version(self):
        state = self.http.state()
        state['AUTH_SESSIONS'] = {}
        self.http.replace(state)
        status, _, _ = self.http.request('GET', '/api/admin/sync-status?since=known', cookie=self.admin_cookie)
        self.assertEqual(status, 401)


if __name__ == '__main__':
    unittest.main()
