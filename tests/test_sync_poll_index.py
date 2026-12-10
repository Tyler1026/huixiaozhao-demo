"""Private auth slices and durable polling must match the existing read path."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

from backend import auth, sync_poll_index as index
from backend.access_control import scoped_sync_view
from backend.sync_transport import compact_view, status_view
from test_auth import MemoryStore

CONFIG = auth.AdminConfig('offline-admin', 'offline-admin-password-8')


def fixture():
    memory = MemoryStore()
    admin = auth.handle_auth('login', {'username': CONFIG.username, 'password': CONFIG.password},
                             memory.factory, admin_config=CONFIG)
    user = auth.handle_auth('register', {'username': 'fixture-member', 'password': 'offline-member-password-8',
                            'inviteCode': 'TEAM_A'}, memory.factory, admin_config=CONFIG)
    state = memory.state
    state['RESET_GEN'] = 'offline-generation'
    state['REPORT_REQUESTS'] = [{'id': 'rrfixture', 'city': '测试甲市', 'province': '测试省',
        'engine': 'full-v1', 'status': 'running', 'done': 1, 'total': 16,
        'reportText': 'BODY_MUST_NOT_BE_IN_INDEX', 'files': [
            {'kind': 'full', 'name': 'original.docx', 'b64': 'QkFTRTY0X09SSUdJTkFM', 'sha256': 'fixture-sha'}]}]
    state['UPLOADS'] = {'project-a': [{'name': 'file.docx', 'dataUrl': 'UPLOAD_BYTES_MUST_NOT_BE_IN_INDEX'}]}
    return state, {'Cookie': 'hxz_session=' + admin['session_token']}, {'Cookie': 'hxz_session=' + user['session_token']}


class PollProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.admin, cls.member = fixture()

    def setUp(self):
        self.state = copy.deepcopy(self.base)

    def test_public_payload_matches_legacy_status_without_private_or_large_fields(self):
        payload, private = index.build_projection(self.state)
        legacy = scoped_sync_view(self.state, {'scope': 'admin'})
        legacy['UPLOADS']['project-a'][0].pop('dataUrl')
        expected = status_view(compact_view(legacy))
        expected.pop('changed')
        self.assertEqual(payload, expected)
        text = json.dumps(payload)
        for marker in ('AUTH_SESSIONS', 'password', 'fingerprint', '"b64"',
                       'BODY_MUST_NOT_BE_IN_INDEX', 'UPLOAD_BYTES_MUST_NOT_BE_IN_INDEX'):
            self.assertNotIn(marker, text)
        digest = auth._token_digest(auth._cookie_token(self.admin, None))
        self.assertEqual(auth.require_session(self.admin, private[digest], CONFIG)['scope'], 'admin')

    def test_member_auth_uses_current_credential_and_memberships_without_other_account_data(self):
        _, private = index.build_projection(self.state)
        digest = auth._token_digest(auth._cookie_token(self.member, None))
        self.assertEqual(auth.require_session(self.member, private[digest], CONFIG),
                         auth.require_session(self.member, self.state, CONFIG))
        self.assertNotIn('INVITE_CODES', private[digest])
        self.assertNotIn('PROJECTS', private[digest])
        for mutation in ('disabled', 'password', 'memberships', 'ambiguous'):
            state = copy.deepcopy(self.state)
            record = state['USER_PROFILES']['fixture-member']
            if mutation == 'disabled':
                record['disabled'] = True
            elif mutation == 'password':
                record['password_hash'] += 'changed'
            elif mutation == 'memberships':
                record['memberships'] = {}
            else:
                state['USER_PROFILES']['FIXTURE-MEMBER'] = copy.deepcopy(record)
            _, derived = index.build_projection(state)
            for value in (state, derived[digest]):
                with self.assertRaises(auth.AuthError) as error:
                    auth.require_session(self.member, value, CONFIG)
                self.assertEqual(error.exception.status, 401)

    def test_progress_changes_do_not_change_business_version_but_material_edits_do(self):
        before, _ = index.build_projection(self.state)
        self.state['REPORT_REQUESTS'][0].update(done=2, step='next part', status='paused')
        after, _ = index.build_projection(self.state)
        self.assertEqual(before['version'], after['version'])
        self.assertNotEqual(index._hash(before['requests']), index._hash(after['requests']))
        self.state['PROJECTS']['project-a']['keep'].append('new saved material')
        changed, _ = index.build_projection(self.state)
        self.assertNotEqual(changed['version'], after['version'])

    def test_valid_projection_never_calls_full_source_or_rebuild(self):
        payload, private = index.build_projection(self.state)
        digest = auth._token_digest(auth._cookie_token(self.admin, None))
        row = (7, 7, index.FORMAT, json.dumps(payload), json.dumps(private[digest]))
        with patch.object(index, '_index', return_value=row), \
             patch.object(index, '_source', side_effect=AssertionError('full payload was read')), \
             patch.object(index, 'build_projection', side_effect=AssertionError('full payload was parsed')):
            result = index.read_admin_status(self.admin, CONFIG, payload['version'], connect=Mock())
        self.assertFalse(result['changed'])
        self.assertEqual(result['requests'][0]['done'], 1)

    def test_current_projection_checks_expiry_logout_and_environment_admin_rotation(self):
        payload, private = index.build_projection(self.state)
        digest = auth._token_digest(auth._cookie_token(self.admin, None))
        for mutation in ('expired', 'logout', 'rotated'):
            with self.subTest(mutation=mutation):
                data = copy.deepcopy(private[digest])
                config = CONFIG
                if mutation == 'expired':
                    data['AUTH_SESSIONS'][digest]['expires_at'] = 1
                elif mutation == 'logout':
                    data = {}
                else:
                    config = auth.AdminConfig(CONFIG.username, 'offline-new-admin-password-8')
                row = (7, 7, index.FORMAT, json.dumps(payload), json.dumps(data))
                with patch.object(index, '_index', return_value=row):
                    with self.assertRaises(auth.AuthError) as error:
                        index.read_admin_status(self.admin, config, connect=Mock())
                self.assertEqual(error.exception.status, 401)

    def test_stale_corrupt_and_old_format_rebuild_from_source_and_keep_original_version(self):
        for row in ((8, 7, index.FORMAT, '{}', None),
                    (8, 8, index.FORMAT, 'broken-json', None),
                    (8, 8, index.FORMAT - 1, '{}', None)):
            with self.subTest(row=row[:3]):
                with patch.object(index, '_index', return_value=row), \
                     patch.object(index, '_source', return_value=(8, json.dumps(self.state))), \
                     patch.object(index, 'repair', return_value=False) as repair:
                    result = index.read_admin_status(self.admin, CONFIG, connect=Mock())
                self.assertTrue(result['changed'])
                self.assertEqual(result['requests'][0]['id'], 'rrfixture')
                self.assertEqual(repair.call_args.args[1], 8)

    def test_missing_schema_and_disabled_modes_keep_the_existing_route_available(self):
        with patch.object(index, '_index', side_effect=OSError('private connection detail')):
            self.assertIsNone(index.read_admin_status(self.admin, CONFIG, connect=Mock()))
        for value in ('off', 'shadow', 'invalid-setting'):
            with patch.dict('os.environ', {'HXZ_LIGHT_SYNC_MODE': value}), \
                 patch.object(index, '_index', side_effect=AssertionError('disabled read ran')):
                self.assertIsNone(index.read_admin_status(self.admin, CONFIG, connect=Mock()))

    def test_anonymous_forged_and_government_cookie_cannot_read_admin_progress(self):
        for headers in ({}, {'Cookie': 'hxz_session=forged'}):
            with patch.object(index, '_index', side_effect=AssertionError('invalid cookie queried storage')):
                with self.assertRaises(auth.AuthError) as error:
                    index.read_admin_status(headers, CONFIG, connect=Mock())
            self.assertEqual(error.exception.status, 401)
        payload, private = index.build_projection(self.state)
        digest = auth._token_digest(auth._cookie_token(self.member, None))
        row = (7, 7, index.FORMAT, json.dumps(payload), json.dumps(private[digest]))
        with patch.object(index, '_index', return_value=row):
            with self.assertRaises(auth.AuthError) as error:
                index.read_admin_status(self.member, CONFIG, connect=Mock())
        self.assertEqual(error.exception.status, 403)

    def test_projection_failure_isolated_after_source_invalidation(self):
        cursor = Mock()
        cursor.fetchone.return_value = (12,)
        with patch.object(index, 'build_projection', side_effect=ValueError('offline private detail')):
            index.maintain_optional(cursor, '{}')
        sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn('ROLLBACK TO SAVEPOINT hxz_poll_projection', sql)
        self.assertNotIn('UPDATE sync_data', ' '.join(sql))


if __name__ == '__main__':
    unittest.main()
