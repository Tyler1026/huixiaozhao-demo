"""The city-package route must cover products without treating a batch as a fact."""
import json
import unittest
from unittest.mock import patch

from backend.chain_facts import attach_source_statements
from backend.chain_node_research import annotate_research, merge_node_research, validated_supplement
from backend.topic_research import research_topic, search_plan
from test_chain_city_targeted import CTX, BASE, PRODUCT, OPERATION, bundle, graph, Handler, state, serve_topic_chain
from test_topic_research import FakeSearch


class CityGroupTests(unittest.TestCase):
    def test_prioritize_operations_without_dropping_queries(self):
        args = (CTX['city'], CTX['topic'], 'chain')
        default = search_plan(*args)
        ordered = search_plan(*args, local_first=True)
        self.assertCountEqual(default, ordered)
        self.assertIn('已投产 已交付', ordered[0])
        self.assertIn('外部依赖', ordered[2])

    def test_all_ten_public_names_get_a_worker_and_late_position_can_supply_a_quote(self):
        class SlowPage(FakeSearch):
            def _search(self, query, count):
                self.metrics['deadline'] = self.chain_search_deadline
                return dict(super()._search(query, count), partial_timeout=True)

        provider = SlowPage([dict(url='https://www.huzhou.gov.cn/fixture.html', text=OPERATION,
                                  title='样例月度经营情况')])
        names = ['半导体产品' + chr(65+i) for i in range(9)]
        targets = [*names, {'name': PRODUCT, 'public_company':'湖州甲材料有限公司', 'notes':'PRIVATE'}]
        out = research_topic(**CTX, mode='chain', city_chain=True, provider=provider,
                             basis=['PRIVATE'], questions=['PRIVATE'], deadline_seconds=3,
                             node_targets=['解决方案', '某人@样例', '13900000000', *targets, '超限'])
        sent = ' '.join(provider.calls)
        self.assertEqual(len(provider.calls), 3)
        self.assertTrue(all(sent.count(n) == 1 for n in names + [PRODUCT]))
        self.assertNotRegex(sent, 'PRIVATE|@|13900000000|超限|解决方案')
        self.assertIn('湖州甲材料有限公司', sent)
        self.assertNotIn('chain_search_deadline', vars(provider))
        self.assertTrue(provider.metrics['deadline'])
        self.assertEqual(out['status'], 'pending')
        self.assertEqual([e['code'] for e in out['errors']], ['research_deadline'] * 3)
        self.assertEqual([e['quote'] for e in out['evidence']], [OPERATION])

    def test_batch_success_is_not_every_products_evidence(self):
        other = '超高纯金属溅射靶材'
        base = bundle([BASE, f'外地半导体厂商提到{other}的制备工艺。没有其他记录。'])
        for extra, expected, city in (([OPERATION], 1, 1), ([BASE], 0, 0),
                                      (['外地工厂的碳化硅衬底已经量产，配套半导体行业设备。'], 1, 0)):
            result = graph(base, [PRODUCT, other])
            targets = [dict(id=n['id'], name=n['name']) for g in result['chain'] for n in g['nodes']]
            self.assertEqual(len(targets), 2)
            valid = validated_supplement(bundle(extra), base, CTX, targets)
            merged = merge_node_research(base, valid, targets, max_new=4)
            attach_source_statements(result, merged, CTX)
            annotate_research(result, merged)
            counts = merged['node_research']['coverage']
            self.assertEqual(counts['completed'], 2)
            self.assertEqual((counts['new_originals'], counts['city_related_originals']), (expected, city))

    def test_late_government_original_is_not_displaced_by_unverified_sites(self):
        class LocalDiscovery(FakeSearch):
            _openai_search_first = True
            search_provider = 'brave'

            def _search(self, query, count):
                return {'results': self.results[:count]}

        urls = [f'https://unverified{i}.example/item' for i in range(7)] + ['https://www.huzhou.gov.cn/local']
        source = LocalDiscovery([dict(url=url, text=OPERATION, title='公开材料') for url in urls])
        out = research_topic(**CTX, mode='chain', city_chain=True, provider=source, node_targets=[PRODUCT])
        self.assertEqual([e['url'] for e in out['evidence']], urls[-1:])
        self.assertEqual(out['evidence'][0]['retrieval_provider'], 'openai_discovery_public_original')

    def test_route_covers_22_nodes_in_three_bounded_waves_even_with_a_late_start(self):
        topic = CTX['topic']
        data = state()
        data['PROJECTS']['p'].update(CTX)
        data['REPORTSTATE']['p'] = dict(topic=topic, aiReportByTopic={topic:'保留的五章报告'}, phaseByTopic={topic:2})
        handler = Handler(data)
        names = ['半导体电子材料产品' + chr(65+i) for i in range(22)]
        base = bundle(['本月公开的半导体产业材料提到' + n + '的加工工艺与用途。' for n in names])
        requests, now = [], [0.]

        def fetch(city, name, **kwargs):
            self.assertTrue(kwargs['city_chain'])
            if not kwargs.get('node_targets'):
                now[0] = 160
            else:
                requests.append(kwargs)
                now[0] += kwargs['deadline_seconds']
            return dict(CTX, evidence=[], sources={}, status='pending')

        with patch('backend.topic_chain_route.require_session', return_value=handler._principal):
            serve_topic_chain(handler, dict(projectKey='p', reportRequestId='r1', topic=topic,
                              purpose='chain_map', mode='chain', stream=True),
                              complete=lambda *_: {'nodes':[]}, audit=lambda _:None,
                              package_loader=lambda *_:base, research=fetch, clock=lambda:now[0],
                              build=lambda *_: graph(base, names),
                              assessment_builder=lambda *_: {'assessment': {}, 'node_assessments': {}},
                              reasoning_builder=lambda *_:{})
        self.assertEqual(handler.writes, 1, handler.wfile.getvalue().decode()[-330:])
        self.assertEqual([r['deadline_seconds'] for r in requests], [40, 40, 40])
        self.assertEqual([len(r['node_targets']) for r in requests], [10,10,2])
        self.assertCountEqual([n for r in requests for n in r['node_targets']], names)
        self.assertNotIn('保留的五章报告', json.dumps(requests, default=str, ensure_ascii=False))
        self.assertLessEqual(now[0], 280)
