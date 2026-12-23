"""End-to-end worker checkpoints with both vendor protocols and no paid requests."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from report_service import city_collect, city_deepseek, city_pack, city_usage
from report_service.city_model import CHAT_URL, city_provider
from report_service.city_pack_store import CityPackStore
from report_service.full_store import FullStore

ENV = dict(OPENAI_API_KEY='openai-test', HXZ_CITY_DEEPSEEK_KEY='dedicated-test',
           DEEPSEEK_API_KEY='old-fallback-test', HXZ_PRIMARY_PROVIDER='openai',
           HXZ_OPENAI_AUX_ENABLED='1', HXZ_ENABLE_LIVE='1')
BODY = '2024年，青枫市地区生产总值为4213.4亿元。'
SOURCE = 'https://public.example.org/report'
GPT = 'https://api.openai.com/v1/responses'


class CityRouting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = CityPackStore(FullStore(Path(tmp.name) / 'city.db'))
        self.uid = self.store.create('示例省', '青枫市')['id']
        self.city = city_provider(ENV)
        self.city._request = self.request
        self.searches = []
        self.chats = []
        self.doc = dict(url=SOURCE, title='2024年青枫市统计公报', text=BODY+'详见当地统计局披露，不能按区县或园区引用。')
        reader = patch('report_service.city_collect.fetch_public_originals', return_value=[self.doc])
        self.reader = reader.start()
        self.addCleanup(reader.stop)

    def request(self, req, *, timeout):
        body = json.loads(req.data)
        if req.full_url == city_deepseek.ENDPOINT:
            self.assertEqual(req.get_header('X-api-key'), 'dedicated-test')
            tier = body['output_config']['effort']
            self.searches.append((tier, body['messages'][0]['content']))
            obj = dict(model='deepseek-flash', type='message', role='assistant', stop_reason='end_turn',
                       usage={'input_tokens': 33, 'output_tokens': 11},
                       content=[dict(type='text', text='虚构的公司已供货'),
                                dict(type='web_search_tool_result',
                                     content=[dict(type='web_search_result', url=SOURCE)])])
        elif req.full_url == GPT:
            self.assertEqual(body['reasoning']['effort'], 'medium')
            self.searches.append(('gpt', body['input']))
            obj = dict(status='completed', usage={'input_tokens': 15, 'output_tokens': 13},
                       output=[dict(type='web_search_call', status='completed', action={'sources':[{'url':SOURCE}]})])
        else:
            self.assertEqual(req.full_url, CHAT_URL)
            self.assertEqual(body['reasoning_effort'], 'high')
            payload = json.loads(body['messages'][1]['content'])
            self.chats.append(payload)
            if 'documents' in payload:
                doc, = payload['documents']
                r = dict(topic='城市基础', kind='stat', subject='青枫市', predicate='地区生产总值',
                         location='青枫市', value='4213.4亿元', period='2024年',
                         evidence=[dict(doc_id=doc['id'], quote=BODY)])
                answer = dict(facts=[r, dict(r, value='5000亿元')])
            else:
                answer = dict(reviews=[{'id':f['id'], 'verdict':'supported'} for f in payload['facts']])
            obj = dict(usage={'prompt_tokens':120, 'completion_tokens':40},
                       choices=[dict(message={'content':json.dumps(answer)})])
        return 200, json.dumps(obj).encode(), req.full_url

    def finish(self):
        for _ in range(24):
            self.assertTrue(city_pack.run_once(self.store, self.city))
            info, data = self.store.read(self.uid)
            if info['status'] in ('ready', 'failed'):
                return info, data
        self.fail('unbounded city job')

    def test_real_worker_twelve_primary_then_gap_routes_only_originals_reach_review(self):
        info, data = self.finish()
        m = data['metrics']
        self.assertEqual('ready', info['status'])
        self.assertEqual(len(data['initialTasks']), 12)
        self.assertEqual(12, sum(t == 'high' for t,q in self.searches))
        self.assertEqual({'high','max','gpt'}, {t for t,q in self.searches})
        self.assertEqual(6, len(m['supplements']))
        self.assertEqual(18, len(m['searchReceipts']))
        self.assertEqual(12, len(m['coverage']))
        self.assertEqual(20, m['cost']['attempts'])
        self.assertEqual(0, m['cost']['unmetered'])
        self.assertEqual(['extract', 'review'], [r['stage'] for r in m['modelReceipts']])
        self.assertTrue(all(row['toolCalls']==1 for row in m['searchReceipts'] if row['tier']=='gpt'))
        self.assertNotIn('虚构的公司', json.dumps(self.chats,ensure_ascii=False))
        self.assertNotIn('dedicated-test', json.dumps(data))
        self.assertEqual(1, len(data['documents']))
        self.assertEqual(1, self.reader.call_count)
        self.assertEqual(1, info['stats']['verified'])
        self.assertEqual(1, info['stats']['pending'])
        self.assertEqual(1, len(self.chats[1]['facts']))

    def test_only_timeouts_are_requeued_and_successes_survive(self):
        initial = city_collect.plan('示例省','青枫市')
        counts = Counter()
        discover = self.city.discover_city

        def fault(task):
            counts[task['id']] += 1
            if task['number']==1 and task['tier']=='high' and counts[task['id']]==1:
                raise TimeoutError()
            return discover(task)

        self.city.discover_city = fault
        info, data = self.finish()
        self.assertEqual('ready',info['status'])
        self.assertEqual([2]+[1]*11,[counts[t['id']] for t in initial])
        self.assertEqual(18,data['metrics']['tasks'])
        self.assertEqual(19,info['stats']['queries'])
        self.assertEqual(1,info['stats']['retriedQueries'])
        self.assertEqual(0,info['stats']['failedQueries'])
        self.assertEqual(1,data['metrics']['cost']['unmetered'])

    def test_rejected_key_pauses_before_budget_is_spent_and_can_resume(self):
        self.city._request = lambda req, **kw: (401, b'', req.full_url)
        info, data = self.finish()
        self.assertEqual('failed', info['status'])
        self.assertIn('授权',info['error'])
        self.assertEqual([401]*3,[r['httpStatus'] for r in data['metrics']['searchReceipts']])
        self.assertEqual(0,data['cursor'])
        self.store.retry(self.uid)
        self.city._request = self.request
        info, data = self.finish()
        self.assertEqual('ready',info['status'])
        self.assertEqual(3,data['metrics']['cost']['unmetered'])
        self.assertEqual(3,info['stats']['retriedQueries'])

    def test_service_outage_falls_back_within_six_calls_no_empty_package(self):
        def failure(req,**kwargs):
            return 503, b'', req.full_url
        self.city._request = failure
        info, data = self.finish()
        self.assertEqual('failed',info['status'])
        self.assertEqual(0,info['stats']['verified'])
        self.assertEqual(Counter(high=12,gpt=6),Counter(r['tier'] for r in data['metrics']['searchReceipts']))
        self.assertFalse(self.reader.called)

    def test_originals_and_reserves_are_isolated_from_model_text(self):
        def read(urls, **kwargs):
            if SOURCE in urls:
                return [dict(url=SOURCE, attachments=[SOURCE+'.pdf', 'http://localhost/sample.pdf'])]
            return [dict(self.doc,url=SOURCE+'.pdf')]
        self.reader.side_effect = read
        task = dict(city_collect.plan('示例省','青枫市')[0],tier='high',number=1)
        got = city_collect.collect([task],self.city)
        self.assertEqual([SOURCE+'.pdf'],self.reader.call_args.args[0])
        self.assertEqual('fetched',got['documents'][0]['retrieval'])
        self.assertEqual(2,got['metrics']['urls'])

    def test_explicit_modes_and_legacy_configuration(self):
        legacy = {k:v for k,v in ENV.items() if k!='HXZ_CITY_DEEPSEEK_KEY'}
        self.assertFalse(city_provider(legacy).tiered)
        self.assertTrue(city_provider(dict(legacy,HXZ_CITY_RESEARCH_MODE='tiered')).tiered)
        self.assertFalse(city_provider(dict(ENV,HXZ_CITY_RESEARCH_MODE='openai')).tiered)
        with self.assertRaises(ValueError):
            city_provider(dict(legacy,HXZ_CITY_RESEARCH_MODE='tiered',DEEPSEEK_API_KEY=''))
        with self.assertRaises(ValueError):
            city_provider(dict(legacy,HXZ_CITY_RESEARCH_MODE='unknown'))

    def test_cost_uses_exclusive_cached_and_written_input_and_actual_tools(self):
        usage = city_usage.openai(dict(usage=dict(input_tokens=100,output_tokens=20,
                                   input_tokens_details=dict(cached_tokens=30,cache_write_tokens=20)),
                            output=[dict(type='web_search_call',status=s) for s in ('completed','searching')]))
        cost = city_usage.totals(dict(searchReceipts=[dict(usage,tier='gpt'),dict(tier='max')]))
        self.assertAlmostEqual((50*8+30*.4+20*10+20*40+10000)*7/1e6,cost['estimatedCNY'])
        self.assertEqual(1,cost['unmetered'])

    def test_safe_health_and_resume_guard_before_any_paid_step(self):
        from report_service.hosted import engine_status
        self.assertEqual('tiered',engine_status(ENV)['city_research_mode'])
        self.assertNotIn('dedicated-test',json.dumps(engine_status(ENV)))
        self.assertEqual('misconfigured',engine_status(dict(ENV,HXZ_CITY_RESEARCH_MODE='bad'))['city_research_mode'])
        self.assertTrue(city_pack.run_once(self.store, None))
        info, _ = self.store.read(self.uid)
        self.assertEqual('failed',info['status'])
        self.store.retry(self.uid)
        for _ in range(5):
            self.assertTrue(city_pack.run_once(self.store,self.city))
        info, d = self.store.read(self.uid)
        self.assertEqual('extract',d['step'])
        legacy = city_provider(dict(ENV,HXZ_CITY_RESEARCH_MODE='openai'))
        with patch.object(legacy,'_request') as transport:
            self.assertTrue(city_pack.run_once(self.store,legacy))
            self.assertFalse(transport.called)
        info, saved = self.store.read(self.uid)
        self.assertEqual('failed',info['status'])
        self.assertEqual(d['queue'], saved['queue'])
        self.store.retry(self.uid)
        self.assertEqual('ready',self.finish()[0]['status'])

    def test_failed_attachment_retried_when_parent_is_cached(self):
        reads = []
        def read(urls, **kwargs):
            if SOURCE in urls:
                return [dict(self.doc, attachments=[SOURCE+'.pdf'])]
            reads.extend(urls)
            if len(reads)==1:
                return [{'url': SOURCE+'.pdf','error': 'timeout'}]
            return [dict(self.doc, url=SOURCE+'.pdf', text='附件原文。'+self.doc['text'])]

        self.reader.side_effect=read
        for _ in range(3):
            self.assertTrue(city_pack.run_once(self.store,self.city))
        info, d = self.store.read(self.uid)
        self.assertEqual([SOURCE+'.pdf']*2,reads)
        self.assertEqual(2,info['stats']['documents'])
        self.assertNotIn('pdfIndex',d['metrics'])
        self.assertTrue(all('attachments' not in doc for doc in d['documents']))
