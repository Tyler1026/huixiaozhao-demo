"""Local acceptance: no live search, model, server state or production credentials."""
import base64
import io
import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from backend import auth, admin_invites
from backend.city_packs import handle
from backend.city_report_evidence import load_city_package
from backend.access_control import scoped_sync_view
from report_service import city_pack
from report_service.city_pack_store import CityPackStore, PackError
from report_service.full_store import FullStore
from report_service.website_queue import fence_updates
from tests.test_admin_invites import ADMIN, PASSWORD, Handler, MemoryStore

ECONOMY = '2024年，湖州市地区生产总值为4213.4亿元。'
PRODUCT = '青松电子有限公司在湖州市生产基地已正式量产8英寸碳化硅衬底。'
BACKGROUND = '湖州市半导体电子材料产业链包括碳化硅衬底、晶圆制造、器件封装等环节，应用于功率器件生产。'
OTHER = '湖州市有关产业的实施情况请以最新核验结果为准。'


class Provider:
    enabled, search_provider = True, 'exa'

    def __init__(self):
        self.prompts, self.queries = [], []

    def _search(self, query, count):
        self.queries.append(query)
        return {'results': [dict(url='https://www.huzhou.gov.cn/testing/' + str(i),
                                 title='离线示例'+str(i), text=text)
                            for i, text in enumerate([ECONOMY+OTHER, PRODUCT+BACKGROUND])]}

    def _chat(self, messages, max_tokens, json_mode):
        payload = json.loads(messages[1]['content'])
        self.prompts.append(payload)
        if 'facts' in payload:
            return json.dumps({'reviews': [{'id':f['id'], 'verdict':'supported'} for f in payload['facts']]})
        rows = []
        for doc in payload['documents']:
            text = ''.join(doc['passages'])
            if ECONOMY in text:
                rows.append(dict(topic='城市基础', kind='stat', subject='湖州市', predicate='地区生产总值',
                                 location='湖州市', value='4213.4亿元', period='2024年',
                                 evidence=[dict(doc_id=doc['id'], quote=ECONOMY)]))
            if PRODUCT in text:
                fact = dict(topic='存量企业', kind='event', subject='青松电子有限公司', predicate='已正式量产',
                            location='湖州市', value='8英寸碳化硅衬底', period='',
                            evidence=[dict(doc_id=doc['id'], quote=PRODUCT)])
                rows.extend((fact, dict(fact, value='捏造的晶圆生产线')))
        return json.dumps({'facts': rows})

    def _extract_text(self, value):
        return value


