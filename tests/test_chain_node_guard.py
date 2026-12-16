"""Offline controls for evidence selection and provisional node grades."""
import json
import unittest
from unittest.mock import Mock, patch

from backend.chain_assessment import build_assessment
from backend.chain_facts import attach_source_statements
from backend.chain_node_analysis import analyze_nodes
from backend.chain_weakness import _candidate
from backend.topic_chain import chain_source_catalog, normalize_chain_plan
from backend.topic_chain_route import serve_topic_chain
from test_topic_chain import nodes, plan, research
import test_topic_chain_route as route

CONTEXT = {'topic': '半导体电子材料补链', 'city': '湖州市'}
PRODUCT = '碳化硅衬底'


def source(key, quote, scope='city_related'):
    return {'id': key, 'quote': quote, 'source_scope': scope}


def proposal(grade, reason='原文提到该环节。', action='核实工厂地址与产品规格。', refs=('s',)):
    return dict(id='node', grade=grade, reason=reason, action=action, evidence_ids=list(refs))


class NodeSelectionTests(unittest.TestCase):
    def select(self, quotes, names):
        bundle = research(quotes, topic=CONTEXT['topic'])
        bundle.update(city=CONTEXT['city'])
        request = plan(bundle, names)
        for node in request['nodes']:
            node.update(lane='下游', role_basis='作为具体产品的下游应用场景')
        graph = normalize_chain_plan(request, bundle, CONTEXT)
        attach_source_statements(graph, bundle, CONTEXT)
        return {n['name']: n for n in nodes(graph)}

    def test_paperwork_generic_terms_and_independent_businesses_are_not_nodes(self):
        names = ['集成电路企业产品供应信息表', '集成电路企业产品需求信息表', '解决方案',
                 '终端应用', '农贸冷链物流', '睡眠解决方案', '集成电路企业产品供应与需求信息表']
        good = ['电子级粘合剂', '超高纯金属溅射靶材', '物理气相沉积（PVD）工艺']
        selected = self.select([
            '湖州集成电路装备与材料对接会的附件为产品供需表模板。' + '、'.join(names[:2] + names[-1:]),
            '半导体封装材料已开始研发，另一业务涉及农贸冷链物流、睡眠解决方案和终端应用。',
            '公司主营业务包括半导体材料、农贸冷链物流、睡眠解决方案。',
            '企业填报产品供应信息表，披露了用于半导体封装的电子级粘合剂。',
            '超高纯金属溅射靶材主要用于集成电路芯片的物理气相沉积（PVD）工艺。',
        ], names + good)
        self.assertEqual(set(selected), set(good))

    def test_specific_materials_and_adjacent_application_list_survive(self):
        names = ['电子组装', '汽车电子', '电子胶', '抛光液', '晶体衬底']
        selected = self.select(['公司生产电子胶，广泛用于集成电路封装、电子组装和汽车电子。',
                                '本次展会实际展出抛光液、晶体衬底，厂址仍待确认。'], names)
        self.assertEqual(set(selected), set(names))

    def test_role_explanation_cannot_publish_invented_local_operation(self):
        bundle = research(['湖州拟建设碳化硅衬底项目，尚未披露建设计划和具体交付安排。'], topic=CONTEXT['topic'])
        bundle['city'] = CONTEXT['city']
        request = plan(bundle, [PRODUCT])
        request['nodes'][0].update(lane='上游', role_basis='湖州碳化硅衬底项目已全面投产。')
        graph = normalize_chain_plan(request, bundle, CONTEXT)
        self.assertNotIn('已全面投产', json.dumps(graph, ensure_ascii=False))
        self.assertEqual(graph['unclassified'][0]['name'], PRODUCT)

    def test_late_attachment_cannot_borrow_shared_word_across_industries(self):
        correct = '半导体封装使用的电子级粘合剂主要用于电子组装，具体采购数量尚未披露。'
        unrelated = '公司从事半导体设备研发。另一子公司为家居灯具提供电子组装业务。'
        node = self.select([correct, unrelated], ['电子组装'])['电子组装']
        self.assertEqual([s['quote'] for s in node['sources']], [correct])
        self.assertEqual([s['statement'] for s in node['facts']], [correct])

    def test_assessment_and_review_cannot_reintroduce_other_business(self):
        name = '电子组装'
        bundle = research(['半导体封装所需电子胶已用于电子组装，实际需求仍需核对。',
                           '湖州市家居灯具的电子组装工厂已经开始量产并完成交付。'], topic=CONTEXT['topic'])
        bundle['city'] = CONTEXT['city']
        for src in bundle['sources'].values():
            src['title'] = '本地产业简报'
        graph = normalize_chain_plan(plan(bundle, [name]), bundle, CONTEXT)
        result = build_assessment(CONTEXT, bundle, graph, lambda *_: {'findings': []})
        self.assertEqual(result['assessment']['level'], 'unknown')
        row = dict(node_id='node', level='strong', dimension='supply', scope='local',
                   reason='有供给线索。', action='核查。', comparison='存在交付。',
                   premises=[dict(role='operation', evidence_id=bundle['evidence'][1]['id'],
                                  subject=name, sentence_index=0)])
        self.assertIsNone(_candidate(row, {'node': name}, chain_source_catalog(bundle, CONTEXT), CONTEXT))

    def test_real_operation_does_not_prove_submitted_demand_in_action(self):
        bundle = research(['湖州集成电路制造所需碳化硅衬底已经实现批量交付。'], topic=CONTEXT['topic'])
        bundle['city'] = CONTEXT['city']
        for src in bundle['sources'].values():
            src['title'] = '本地产业简报'
        row = dict(node_id='node', level='strong', dimension='supply', scope='local',
                   reason='有供给线索。', action='核实湖州企业已提交的具体需求品类。', comparison='存在交付。',
                   premises=[dict(role='operation', evidence_id=bundle['evidence'][0]['id'],
                                  subject=PRODUCT, sentence_index=0)])
        out = _candidate(row, {'node': PRODUCT}, chain_source_catalog(bundle, CONTEXT), CONTEXT)
        self.assertEqual(out['level'], 'strong')
        self.assertNotIn('已提交', out['action'])


