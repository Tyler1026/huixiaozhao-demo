"""Offline report routing for independent institutions in one city."""
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.parse import urlencode

from backend import admin_invites, auth
from backend.access_control import guard_sync, scoped_sync_view
from backend.report_route import report_file
from report_service.full_store import Conflict, FullStore, WorkspaceConflict
from report_service.user_materials import snapshot
from report_service.website_queue import (
    ENGINE, TENANT, WebsiteQueue, continue_website_report, fence_updates, report_id, request_publication,
)
from test_city_workspaces import ADMIN, NOW, PASSWORD, Store
from test_website_report_engine import MemoryStore


class InstitutionReportTests(unittest.TestCase):
    city, province = '离线测试市', '离线测试省'

    def setUp(self):
        self.site = Store()
        self.engine = MemoryStore()
        self.queue = WebsiteQueue(self.engine, self.site.factory)
        login = auth.handle_auth('login', {'username': ADMIN.username, 'password': PASSWORD},
                                 self.site.factory, now=NOW, admin_config=ADMIN)
        self.token = login['session_token']
        self.a = self.create()
        self.b = self.create(orgName='乙园区', creationId='offline-new-org-02')
        state = self.site.state
        state['CITY_BASE_PACKAGES'] = {self.city: self.a}
        state['REPORT_REQUESTS'] = []
        for key, text in ((self.a, '甲园区独有的材料'), (self.b, '乙园区独有的材料')):
            state['PROJECTS'][key]['onboarding'] = {'note': text}
            state['PROJECTS'][key]['kb'][0]['known'].append({'nature': 'supplement', 'text': text})
        self.site.replace(state)

    def create(self, **extra):
        with self.site.factory() as session:
            result = admin_invites.manage_invite(
                dict(action='create', city=self.city, province=self.province, monthlyEnabled=True, **extra),
                session, token=self.token, admin_config=ADMIN, now=NOW)
            return result['project']['id']

    def request(self, name, **extra):
        return dict(id=name, city=self.city, province=self.province, status='pending', **extra)

    def fence(self, row):
        payload = json.dumps({'REPORT_REQUESTS': [row]})
        return json.loads(fence_updates(payload, self.site.state))['REPORT_REQUESTS'][0]

    def enqueue(self, *rows):
        state = self.site.state
        state['REPORT_REQUESTS'].extend(rows)
        self.site.replace(state)

    def real_engine(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = FullStore(Path(folder.name) / 'scope.db', stages=[{'id': 'one', 'parts': ['one']}])
        self.queue = WebsiteQueue(self.engine, self.site.factory)

    def test_fence_uses_authorized_project_not_client_target_or_city(self):
        for kwargs in ({}, {'targetWorkspaceKey': self.a}, {'projectKey': 'unknown'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(auth.AuthError):
                self.fence(self.request('rrnew', **kwargs))
        row = self.fence(self.request('rrnew', projectKey=self.b, targetWorkspaceKey=self.a,
                                      autoPublish=True, scheduledMonth='2026-10'))
        self.assertEqual((row['projectKey'], row['targetWorkspaceKey']), (self.b, self.b))
        self.assertNotIn('autoPublish', row)
        self.enqueue(row)
        self.assertEqual(self.fence(dict(row, projectKey=self.a, targetWorkspaceKey=self.a)), row)
        with self.assertRaises(auth.AuthError):
            snapshot(self.site.state, dict(row, targetWorkspaceKey=self.a))

    def test_legacy_unbound_request_waits_without_blocking_either_institution(self):
        self.real_engine()
        self.enqueue(self.request('rrlegacy'),
                     self.request('rrbefore', engine=ENGINE, targetWorkspaceKey=self.a),
                     self.request('rrafter', engine=ENGINE, projectKey=self.b))
        self.queue.ingest(schedule_monthly=False)
        legacy, old, new = self.site.state['REPORT_REQUESTS']
        self.assertEqual(legacy['status'], 'pending')
        self.assertIn('待核对', legacy['step'])
        self.assertIsNone(self.engine.get(TENANT, report_id('rrlegacy')))
        self.assertEqual([old['projectKey'], new['projectKey']], [self.a, self.b])
        visited = set()
        for _ in range(2):
            job = self.engine.claim(synthetic=False)
            material = job['input_context']
            key = material['projectKey']
            expected, excluded = ('甲园区', '乙园区') if key == self.a else ('乙园区', '甲园区')
            self.assertIn(expected, material['onboarding']['note'])
            self.assertIn(expected, json.dumps(material['records'], ensure_ascii=False))
            self.assertNotIn(excluded, json.dumps(material, ensure_ascii=False))
            self.assertEqual(job['report_id'], report_id('rrbefore' if key == self.a else 'rrafter'))
            visited.add(key)
            self.engine.cancel(TENANT, job['report_id'])
        self.assertEqual(visited, {self.a, self.b})

    def test_historical_standalone_root_survives_a_new_institution_in_same_city(self):
        state = self.site.state
        standalone = 'offline-old-independent'
        state['PROJECTS'][standalone] = dict(city=self.city, province=self.province,
                                            workspaceId=standalone, onboarding={'note': '独立资料'}, kb=[])
        state['PROJECTS']['ambiguous'] = {'city': self.city}
        state['PROJECTS']['child'] = {'city': self.city, 'workspaceId': self.b}
        self.site.replace(state)
        for key in ('ambiguous', 'child'):
            with self.assertRaises(auth.AuthError):
                self.fence(self.request('rrunowned', projectKey=key))
        row = self.fence(self.request('rrstandalone', projectKey=standalone))
        original = snapshot(state, row)
        self.assertEqual(original['projectKey'], standalone)
        self.assertEqual(original['onboarding'], {'note': '独立资料'})
        self.enqueue(dict(row, pushRequested=True))
        self.queue.ingest(schedule_monthly=False)
        self.engine.jobs[report_id(row['id'])].update(status='completed', stages_done=16, current=None)
        self.queue.mirror()
        saved = self.site.state
        self.assertEqual(saved['PROJECTS'][standalone]['reportRequestId'], row['id'])
        self.assertEqual(saved['CITY_BASE_PACKAGES'], state['CITY_BASE_PACKAGES'])
        for key in (self.a, self.b):
            self.assertEqual(saved['PROJECTS'][key], state['PROJECTS'][key])

    def test_member_submission_and_files_are_scoped_to_logged_in_park(self):
        code = self.site.state['ORG_WORKSPACES'][self.b]['inviteCode']
        member = auth.handle_auth('register', {'username': 'offline-member', 'password': PASSWORD,
                                  'inviteCode': code}, self.site.factory, now=NOW, admin_config=ADMIN)['auth']
        state = self.site.state
        def submit(**extra):
            raw = json.dumps({'RESET_GEN': state['RESET_GEN'], 'REPORT_REQUESTS': [
                self.request('rrmember', **extra)]}).encode()
            return json.loads(fence_updates(guard_sync(raw, state, member), state))['REPORT_REQUESTS'][0]
        with self.assertRaises(auth.AuthError):
            submit(projectKey=self.a)
        row = submit(targetWorkspaceKey=self.a)
        self.assertEqual((row['projectKey'], row['targetWorkspaceKey']), (self.b, self.b))
        self.enqueue(row, self.fence(self.request('rrother', projectKey=self.a)))
        self.queue.ingest(schedule_monthly=False)
        for rid in ('rrmember', 'rrother'):
            self.engine.jobs[report_id(rid)].update(status='completed', stages_done=16, current=None)
        self.queue.mirror()
        scoped = scoped_sync_view(self.site.state, member)
        self.assertEqual([r['id'] for r in scoped['REPORT_REQUESTS']], ['rrmember'])
        handler = Mock()
        handler.path = '/api/report-file?' + urlencode(dict(city=self.city, requestId='rrother'))
        handler.wfile = io.BytesIO()
        report_file(handler, True, lambda: json.dumps(scoped), 'unused')
        handler.send_response.assert_called_once_with(404)

    def test_download_accepts_alias_only_for_unique_authorized_request(self):
        row = dict(id='rralias', city='湖州市', projectKey=self.a, status='done',
                   files=[dict(kind='full', b64='eA==')])
        for city, key, copies, status in [('湖州', self.a, 1, 200), ('湖州', self.b, 1, 404),
                                          ('嘉兴市', self.a, 1, 404), ('湖州', self.a, 2, 404)]:
            handler = Mock()
            handler.path = '/api/report-file?' + urlencode(dict(city=city, requestId='rralias', projectKey=key))
            handler.wfile = io.BytesIO()
            report_file(handler, True, lambda: json.dumps({'REPORT_REQUESTS': [row] * copies}), 'unused')
            handler.send_response.assert_called_once_with(status)
            if status == 200:
                self.assertEqual(handler.wfile.getvalue(), b'x')

    def test_schedule_and_publish_both_once_preserving_city_pointer(self):
        now = self.site.state['CITY_WORKSPACES'][self.city]['nextReportAt'] / 1000
        self.assertEqual(self.queue.schedule_monthly(now), 2)
        self.assertEqual(self.queue.schedule_monthly(now), 0)
        rows = self.site.state['REPORT_REQUESTS']
        self.assertEqual({row['projectKey'] for row in rows}, {self.a, self.b})
        self.assertNotEqual(rows[0]['id'], rows[1]['id'])
        self.queue.ingest(schedule_monthly=False)
        for row in rows:
            self.engine.jobs[report_id(row['id'])].update(status='completed', stages_done=16, current=None)
        self.queue.mirror()
        state = self.site.state
        self.assertEqual(state['CITY_BASE_PACKAGES'], {self.city: self.a})
        for row in rows:
            key, reqid = row['projectKey'], row['id']
            self.assertEqual(state['REPORT_PUBLICATIONS'][reqid]['projectKey'], key)
            self.assertEqual(state['PROJECTS'][key]['reportRequestId'], reqid)
            self.assertEqual(state['REPORTSTATE'][key]['sourceReportId'], reqid)
            self.assertEqual({entry['reportRequestId'] for topic in state['PROJECTS'][key]['kb']
                              for entry in topic['known'] if entry['nature'] == 'base'}, {reqid})

    def test_new_organizations_do_not_replace_legacy_report_files_or_packages(self):
        c = self.create(orgName='丙园区', creationId='offline-new-org-03')
        before = self.site.state
        self.enqueue(self.request('rrb', projectKey=self.b, pushRequested=True),
                     self.request('rrc', projectKey=c, pushRequested=True))
        self.queue.ingest(schedule_monthly=False)
        for key, rid in ((self.b, 'rrb'), (c, 'rrc')):
            self.engine.jobs[report_id(rid)].update(status='completed', stages_done=16, current=None)
            self.engine.payloads['full.docx'] = rid.encode()
            self.queue.mirror()
            self.assertEqual(self.site.state['PROJECTS'][key]['reportRequestId'], rid)
        state = self.site.state
        self.assertEqual(state['PROJECTS'][self.a], before['PROJECTS'][self.a])
        self.assertEqual(state['CITY_BASE_PACKAGES'], before['CITY_BASE_PACKAGES'])
        self.assertEqual(self.download()[0], 409)
        self.assertEqual(self.download(projectKey=c), (200, b'rrc'))
        self.assertEqual(self.download(requestId='rrb'), (200, b'rrb'))
        self.assertEqual(self.download(requestId='rrb', projectKey=c)[0], 404)
        self.assertEqual(self.download(requestId='')[0], 400)

    def download(self, **extra):
        handler = Mock()
        handler.path = '/api/report-file?' + urlencode(dict(city=self.city, **extra))
        handler.wfile = io.BytesIO()
        report_file(handler, True, lambda: self.site.raw, 'unused')
        return handler.send_response.call_args.args[0], handler.wfile.getvalue()

    def test_paused_city_peer_does_not_block_monthly_or_new_requests(self):
        self.enqueue(dict(self.request('rrpaused', targetWorkspaceKey=self.a), engine=ENGINE, status='paused'))
        now = self.site.state['CITY_WORKSPACES'][self.city]['nextReportAt'] / 1000
        with self.assertRaises(ValueError):
            self.fence(self.request('rranother', projectKey=self.a))
        self.assertEqual(self.fence(self.request('rrb', projectKey=self.b))['projectKey'], self.b)
        self.assertEqual(self.queue.schedule_monthly(now), 1)
        self.assertEqual(self.site.state['REPORT_REQUESTS'][1]['projectKey'], self.b)

    def test_paused_engine_and_immutable_input_retry_are_per_institution(self):
        self.real_engine()
        a = self.fence(self.request('rra', projectKey=self.a))
        b = self.fence(self.request('rrb', projectKey=self.b))
        self.enqueue(a)
        self.queue.ingest(schedule_monthly=False)
        self.engine.pause_report(TENANT, report_id('rra'), expected_version=1, idempotency_key='pause',
                                 actor='offline', reason='offline')
        def create(key, request):
            return self.engine.create(TENANT, self.province, self.city, key, synthetic=False,
                                      input_context=snapshot(self.site.state, request))
        with self.assertRaises(WorkspaceConflict):
            create('rra', b)
        with self.assertRaises(Conflict):
            create('rrsecond', a)
        self.enqueue(b)
        self.queue.ingest(schedule_monthly=False)
        self.assertEqual(self.engine.claim(synthetic=False)['report_id'], report_id('rrb'))
        self.assertEqual(self.engine.report_workspace_key(TENANT, report_id('rra')), self.a)
        switched = copy.deepcopy(self.site.state)
        switched['REPORT_REQUESTS'][0].update(projectKey=self.b, targetWorkspaceKey=self.b)
        with self.assertRaises(auth.AuthError):
            continue_website_report(switched, self.engine, 'rra', 2, 'offline')
        self.assertEqual(self.engine.policy_status(TENANT, report_id('rra'))['status'], 'paused')

    def test_old_ambiguous_push_is_not_retargeted_by_caller(self):
        self.enqueue(dict(self.request('rrdone'), status='done', engine=ENGINE))
        before = self.site.raw
        for extra in ({}, {'requestId': 'rrdone', 'projectKey': self.b}):
            handler = Mock()
            handler.wfile = io.BytesIO()
            request_publication(handler, json.dumps(dict(city=self.city, **extra)), self.site.factory)
            handler.send_response.assert_called_once_with(409)
            self.assertEqual(self.site.raw, before)