class CityLifecycle(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = FullStore(Path(folder.name) / 'city.db')
        self.now = time.time()
        self.store = CityPackStore(self.base, clock=lambda: self.now)
        self.provider = Provider()
        self.auth = MemoryStore({})
        self.token = auth.handle_auth('login', dict(username=ADMIN.username, password=PASSWORD),
                                      self.auth.factory, admin_config=ADMIN)['session_token']

    def api(self, action, status=200, token=None, **params):
        h = Handler(token or self.token)
        handle(h, json.dumps(dict(action=action, **params)).encode(), self.auth.factory, ADMIN,
               None, store=self.store)
        self.assertEqual(status, h.status, h.body)
        return h.body

    def park(self, name, province='浙江省'):
        with self.auth.factory() as session:
            result = admin_invites.manage_invite(dict(action='create', city='湖州市', province=province,
                orgName='湖州'+name+'园区', creationId='create-request-'+name), session,
                token=self.token, admin_config=ADMIN)
        return dict(result['invite'],projectKey=result['invite']['projKey'])

    def generate(self):
        pack = self.api('create', city='湖州市',province='浙江省')['pack']
        for _ in range(40):
            if not city_pack.run_once(self.store, self.provider):
                break
        detail = self.api('detail', id=pack['id'])['pack']
        self.assertEqual('ready', detail['status'], detail)
        return detail

    def test_model_switch_reuses_bodies_but_not_prior_fact_approvals(self):
        old = self.generate()
        self.assertEqual(2, old['stats']['verified'])
        self.provider.research_profile = 'new-review-policy'
        fresh = self.generate()
        self.assertEqual(0, fresh['stats']['reused'])
        self.assertGreater(fresh['stats']['reviewCalls'], 0)
        self.assertGreater(fresh['stats']['extractionCalls'], 0)
        self.assertEqual('new-review-policy', fresh['metrics']['researchProfile'])
        next_pack = self.generate()
        self.assertEqual(2, next_pack['stats']['reused'])
        self.assertEqual(0, next_pack['stats'].get('modelCalls', 0))
        self.assertEqual(old['facts'], self.api('detail',id=old['id'])['pack']['facts'])

    def test_minimal_input_duplicate_and_recovered_lease(self):
        pack = self.api('create', city='湖州', province='浙江')['pack']
        self.assertEqual(pack['id'], self.api('create', city='湖州市', province='浙江省')['pack']['id'])
        self.api('create', city='../x',province='浙江省',status=409)
        self.api('list', token='no-such-login',status=401)
        self.api('publish', id=pack['id'],projectKey='a',status=409)
        self.assertEqual([], self.api('list')['workspaces'])
        token, info, checkpoint = self.store.claim()
        self.assertIsNone(self.store.claim())
        self.now += 181
        self.assertTrue(city_pack.run_once(self.store,self.provider))
        with self.assertRaises(PackError):
            self.store.save(token,info,checkpoint)
        self.assertEqual('collecting', self.store.read(pack['id'])[0]['status'])

    def test_issue_review_publish_two_parks_and_refresh(self):
        info = self.generate()
        self.assertEqual((2,2,1),tuple(info['stats'][k] for k in ('documents','verified','pending')))
        self.assertGreater(info['stats']['queries'],12)
        self.assertNotIn('捏造',json.dumps(info, ensure_ascii=False))
        self.assertFalse(self.auth.state.get('PROJECTS'))
        a, b, other = self.park('A'), self.park('B'), self.park('Other','其他省')
        key, key2 = a['projectKey'], b['projectKey']
        state = self.auth.state
        private = dict(text='私有文本甲',nature='support',origin='user')
        state['PROJECTS'][key]['kb'][0]['known'].append(private)
        state.setdefault('REPORTSTATE', {})[key] = {'aiReportByTopic':{'旧方向':'保留旧研判'}}
        self.auth.replace(state)
        member = auth.handle_auth('register',dict(username='local-park-b',password=PASSWORD,
            inviteCode=b['code']), self.auth.factory,admin_config=ADMIN)
        self.api('list',token=member['session_token'],status=403)
        self.api('publish', id=info['id'], projectKey=other['projectKey'],status=409)
        self.api('publish', id=info['id'], projectKey='', status=409)
        pub = self.api('publish', id=info['id'],projectKey=key)['pack']
        self.assertEqual(1,len(pub['deliveries']))
        self.api('publish', id=info['id'],projectKey=key)
        issued = self.auth.state
        self.assertEqual(1,len(issued['REPORT_REQUESTS']))
        self.assertEqual(state['PROJECTS'][key2],issued['PROJECTS'][key2])
        self.assertIn(private,issued['PROJECTS'][key]['kb'][0]['known'])
        self.assertEqual('保留旧研判',issued['REPORTSTATE'][key]['aiReportByTopic']['旧方向'])
        foreign = scoped_sync_view(issued,member['auth'])
        self.assertNotIn(key,foreign['PROJECTS'])
        self.assertFalse(foreign.get('REPORT_REQUESTS'))
        req = issued['REPORT_REQUESTS'][0]
        self.assertEqual({'full','short','research'}, {item['kind'] for item in req['files']})
        for item in req['files']:
            with ZipFile(io.BytesIO(base64.b64decode(item['b64']))) as z:
                self.assertIsNone(z.testzip())
                if item['kind']=='research':
                    evidence = json.loads(z.read('evidence.json'))
                    self.assertEqual(2,len(evidence['facts']))
                    self.assertNotIn('私有文本甲',z.read('evidence.json').decode())
                    self.assertTrue(all(row['status']=='verified' for row in evidence['facts']))
        context = dict(projectKey=key,workspaceId=key,city='湖州市',topic='半导体电子材料补链',reportRequestId=req['id'])
        for mode in ('draft','chain'):
            bundle = load_city_package(dict(context, _researchMode=mode), issued)
            self.assertTrue(any('碳化硅' in row['quote'] for row in bundle['evidence']))
        self.api('publish',id=info['id'],projectKey=key2)
        issued=self.auth.state
        self.assertNotIn('私有文本甲',json.dumps(issued['PROJECTS'][key2],ensure_ascii=False))
        self.assertNotEqual(issued['PROJECTS'][key]['reportRequestId'],issued['PROJECTS'][key2]['reportRequestId'])
        fake=json.dumps(dict(REPORT_REQUESTS=[dict(req,files=[],engine='full-v1')])).encode()
        self.assertEqual(req,json.loads(fence_updates(fake,issued))['REPORT_REQUESTS'][0])
        updated = self.generate()
        self.assertEqual(2,updated['version'])
        self.assertEqual(2,updated['stats']['reused'])
        self.assertNotIn('私有文本甲',json.dumps(self.provider.prompts+self.provider.queries,ensure_ascii=False))
        self.api('publish',id=updated['id'],projectKey=key)
        self.api('publish',id=info['id'],projectKey=key,status=409)
        final = self.auth.state
        self.assertEqual(req,final['REPORT_REQUESTS'][0])
        self.assertEqual(issued['PROJECTS'][key2],final['PROJECTS'][key2])
        self.assertEqual(2,final['PROJECTS'][key]['baseReportVersion']['cityPackVersion'])
        self.assertEqual(1,final['PROJECTS'][key2]['baseReportVersion']['cityPackVersion'])

    def test_two_park_twelve_member_download_and_access_regression(self):
        from urllib.parse import urlencode
        from backend.report_route import report_file
        info = self.generate()
        parks = [self.park('East'), self.park('West')]
        for park in parks:
            self.api('publish', id=info['id'], projectKey=park['projectKey'])
        roots = self.auth.state['PROJECTS']
        for index, park in enumerate(parks):
            own, other = park['projectKey'], parks[1-index]['projectKey']
            for number in range(6):
                login = dict(username=f'city-test-{index}-{number}', password=PASSWORD)
                def session(action, token=None, **kwargs):
                    return auth.handle_auth(action, kwargs, self.auth.factory, token=token, admin_config=ADMIN)
                result = session('register', **login, inviteCode=park['code'])
                session('logout', token=result['session_token'])
                active = session('login', **login)
                self.assertEqual('owner' if not number else 'member', active['auth']['role'])
                visible = scoped_sync_view(self.auth.state, active['auth'])
                self.assertNotIn(other, visible['PROJECTS'])
                self.assertNotIn(roots[other]['reportRequestId'], json.dumps(visible))
                self.api('list',token=active['session_token'],status=403)
                for key, code in ((own,200),(other,404)):
                    handler = Handler(active['session_token'])
                    handler.path = '/api/report-file?' + urlencode(dict(city='湖州市', kind='research',
                        requestId=roots[key]['reportRequestId'], projectKey=key))
                    report_file(handler,True,lambda:json.dumps(visible),None)
                    self.assertEqual(code,handler.status)
                    if code == 200:
                        self.assertTrue(handler.wfile.getvalue().startswith(b'PK'))
                session('logout', token=active['session_token'])

    def test_worker_failure_retries_checkpoint_only_and_cannot_publish_tampered_source(self):
        pack=self.api('create',city='湖州市',province='浙江省')['pack']
        for _ in range(5):
            self.assertTrue(city_pack.run_once(self.store,self.provider))
        before=len(self.provider.queries)
        with patch.object(self.provider,'_chat',return_value='invalid'):
            for _ in range(3):
                city_pack.run_once(self.store,self.provider)
                self.now+=31
        self.assertEqual('failed',self.store.read(pack['id'])[0]['status'])
        self.api('retry',id=pack['id'])
        self.assertTrue(city_pack.run_once(self.store,self.provider))
        self.assertEqual(before,len(self.provider.queries))
        ready=self.generate()
        with self.base.db() as db:
            db.execute("UPDATE city_originals SET body='changed'")
        self.api('publish',id=ready['id'],projectKey='p',status=409)

    def test_monthly_reports_still_run_without_auto_replacing_pack(self):
        from report_service.website_queue import WebsiteQueue, _automatic_publication
        first, second = self.park('First')['projectKey'], self.park('Second')['projectKey']
        state = self.auth.state
        state['PROJECTS'][first]['baseReportVersion'] = 1
        state['PROJECTS'][second]['baseReportVersion'] = 'legacy'
        for entry in state['ORG_WORKSPACES'].values():
            entry.update(monthlyEnabled=True,nextReportAt=1)
        self.auth.replace(state)
        queue = WebsiteQueue(self.base, self.auth.factory)
        self.assertEqual(2,queue.schedule_monthly(now=1800000000))
        info = self.generate()
        self.api('publish', id=info['id'], projectKey=first)
        by_park = {r['projectKey']: r for r in self.auth.state['REPORT_REQUESTS'] if r.get('scheduledMonth')}
        self.assertFalse(_automatic_publication(by_park[first]))
        self.assertTrue(_automatic_publication(by_park[second]))
        state = self.auth.state
        for req in state['REPORT_REQUESTS']:
            if req.get('scheduledMonth'):
                req['status'] = 'done'
        self.auth.replace(state)
        self.assertEqual(2,queue.schedule_monthly(now=1800000000+32*86400))
        by_park = {r['projectKey']: r for r in self.auth.state['REPORT_REQUESTS'] if r.get('scheduledMonth')}
        self.assertFalse(_automatic_publication(by_park[first]))
        self.assertTrue(_automatic_publication(by_park[second]))

    def test_unverified_only_cannot_publish_and_retains_originals_for_inspection(self):
        real = self.provider._chat
        def deny(messages, **kw):
            response = real(messages, **kw)
            return response.replace('supported','pending')
        self.provider._chat = deny
        pack=self.api('create',city='湖州市',province='浙江省')['pack']
        while city_pack.run_once(self.store,self.provider):
            pass
        failed = self.api('detail',id=pack['id'])['pack']
        self.assertEqual('failed',failed['status'])
        self.assertTrue(failed['facts'])
        self.assertTrue(all(row['status']=='pending' for row in failed['facts']))
        self.assertEqual(2,failed['stats']['documents'])
        self.api('publish',id=pack['id'],projectKey='p',status=409)
        self.api('retry',id=pack['id'])
        self.assertEqual('plan',self.store.read(pack['id'])[1]['step'])

    def test_attempt_counts_survive_rollback_without_inflating_completed_tasks(self):
        pack = self.api('create', city='湖州市', province='浙江省')['pack']
        self.now += 2
        city_pack.run_once(self.store, self.provider)
        with patch.object(self.provider, '_search', side_effect=TimeoutError()):
            city_pack.run_once(self.store, self.provider)
        self.now += 31
        ready = self.generate()
        self.assertEqual(pack['id'], ready['id'])
        metrics, stats = ready['metrics'], ready['stats']
        self.assertEqual(2000, metrics['queueMs'])
        self.assertEqual(3, stats['retriedQueries'])
        self.assertEqual(3, stats['failedAttempts'])
        self.assertEqual(metrics['tasks'] + 3, stats['queries'])
        self.assertEqual(0, metrics['failed'])
        self.assertIn('search', metrics['supplementStageMs'])

    @unittest.skipUnless(os.environ.get('HXZ_TEST_DATABASE_URL'), 'local PostgreSQL fixture only')
    def test_postgres_checkpoint_restart_and_publication(self):
        import psycopg2
        from report_service.full_postgres import PostgresFullStore
        from concurrent.futures import ThreadPoolExecutor
        dsn = os.environ['HXZ_TEST_DATABASE_URL']
        parsed = urlsplit(dsn)
        self.assertIn(parsed.hostname, ('localhost','127.0.0.1'))
        self.assertEqual('/report_ci',parsed.path)
        schema = 'city_test_' + uuid.uuid4().hex
        conn = psycopg2.connect(dsn)
        self.addCleanup(conn.close)
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute('CREATE SCHEMA '+schema)
        try:
            db = dsn + ('&' if '?' in dsn else '?') + 'options=-csearch_path%3D' + schema
            self.store = CityPackStore(PostgresFullStore(db))
            with ThreadPoolExecutor(max_workers=3) as workers:
                packs = list(workers.map(lambda _: self.store.create('浙江省','湖州市'), range(3)))
            self.assertEqual(1, len({p['id'] for p in packs}))
            for _ in range(3):
                city_pack.run_once(self.store,self.provider)
            self.store=CityPackStore(PostgresFullStore(db))
            self.assertEqual(2, self.store.read(packs[0]['id'])[0]['stats']['documents'])
            info = self.generate()
            self.assertEqual(packs[0]['id'],info['id'])
            with self.store.store.db() as c:
                self.assertEqual(2,c.execute('SELECT count(*) FROM city_originals').fetchone()[0])
            a = self.park('P')
            self.api('publish', id=info['id'],projectKey=a['projectKey'])
            self.assertEqual(1,len(self.api('list')['packs'][0]['deliveries']))
        finally:
            with conn.cursor() as cursor:
                cursor.execute('DROP SCHEMA '+schema+' CASCADE')