class DevelopmentTests(unittest.TestCase):
    def analyze(self, sources, row):
        node = dict(id='node', name=PRODUCT, sources=sources)
        graph = {'chain': [{'nodes': [node]}]}
        self.complete = Mock(return_value={'nodes': [row]})
        analyze_nodes(CONTEXT, graph, self.complete)
        return node['development_analysis']

    def test_stage_needs_its_own_local_activity_even_when_prose_is_neutral(self):
        for grade, quote in [('A', '湖州拟建碳化硅衬底产线，尚未开工。'),
                             ('A', '湖州开展碳化硅衬底产业培育。'),
                             ('A', '湖州已签署碳化硅衬底生产合同。'),
                             ('A', '湖州碳化硅衬底生产线已具备投产条件。'),
                             ('A', '湖州现有碳化硅衬底订单已经延期交付。'),
                             ('A', '湖州正在研发碳化硅衬底，成都工厂已经量产。'),
                             ('A', '湖州公司注册在本地，苏州市工厂已投产碳化硅衬底。'),
                             ('B', '湖州对接会名录中提及碳化硅衬底。'),
                             ('C', '湖州企业尚未开展碳化硅衬底中试。')]:
            with self.subTest(quote=quote):
                result = self.analyze([source('s', quote)], proposal(grade))
                self.assertEqual(result['grade'], 'P')

    def test_supported_stages_and_specific_question_remain(self):
        for grade, quote in [('A', '湖州工厂已批量生产碳化硅衬底。'),
                             ('B', '湖州规划建设碳化硅衬底产线。'),
                             ('C', '湖州正在开展碳化硅衬底中试。'),
                             ('P', '湖州对接会材料中列举了碳化硅衬底。')]:
            with self.subTest(grade=grade):
                action = '请向项目方核实是否签约，核对实际生产地点。'
                result = self.analyze([source('s', quote)], proposal(grade, quote, action))
                self.assertEqual((result['grade'], result['action']), (grade, action))
                self.assertEqual(result['evidence_ids'], ['s'])

    def test_risky_reason_or_action_must_be_removed_even_on_p(self):
        for grade, scope, quote, reason, action in [
            ('A', 'city_related', '湖州拟建碳化硅衬底生产线，尚未开工。', '本地已投产三座工厂。', '安排对接。'),
            ('A', 'industry_background', '苏州工厂已量产碳化硅衬底。', '湖州已量产碳化硅衬底。', '安排对接。'),
            ('P', 'industry_background', '苏州工厂已量产碳化硅衬底。', '本地已量产碳化硅衬底。', '安排对接。'),
            ('P', 'city_related', '湖州市发布碳化硅衬底供需信息表模板。', '本地有空表。', '核实湖州企业已提交的具体需求品类。'),
            ('B', 'city_related', '湖州规划建设碳化硅衬底项目。', '湖州项目已投产。', '核实采购数量。'),
        ]:
            with self.subTest(grade=grade, scope=scope, reason=reason):
                out = self.analyze([source('s', quote, scope)], proposal(grade, reason, action))
                self.assertEqual(out['grade'], 'P')
                self.assertNotEqual(out['reason'], reason)
                self.assertNotEqual(out['action'], action)

    def test_no_source_never_authorizes_free_text_or_starts_a_model_request(self):
        out = self.analyze([], proposal('P', '湖州已全面投产。', refs=[]))
        self.assertNotIn('全面投产', out['reason'])
        self.complete.assert_not_called()

    def test_malformed_grade_does_not_abort_the_graph(self):
        out = self.analyze([source('s', '湖州工厂已批量生产碳化硅衬底。')], proposal(['A']))
        self.assertEqual(out['grade'], 'P')
        self.assertEqual(out['status'], 'incomplete')

    def test_local_delivery_risk_outside_first_four_survives_background_only_answer(self):
        sources = [source(str(i), '外地企业生产碳化硅衬底。', 'industry_background') for i in range(5)]
        sources.append(source('risk', '湖州某企业与外省企业签署合同，约定交付碳化硅衬底。仅完成交付进度6.74%。'))
        out = self.analyze(sources, proposal('P', '仅有外地行业背景。', refs=['0']))
        sent = json.loads(self.complete.call_args.args[1])['nodes'][0]['sources']
        self.assertEqual(len(sent), 4)
        self.assertIn('risk', [s['id'] for s in sent])
        self.assertNotIn('仅有外地', out['reason'])
        self.assertIn('risk', out['evidence_ids'])
        self.assertIn('交付', out['action'])

    def test_source_ids_not_in_model_input_cannot_ground_an_answer(self):
        sources = [source(str(i), '湖州工厂已批量生产碳化硅衬底。') for i in range(5)]
        out = self.analyze(sources, proposal('A', refs=['4']))
        self.assertEqual(out['grade'], 'P')
        self.assertFalse(out['evidence_ids'])

    def test_route_analyzes_once_after_attaching_all_matching_passages(self):
        # The initial selector cites only a background reference. A same-node
        # local risk elsewhere in the package becomes visible at attachment.
        handler = route.Handler(route.state())
        bundle = research(['外地商业火箭总装测试平台建设规划尚在研究阶段，具体项目有待核查。',
                           '闵行区商业火箭总装测试平台出现交付延期及履约风险，具体情况仍需核查。'],
                          topic='商业火箭')
        first, risk = [s['id'] for s in bundle['evidence']]
        def build(context, findings, complete):
            return normalize_chain_plan({'nodes': [{'name': '商业火箭总装测试平台', 'evidence_ids': [first]}]},
                                        findings, context)
        seen = []
        def complete(system, prompt, budget):
            node = json.loads(prompt)['nodes'][0]
            seen.append([s['id'] for s in node['sources']])
            return {'nodes': [dict(proposal('P', '仅有外地行业背景。', refs=[first]), id=node['id'])]}
        with patch('backend.topic_chain_route.require_session', return_value=handler._principal):
            serve_topic_chain(handler, route.ChainRouteTests().body(handler), complete=complete, audit=lambda _: None,
                              package_loader=lambda *_: bundle, research=lambda *a, **kw: bundle, build=build,
                              assessment_builder=lambda *_: {'assessment': {}, 'node_assessments': {}},
                              reasoning_builder=lambda *_: {})
        self.assertEqual(len(seen), 1)
        self.assertIn(risk, seen[0])
        self.assertEqual(handler.writes, 1)
        stored = handler.data['REPORTSTATE']['p']['chainByTopic']['商业火箭'][1]['nodes'][0]
        self.assertIn(risk, stored['development_analysis']['evidence_ids'])


if __name__ == '__main__':
    unittest.main()
