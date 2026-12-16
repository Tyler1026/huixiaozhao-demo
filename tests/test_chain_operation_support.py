"""Wrong stage or a permissive reviewer cannot certify local operating support."""
import json
import unittest

from backend.chain_weakness import build_weakness, _candidate
from backend.topic_chain import chain_source_catalog
from tests.test_chain_city_targeted import CTX, PRODUCT, bundle
from tests.test_chain_weakness import candidate
from tests.test_chain_reasoning import premise


def evaluate(sentence, approve=True):
    data = bundle(['本月项目进展汇总。' + sentence])
    chain = {'chain': [{'nodes': [{'name': PRODUCT, 'id': 'control'}]}]}
    reviewed = []

    def model(system, payload, tokens):
        inputs = json.loads(payload)
        if 'proposals' in inputs:
            reviewed.extend(inputs['proposals'])
            return {'verdicts': [{'node_id': 'control', 'valid': approve, 'reason': '固定复核结果。'}]}
        return {'nodes': [{'node_id': 'control', 'level': 'unknown', 'missing': ['客户签收单']}]}

    explicit = candidate(data, roles=[premise(data, 'operation', sentence=1, subject=PRODUCT)])
    bound = _candidate(explicit, {'control': PRODUCT}, chain_source_catalog(data, CTX), CTX)
    out = build_weakness(CTX, data, chain, {}, model)
    return bound, reviewed, out['node_judgments']['control']['level']


class OperationSupportTests(unittest.TestCase):
    def test_unknown_missing_requests_cannot_publish_unreviewed_claims(self):
        def model(*args):
            return {'nodes': [dict(node_id='control', level='unknown',
                                   missing=['虚构公司已投产，年产能达到500万吨。', '客户签收单', '重复签收单', '当地龙头'])]}
        chain = {'chain': [{'nodes': [{'name': PRODUCT, 'id': 'control'}]}]}
        out = build_weakness(CTX, bundle(['本月项目进展汇总。湖州甲厂的碳化硅衬底预计明年量产。']), chain, {}, model)
        self.assertEqual(out['node_judgments']['control']['missing'],
                         ['投产时间、实际产量和良率记录', '供货、交付和签收记录', '采购方、订单和实际用量'])
        self.assertNotIn('虚构公司', str(out))

    def assert_unrated(self, *sentences):
        for text in sentences:
            with self.subTest(text=text):
                bound, reviewed, level = evaluate(text)
                self.assertIsNone(bound, text)
                self.assertEqual(reviewed, [], text)
                self.assertEqual(level, 'unknown', text)

    def test_denials_and_corrections_are_not_operations(self):
        self.assert_unrated('湖州甲厂的碳化硅衬底目前未实现量产。',
                            '湖州甲厂的碳化硅衬底目前未进入量产阶段。',
                            '湖州甲厂的碳化硅衬底已停止量产。',
                            '湖州甲厂的碳化硅衬底已正式量产。上述表述有误，现更正为湖州甲厂的碳化硅衬底尚未投产。')

    def test_future_or_prerequisite_is_not_completed(self):
        self.assert_unrated('湖州甲厂的碳化硅衬底目前预计明年量产。',
                            '湖州甲厂的碳化硅衬底已进入量产前的准备阶段。',
                            '湖州甲厂的碳化硅衬底已具备量产条件。',
                            '湖州甲厂的碳化硅衬底预计于明年正式投产。')

    def test_qualify_the_product_and_its_own_activity(self):
        self.assert_unrated('湖州甲厂的碳化硅衬底检测设备已正式量产。',
                            '湖州甲厂面向碳化硅衬底的抛光液已正式量产。',
                            '湖州甲厂已批量生产使用碳化硅衬底的功率器件。',
                            '湖州甲厂仅采购碳化硅衬底，已正式量产氮化镓晶片。')

    def test_plant_location_and_buyer_are_independent(self):
        self.assert_unrated('湖州甲公司的成都分公司已经正式量产碳化硅衬底。',
                            '成都乙厂为湖州甲公司批量生产碳化硅衬底。')

    def test_real_local_operation_requires_independent_review(self):
        for text in ('湖州甲厂的碳化硅衬底已正式量产。', '湖州甲厂的碳化硅衬底，已正式量产。'):
            with self.subTest(text=text):
                bound, reviewed, level = evaluate(text)
                self.assertIsNotNone(bound)
                self.assertEqual(len(reviewed), 1)
                self.assertEqual(level, 'strong')
                self.assertEqual(evaluate(text, False)[2], 'unknown')
