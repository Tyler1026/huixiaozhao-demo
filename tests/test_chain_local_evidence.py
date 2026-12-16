"""Controlled checks for passage scope and development evidence on a city graph."""
import copy
import json
import unittest
from unittest.mock import Mock

from backend.chain_node_analysis import analyze_nodes
from backend.city_chain_supplement import passage_scope, supplement_city_chain
from backend.topic_chain import chain_source_catalog
from test_topic_chain import research


CONTEXT = {'city': '湖州市', 'topic': '半导体电子材料补链'}
PRODUCT = '碳化硅衬底'
LOCAL = '本月披露进展如下。湖州某厂的碳化硅衬底已正式量产。'
OTHER = '成都工厂的碳化硅衬底已正式量产，目前已向客户交付。'


def evaluate(sources, grade='A', reason='原文披露了相关进展。', complete=None):
    node = dict(id='node', name=PRODUCT, sources=sources)
    proposal = dict(id='node', grade=grade, reason=reason, action='核实当前产量和客户要求。',
                    evidence_ids=[s['id'] for s in sources])
    analyze_nodes(CONTEXT, {'chain': [{'nodes': [node]}]},
                  complete or (lambda *_: {'nodes': [proposal]}))
    return node['development_analysis']


def source(quote):
    return dict(id='s', quote=quote, source_scope=passage_scope(quote, CONTEXT['city']))


class PassageScopeTests(unittest.TestCase):
    def test_same_document_reordering_cannot_hide_or_transfer_local_status(self):
        extra = research([OTHER, LOCAL], topic=CONTEXT['topic'], url='https://fixture.example/monthly')
        extra.update(CONTEXT)
        archive = next(iter(extra['sources'].values()))
        archive.update(title='产销月报', source_type='disclosure')
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                inputs = copy.deepcopy(extra)
                if reverse:
                    inputs['evidence'].reverse()
                merged = supplement_city_chain(dict(CONTEXT, evidence=[], sources={}), inputs, CONTEXT)
                self.assertEqual({row['quote']: row['source_scope'] for row in merged['evidence']},
                                 {LOCAL: 'city_related', OTHER: 'industry_background'})
                # Simulate a pre-existing city package with a document-wide label.
                merged['sources'][archive['id']]['source_scope'] = merged['evidence'][0]['source_scope']
                records = chain_source_catalog(merged, CONTEXT)
                self.assertEqual(len(records), 2)
                for row in extra['evidence']:
                    record = records[row['id']]
                    is_local = row['quote'] == LOCAL
                    self.assertEqual(record['quote'], row['quote'])
                    self.assertEqual(record['source_scope'], 'city_related' if is_local else 'industry_background')
                    result = evaluate([record])
                    self.assertEqual(result['grade'], 'A' if is_local else 'P')
                    self.assertEqual(result['evidence_state'], 'supported' if is_local else 'industry_background')

    def test_city_title_needs_a_local_reference_and_cannot_override_another_city(self):
        title = '湖州市产业进展'
        self.assertEqual(passage_scope('本市工厂已量产碳化硅衬底。', '湖州市', title), 'city_related')
        for quote in (OTHER, '工厂已量产碳化硅衬底。', '苏州市当地工厂已量产碳化硅衬底。'):
            self.assertEqual(passage_scope(quote, '湖州市', title), 'industry_background')


class LocalStageTests(unittest.TestCase):
    def test_adjacent_bare_predicate_works_without_modifying_archived_text(self):
        for stage, actor, predicate in [('A', '湖州某厂的碳化硅衬底', '已正式量产'),
                                        ('B', '湖州市碳化硅衬底项目', '已开工'),
                                        ('C', '湖州工厂的碳化硅衬底', '正在中试')]:
            for comma in ('', '，', ', '):
                with self.subTest(stage=stage, comma=comma):
                    quote = actor + comma + predicate + '。'
                    original = source(quote)
                    outcome = evaluate([original], stage, actor + predicate + '。')
                    self.assertEqual(outcome['grade'], stage)
                    self.assertEqual(outcome['evidence_state'], 'supported')
                    self.assertEqual(original['quote'], quote)

    def test_changed_actor_object_conditions_or_location_do_not_transfer_a_predicate(self):
        for quote in ('湖州某厂的碳化硅衬底，成都工厂已正式量产。',
                      '湖州某厂的碳化硅衬底，已由其他企业正式量产。',
                      '湖州某厂的碳化硅衬底，已正式量产另一种产品。',
                      '湖州某厂的碳化硅衬底，已具备量产条件。',
                      '湖州某厂的碳化硅衬底，尚未量产。',
                      '湖州某厂的碳化硅衬底。已正式量产。',
                      '湖州某厂采购的碳化硅衬底，已正式量产。',
                      '湖州某厂考察的碳化硅衬底，已正式量产。',
                      '湖州企业参观成都项目。当地工厂的碳化硅衬底已正式量产。',
                      '湖州甲公司在成都工厂的碳化硅衬底，已正式量产。'):
            with self.subTest(quote=quote):
                result = evaluate([source(quote)])
                self.assertEqual(result['grade'], 'P')
                self.assertEqual(result['evidence_state'], 'review_failed')

    def test_new_activity_and_earlier_risk_reach_review_together(self):
        rows = [dict(source('湖州的对接会名录中出现碳化硅衬底。'), id=str(i)) for i in range(6)]
        rows.extend([dict(source('湖州企业的碳化硅衬底订单有延期交付记录。'), id='risk'),
                     dict(source('湖州某厂的碳化硅衬底，已正式量产。'), id='actual')])
        response = Mock(return_value={'nodes': [dict(id='node', grade='A', reason='仍需核实履约风险。',
                                                     action='核查供货日期。', evidence_ids=['risk', 'actual'])]})
        result = evaluate(rows, complete=response)
        offered = json.loads(response.call_args.args[1])['nodes'][0]['sources']
        self.assertEqual(len(offered), 4)
        self.assertEqual([s['id'] for s in offered[:2]], ['risk', 'actual'])
        self.assertEqual(result['grade'], 'A')
        self.assertTrue(result['delivery_risk'])

    def test_distinguish_missing_original_from_incomplete_run_and_rejected_claim(self):
        failure = Mock(side_effect=TimeoutError())
        self.assertEqual(evaluate([], complete=failure)['evidence_state'], 'missing')
        failure.assert_not_called()
        self.assertEqual(evaluate([source(LOCAL)], complete=failure)['evidence_state'], 'incomplete')
        failure.assert_called_once()
        invalid = evaluate([source(LOCAL)], 'A', '该企业已提交采购需求信息表。')
        self.assertEqual((invalid['grade'], invalid['evidence_state']), ('P', 'review_failed'))
        self.assertNotIn('已提交', invalid['reason'])
        lead = evaluate([source('湖州企业在对接会上提到碳化硅衬底。')], 'P')
        self.assertEqual(lead['evidence_state'], 'local_lead')

    def test_local_delivery_caution_survives_timeout_without_turning_other_risks_local(self):
        risk = source('湖州甲厂签署碳化硅衬底供货合同。仅完成交付进度6.74%。')
        for response in (None, Mock(side_effect=TimeoutError())):
            result = evaluate([risk], complete=response)
            self.assertTrue(result['delivery_risk'])
            self.assertEqual(result['grade'], 'P')
        for quoted in (LOCAL + '成都另一家企业存在履约风险。', '湖州工厂的碳化硅衬底不存在履约风险。',
                       '外地企业的碳化硅衬底有延期交付记录。'):
            self.assertFalse(evaluate([source(quoted)], 'P')['delivery_risk'])
