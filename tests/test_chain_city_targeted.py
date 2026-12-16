"""City packages, public node research and preservation of existing evidence."""
import copy
import json
import unittest
from unittest.mock import patch

from backend.chain_node_research import (annotate_research, city_targets, merge_node_research,
                                         validated_supplement)
from backend.topic_chain import normalize_chain_plan
from backend.topic_chain_route import serve_topic_chain
from test_topic_chain import research
from test_topic_chain_route import Handler, state

CTX = dict(city='湖州市', topic='半导体电子材料补链')
PRODUCT = '碳化硅衬底'
BASE = '外地半导体设备企业披露的碳化硅衬底涉及多项工艺。未披露本地订单。'
OPERATION = '湖州某厂的碳化硅衬底已正式量产。产品的外供规模仍需核实。'
RISK = '湖州测试材料有限公司的碳化硅衬底交付延期，现有订单的履约风险仍待核实。'


def bundle(quotes):
    result = research(quotes, CTX['topic'], 'https://fixture.example/controlled.html')
    result.update(CTX)
    for row in list(result['sources'].values()) + result['evidence']:
        row.update(title='月度经营记录', source_type='disclosure')
    return result


def graph(findings, names):
    return normalize_chain_plan({'nodes': [dict(name=name, lane='中游', role_basis='用于半导体衬底的加工生产',
               evidence_ids=[s['id'] for s in findings['evidence'] if name in s['quote']]) for name in names]},
               findings, CTX)


