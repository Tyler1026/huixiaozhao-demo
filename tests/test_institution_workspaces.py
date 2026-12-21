"""Offline tenant acceptance. The optional database is the local CI fixture only."""
import base64
import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from backend import admin_invites, auth, upload_originals
from backend.access_control import allowed_project_keys, guard_sync, scoped_sync_view
from backend.auth_routes import sync_guard
from backend.docking_actions import apply_docking_action
from backend.industry_demands import create_industry_demand
from backend.kb_admin import maintain_kb
from backend.sync_route import SyncDependencies
from backend.sync_transaction import PostgresSession, file_session, handle_sync_serialized
from report_service.website_queue import fence_updates
from scripts.disaster_recovery import check_state
from tests.test_admin_invites import Handler
from tests.test_city_workspaces import ADMIN, PASSWORD


class Institutions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = str(Path(folder.name) / 'sync.json')
        self.session = lambda: file_session(path, lambda: None)
        self.operator = self.login(ADMIN.username)['session_token']

    def state(self):
        with self.session() as session:
            return json.loads(session.read())

    def save(self, state):
        with self.session() as session:
            self.assertTrue(session.write(json.dumps(state, ensure_ascii=False)))

    def call(self, action, token=None, **body):
        return auth.handle_auth(action, body, self.session, token=token, admin_config=ADMIN)

    def login(self, name):
        return self.call('login', username=name, password=PASSWORD)

    def invite(self, token=None, **args):
        params = dict(action='create', city='湖州市', province='浙江省')
        with self.session() as session:
            return admin_invites.manage_invite(params | args, session, token=token or self.operator,
                                               admin_config=ADMIN)

    def create(self, park, **params):
        return self.invite(**(dict(orgName='湖州' + park + '园区', creationId='create-request-' + park) | params))

    def register(self, invite, name):
        return self.call('register', username=name, password=PASSWORD,
                         inviteCode=invite['invite']['code'], role='owner', projKey='ignored')

    def test_new_park_creation_and_first_enrolment_are_atomic(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.create('A'), range(4)))
        self.assertEqual(sum(not item['reused'] for item in responses), 1)
        self.assertEqual(len({item['invite']['code'] for item in responses}), 1)
        a, b = responses[0], self.create('B')
        with ThreadPoolExecutor(max_workers=4) as pool:
            users = list(pool.map(lambda i: self.register((a, b)[i % 2], f'parallel-{i}'), range(8)))
        for records in (users[::2], users[1::2]):
            self.assertCountEqual([row['auth']['role'] for row in records], ['owner'] + ['member'] * 3)
        saved = self.state()
        for payload in [dict(city='湖州'), dict(projectKey='unknown'),
                        dict(orgName='  '), dict(orgName='X', creationId='create-request-A'),
                        dict(orgName='湖州A园区', creationId='duplicate', city='湖州'),
                        dict(orgName='X', creationId='create-request-X', province=''),
                        dict(orgName='X', creationId='create-request-X', city='湖州/吴兴区'),
                        dict(orgName='X', creationId='create-request-X', province='浙江\\湖州')]:
            with self.subTest(payload=payload), self.assertRaises(auth.AuthError):
                self.invite(**payload)
        self.assertEqual(self.state(), saved)

    def test_reissue_does_not_reset_owner_or_reactivate_previously_blocked_code(self):
        a = self.invite()
        old = a['invite']['code']
        original = self.state()
        original['INVITE_CODES']['BLOCKED'] = dict(a['invite'], projKey='legacy-root')
        self.save(original)
        b = self.create('B')
        key = b['project']['id']
        self.register(b, 'b-owner')
        code = b['invite']['code']
        self.invite(action='revoke', code=code)
        with self.assertRaises(auth.AuthError):
            self.create('B')
        replacement = self.invite(projectKey=key)
        self.assertNotEqual(replacement['invite']['code'], code)
        self.assertEqual(self.call('validate_invite', inviteCode=old), {'ok': True, 'city': '湖州市'})
        for invalid in ('BLOCKED', code):
            with self.assertRaises(auth.AuthError):
                self.call('validate_invite', inviteCode=invalid)
        self.assertEqual(self.register(replacement, 'b-next')['auth']['role'], 'member')
        self.assertEqual(self.login('b-owner')['auth']['role'], 'owner')
        self.assertEqual(self.state()['CITY_WORKSPACES'], original['CITY_WORKSPACES'])

    def test_switch_restores_roles_and_rejects_late_writes_including_chat(self):
        a, b = self.invite(), self.create('B')
        ka, kb = a['project']['id'], b['project']['id']
        token = self.register(a, 'both')['session_token']
        self.register(b, 'owner-b')
        joined = self.call('join', token, inviteCode=b['invite']['code'])['auth']
        self.assertEqual(joined['role'], 'member')
        self.assertEqual(joined['workspaceLabels'][kb]['orgName'], '湖州B园区')
        self.assertEqual(allowed_project_keys(self.state(), joined), {kb})
        switched = self.call('switch_workspace', token, projKey=ka)['auth']
        self.assertEqual(switched['role'], 'owner')
        self.assertEqual(allowed_project_keys(self.state(), switched), {ka})
        for payload in ({'PROJECTS': {kb: {'topic': 'stale'}}},
                        {'KB_CHAT': {'workspace:' + kb: {'text': 'stale'}}},
                        {'UPLOADS': {kb: []}}, {'DELETED_PROJECTS': [kb]}):
            with self.assertRaises(auth.AuthError):
                guard_sync(json.dumps(payload).encode(), self.state(), switched)
        with self.session() as session:
            admin_invites.remove_member(dict(action='remove', projKey=kb, user='both'), session,
                                        token=self.operator, admin_config=ADMIN)
        for op, params in [('switch_workspace', {'projKey': kb}), ('join', {'inviteCode': b['invite']['code']})]:
            with self.assertRaises(auth.AuthError):
                self.call(op, token, **params)
        self.assertEqual(self.login('both')['auth']['projectKeys'], [ka])

    def test_original_account_table_and_invites_survive_opening_a_second_park(self):
        state = self.state()
        state.update(PROJECTS={'old': {'city': '湖州', 'workspaceId': 'old', 'private': 'only-old'}},
                     CITY_ACCOUNTS={'existing': {'city': '湖州', 'role': 'owner', 'pwd': PASSWORD, 'projKey': 'old'}},
                     INVITE_CODES={'OLD': {'projKey': 'old', 'city': '湖州', 'role': 'member'}})
        self.save(state)
        self.create('B')
        self.assertEqual(self.state()['CITY_ACCOUNTS'], state['CITY_ACCOUNTS'])
        self.assertEqual(self.call('validate_invite', inviteCode='OLD')['city'], '湖州')
        for _ in range(2):
            user = self.login('existing')['auth']
            self.assertEqual(user['role'], 'owner')
            self.assertEqual(allowed_project_keys(self.state(), user), {'old'})

    def test_sync_cannot_rename_delete_or_reassign_institutions(self):
        a, b = self.create('A'), self.create('B')
        key = b['project']['id']
        member = self.register(b, 'owner-b')['auth']
        admin = self.call('session', self.operator)['auth']
        state = self.state()
        for actor in (admin, member):
            for payload in ({'ORG_WORKSPACES': {}}, {'DELETED_PROJECTS': [key]},
                            {'PROJECTS': {key: {'org': '湖州A园区'}}},
                            {'PROJECTS': {key: {'workspaceId': a['project']['id']}}},
                            {'PROJECTS': {key: {'province': '江苏省'}}}):
                with self.assertRaises(auth.AuthError):
                    guard_sync(json.dumps(payload).encode(), state, actor)
        with self.assertRaises(auth.AuthError):
            maintain_kb(state, {'city': '湖州'}, 'version')
        self.assertFalse(maintain_kb(state, {'city': '湖州市', 'projectKey': 'missing'}, 'version')['ok'])
        self.assertTrue(maintain_kb(state, {'projectKey': key}, 'version')['ok'])
        self.assertNotIn('kbVersions', state['PROJECTS'][a['project']['id']])
        state['ORG_WORKSPACES'][key]['orgName'] = 'wrong'
        self.assertEqual(check_state(state)['issues'], {'org_project_binding': 1})

    def seed_business(self, park, root, actor):
        state = self.state()
        tag = 'private-' + park
        project = state['PROJECTS'][root]
        project['kb'][0]['known'] = [{'text': tag, 'nature': 'base'}]
        project['reportRequestId'] = 'rr' + park
        state.setdefault('REPORT_REQUESTS', []).append(dict(id='rr' + park, projectKey=root,
                                                            status='done', city='湖州市', text=tag))
        state.setdefault('REPORTSTATE', {})[root] = {'text': tag, 'sourceReportId': 'rr' + park}
        state.setdefault('REPORT_HISTORY', {})[root] = [{'text': tag}]
        state.setdefault('KB_CHAT', {})['workspace:' + root] = {'text': tag}
        if park == 'A':
            state['CITY_BASE_PACKAGES'] = {'湖州市': root}
        body = dict(mode='direct', projectKey=root, requestId='direct:once-01',
                    demand=dict(title='产业招引' + tag, description='本园区自测招商需求' + tag))
        child = create_industry_demand(body, state, actor)['projectKey']
        apply_docking_action(dict(action='save_log', requestId='contact:once-01', projectKey=child,
                                  record={'type': 'note', 'note': tag}), state, actor)
        self.save(state)
        return child

    def test_monthly_schedule_and_failed_creation_leave_peer_untouched(self):
        from unittest.mock import patch
        first = self.create('A', monthlyEnabled=True)
        before = self.state()
        with patch('backend.sync_transaction.os.replace', side_effect=OSError('offline write failure')):
            with self.assertRaises(auth.AuthError):
                self.create('B')
        self.assertEqual(self.state(), before)
        second = self.create('B')
        self.assertFalse(second['cityWorkspace']['monthlyEnabled'])
        key = second['project']['id']
        body = dict(action='set_monthly', city='湖州市', projectKey=key, monthlyEnabled=True,
                    expectedMonthlyEnabled=False, expectedNextReportAt=0)
        with self.session() as session:
            scheduled = admin_invites.manage_monthly_report(body, session, token=self.operator, admin_config=ADMIN)
        self.assertGreater(scheduled['cityWorkspace']['nextReportAt'], 0)
        self.assertEqual(self.state()['ORG_WORKSPACES'][first['project']['id']], first['cityWorkspace'])

    def test_delayed_sync_from_older_clients_preserves_new_park_and_members(self):
        a = self.invite()
        ka = a['project']['id']
        owner_a = self.register(a, 'owner-a')
        old = self.state()
        b = self.create('B')
        kb = b['project']['id']
        owner_b = self.register(b, 'owner-b')
        self.seed_business('B', kb, owner_b['auth'])
        before = self.state()

        def post(token, payload):
            handler = Handler(token)
            deps = SyncDependencies(True, None, None, '', None, lambda value: value)
            handle_sync_serialized(handler, json.dumps(payload).encode(), deps, transaction=self.session,
                                   guard=sync_guard(handler.headers, ADMIN, guard_sync, fence_updates))
            return handler

        # Cached A snapshots predate B, and omit the new registry.
        for token in (self.operator, owner_a['session_token']):
            reply = post(token, {'PROJECTS': old['PROJECTS'], 'REPORT_REQUESTS': [], 'DEMANDS': []})
            self.assertTrue(reply.body['ok'], reply.body)
            saved = self.state()
            for field in ('ORG_WORKSPACES', 'INVITE_CODES', 'USER_PROFILES', 'DEMANDS', 'REPORT_REQUESTS',
                          'KB_CHAT', 'REPORT_HISTORY', 'DOCK_LOGS'):
                self.assertEqual(saved[field], before[field])
            for key in set(before['PROJECTS']) - {ka}:
                self.assertEqual(saved['PROJECTS'][key], before['PROJECTS'][key])
        self.call('join', owner_a['session_token'], inviteCode=b['invite']['code'])
        before = self.state()
        reply = post(owner_a['session_token'], {'PROJECTS': {ka: {'topic': 'stale'}}})
        self.assertEqual(reply.status, 403)
        self.assertEqual(self.state(), before)

    def run_twelve(self, originals=False, legacy=True):
        roots, children, teams = {}, {}, {}
        for park in ('A', 'B'):
            if park == 'A' and legacy:
                # Unmodified city-only schema. Simulate an already delivered park.
                invite = self.invite()
                state = self.state()
                state['PROJECTS'][invite['project']['id']]['org'] = '湖州A园区'
                self.save(state)
            elif park == 'A':
                invite = self.create(park)
            else:
                before = self.state()
                invite = self.create(park)
                self.assertTrue(all(not section['known'] for section in invite['project']['kb']))
                self.assertEqual(self.call('validate_invite', inviteCode=invite['invite']['code']),
                                 {'ok': True, 'city': '湖州市', 'orgName': '湖州B园区'})
                # Strip only the three newly inserted records, compare everything else.
                preserved = self.state()
                del preserved['ORG_WORKSPACES'][invite['project']['id']]
                if not preserved['ORG_WORKSPACES']:
                    del preserved['ORG_WORKSPACES']
                del preserved['PROJECTS'][invite['project']['id']]
                del preserved['INVITE_CODES'][invite['invite']['code']]
                self.assertEqual(preserved, before)
            root = roots[park] = invite['project']['id']
            team = teams[park] = [self.register(invite, f'park-{park.lower()}-{i}') for i in range(6)]
            self.assertEqual([u['auth']['role'] for u in team], ['owner'] + ['member'] * 5)
            children[park] = self.seed_business(park, root, team[0]['auth'])
            if originals:
                handler = Handler(team[1]['session_token'])
                payload = dict(projectKey=root, uploadId=park.lower() * 32, kbIdx=0, filename='同名资料.txt',
                               fileB64=base64.b64encode(self.original(park)).decode())
                upload_originals.handle_upload(handler, json.dumps(payload).encode(), self.session,
                                               lambda name, data: (data.decode(), None), ADMIN, lambda t: False)
                self.assertTrue(handler.body['ok'], handler.body)
            with self.assertRaises(auth.AuthError):
                self.invite(token=team[0]['session_token'], projectKey=root)
        self.assertNotEqual(roots['A'], roots['B'])
        self.assertNotEqual(children['A'], children['B'])
        self.assertEqual(len(self.state()['USER_PROFILES']), 12)
        self.assertEqual(check_state(self.state())['issues'], {})
        for own, other in [('A', 'B'), ('B', 'A')]:
            for i, account in enumerate(teams[own]):
                user = account['auth']['user']
                # Old sessions and fresh logins must agree, including A sessions issued before B existed.
                self.assertEqual(self.call('session', account['session_token'])['auth'], account['auth'])
                logged = self.login(user)
                actor = logged['auth']
                self.assertEqual(actor, account['auth'])
                state = self.state()
                view = scoped_sync_view(state, actor)
                self.assertEqual(set(view['PROJECTS']), {roots[own], children[own]})
                self.assertEqual(len(view['USER_PROFILES']), 1 if i else 6)
                self.assertEqual(len(view['DEMANDS']), 1)
                self.assertEqual(view['REPORT_HISTORY'][roots[own]][0]['text'], 'private-' + own)
                self.assertEqual(view['DOCK_LOGS'][children[own]][0]['note'], 'private-' + own)
                self.assertEqual([row['id'] for row in view['REPORT_REQUESTS']], ['rr' + own])
                for forbidden in ('private-' + other, roots[other], children[other], 'inviteCode', 'creationId'):
                    self.assertNotIn(forbidden, json.dumps(view))
                with self.assertRaises(auth.AuthError):
                    self.call('switch_workspace', logged['session_token'], projKey=roots[other])
                for changes in ({'PROJECTS': {children[other]: {'topic': 'wrong'}}},
                                {'UPLOADS': {roots[other]: []}}, {'DELETED_PROJECTS': [children[other]]},
                                {'REPORTSTATE': {roots[other]: {'text': 'wrong'}}}):
                    with self.assertRaises(auth.AuthError):
                        guard_sync(json.dumps(changes).encode(), state, actor)
                if originals:
                    for source in (own, other):
                        handler = Handler(logged['session_token'])
                        handler.path = '/api/upload-file?projectKey=' + roots[source] + '&uploadId=' + source.lower() * 32
                        upload_originals.download_upload(handler, self.session, ADMIN)
                        if source == own:
                            self.assertEqual(handler.wfile.getvalue(), self.original(own))
                        else:
                            self.assertEqual(handler.status, 403)
                self.call('logout', logged['session_token'])
            with self.session() as session, self.assertRaises(auth.AuthError):
                admin_invites.remove_member(dict(action='remove', projKey=roots[other],
                                                 user=teams[other][1]['auth']['user']), session,
                                            token=teams[own][0]['session_token'], admin_config=ADMIN)

    @staticmethod
    def original(park):
        return ('湖州机构上传的园区产业资料，仅限所在园区查阅。private-' + park).encode()

    def test_huzhou_twelve_with_legacy_park(self):
        self.run_twelve()

    def test_huzhou_twelve_with_two_new_institutions(self):
        self.run_twelve(legacy=False)

    @unittest.skipUnless(os.environ.get('HXZ_TEST_DATABASE_URL'), 'loopback CI PostgreSQL only')
    def test_huzhou_twelve_with_binary_uploads_postgres(self):
        import psycopg2
        url = os.environ['HXZ_TEST_DATABASE_URL']
        parsed = urlsplit(url)
        self.assertEqual(parsed.path, '/report_ci')
        self.assertIn(parsed.hostname, ('127.0.0.1', 'localhost'))
        schema = 'org_test_' + uuid.uuid4().hex
        def connect():
            return psycopg2.connect(url, hostaddr='127.0.0.1', options='-c search_path=' + schema)
        def drop():
            with connect() as conn, conn.cursor() as cursor:
                cursor.execute('DROP SCHEMA ' + schema + ' CASCADE')
        with connect() as conn, conn.cursor() as cursor:
            cursor.execute('CREATE SCHEMA ' + schema)
            self.addCleanup(drop)
            cursor.execute('CREATE TABLE sync_data (id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated_at TIMESTAMP DEFAULT NOW())')
            upload_originals.initialize(cursor)
        self.session = lambda: PostgresSession(connect, lambda cur: None)
        self.operator = self.login(ADMIN.username)['session_token']
        self.run_twelve(originals=True)