class CityTargetTests(unittest.TestCase):
    def test_search_families_not_evidence_families(self):
        base = bundle([RISK, '半导体材料企业披露了重掺硅片和轻掺硅片的产品用途，尚未明确采购信息。'])
        result = graph(base, ['重掺硅片', '轻掺硅片', PRODUCT])
        targets = city_targets(result, {}, base, dict(CTX, chunks=['私密访谈']))
        self.assertEqual([t['name'] for t in targets], [PRODUCT, '硅片'])
        self.assertEqual(targets[0]['public_company'], '湖州测试材料有限公司')
        self.assertEqual(len(targets[1]['members']), 2)
        self.assertNotIn('私密访谈', str(targets))
        self.assertNotIn('私密访谈', str(city_targets(
            {'chain': [{'nodes': [{'id':'private', 'name':'私密访谈'}]}]}, {}, base, CTX)))

    def test_bound_public_targets_cap_and_coverage(self):
        names = ['电子材料产品' + chr(65+i) for i in range(16)]
        base = bundle(['湖州某厂近期披露了' + name + '的中试规划，具体时间未定。' for name in names])
        result = {'chain': [{'nodes': [{'id': name, 'name': name} for name in names]}]}
        targets = city_targets(result, {}, base, CTX)
        self.assertEqual([target['name'] for target in targets], names)

    def test_existing_operation_does_not_hide_new_counterevidence(self):
        base = bundle([OPERATION])
        result = graph(base, [PRODUCT])
        node = result['chain'][1]['nodes'][0]
        ratings = {'node_assessments': {node['id']: {'judgment': {'level': 'strong'}}}}
        self.assertEqual(city_targets(result, ratings, base, CTX), [])
        annotate_research(result, base)
        self.assertEqual(base['node_research']['coverage']['existing'], 1)
        targets = city_targets(result, ratings, bundle([OPERATION, RISK]), CTX)
        self.assertEqual([t['name'] for t in targets], [PRODUCT])

    def test_originals_survive_duplicate_truncated_and_cross_city_results(self):
        base = bundle([BASE])
        targets = [{'id':'n', 'name':PRODUCT}]
        extra = bundle([OPERATION, RISK, '湖州某厂的芯片封装业务交付情况仍需进一步核对确认。'])
        sanitized = validated_supplement(extra, base, CTX, targets)
        out = merge_node_research(base, sanitized, targets, max_new=1)
        self.assertEqual([r['quote'] for r in out['evidence']], [BASE, RISK])
        self.assertEqual(out['node_research']['truncation']['discarded_evidence_count'], 1)
        first = next(iter(base['sources']))
        duplicate = copy.deepcopy(base)
        duplicate['sources'][first]['title'] = '覆盖原件信息'
        again = merge_node_research(out, duplicate, targets, max_new=1)
        self.assertEqual(again['sources'][first], base['sources'][first])
        for field in ('city', 'topic'):
            bad = dict(extra, **{field:'错误范围'})
            self.assertFalse(validated_supplement(bad, base, CTX, targets).get('evidence'))
        extra['sources'][next(iter(extra['sources']))]['fulltext'] = '无效正文'
        self.assertFalse(validated_supplement(extra, base, CTX, targets)['evidence'])

    def exercise(self, outcome, elapsed=0):
        data = state()
        data['PROJECTS']['p'].update(CTX)
        topic = CTX['topic']
        data['REPORTSTATE']['p'] = dict(topic=topic, aiReportByTopic={topic:'待保留的研判报告'})
        handler = Handler(data)
        base = bundle([BASE])
        requests, offered = [], []

        def retrieve(city, name, **kwargs):
            if not kwargs.get('node_targets'):
                return dict(CTX, evidence=[], sources={}, status='ready')
            requests.append(kwargs)
            if outcome == 'failed':
                raise RuntimeError('模拟检索不可用')
            return bundle([OPERATION])

        def model(system, prompt, tokens):
            node = json.loads(prompt)['nodes'][0]
            offered.extend(s['quote'] for s in node['sources'])
            return {'nodes':[dict(id=node['id'], grade='A', reason='原文有对应进展。',
                    action='核实具体产品规格。', evidence_ids=[node['sources'][0]['id']])]}

        ticks = iter([0])
        with patch('backend.topic_chain_route.require_session', return_value=handler._principal):
            serve_topic_chain(handler, dict(projectKey='p', reportRequestId='r1', topic=topic,
                              purpose='chain_map', mode='chain', stream=True),
                              complete=model, audit=lambda _: None, package_loader=lambda *_: base,
                              research=retrieve, clock=lambda: next(ticks, elapsed),
                              build=lambda *_: graph(base, [PRODUCT]),
                              assessment_builder=lambda *_: {'assessment': {}, 'node_assessments': {}},
                              reasoning_builder=lambda *_: {})
        self.assertEqual(handler.writes, 1, handler.wfile.getvalue().decode()[-500:])
        saved = handler.data['REPORTSTATE']['p']
        self.assertEqual(saved['aiReportByTopic'][topic], '待保留的研判报告')
        node = saved['chainByTopic'][topic][1]['nodes'][0]
        return requests, offered, node, saved['chainEvidenceByTopic'][topic]['nodeResearch']

    def test_city_route_targets_late_in_budget_before_grading(self):
        calls, sources, node, summary = self.exercise('success', elapsed=152)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['node_targets'], [PRODUCT])
        self.assertNotIn('basis', calls[0])
        self.assertTrue(calls[0]['city_chain'])
        self.assertEqual(calls[0]['deadline_seconds'], 45)
        self.assertEqual(sources, [OPERATION, BASE])
        self.assertEqual(node['development_analysis']['grade'], 'A')
        self.assertEqual(summary['coverage']['completed'], 1)
        self.assertEqual(summary['coverage']['new_originals'], 1)
        self.assertEqual(summary['coverage']['city_related_originals'], 1)
        self.assertEqual(node['research_status'], 'ready')

    def test_failed_and_skipped_search_keep_base_and_distinct_states(self):
        for elapsed, label in [(0,'unavailable'), (280,'deferred')]:
            with self.subTest(label=label):
                calls, sources, node, summary = self.exercise('failed', elapsed)
                self.assertEqual(len(calls), int(not elapsed))
                self.assertEqual(sources, [BASE])
                self.assertEqual(node['research_status'], label)
                self.assertEqual(node['development_analysis']['grade'], 'P')
                self.assertEqual(summary['coverage']['completed'], 0)
