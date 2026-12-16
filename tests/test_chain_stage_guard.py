"""Offline acceptance and rejection controls for provisional development stages."""
import unittest

from backend.chain_node_analysis import analyze_nodes
from backend.chain_stage_guard import invalid_operation


CITY = '嘉兴市'
PRODUCT = '电子级清洗剂'


def analyze(text, grade='A', reason='原文有进展记录。'):
    source = dict(id='s', quote=text, source_scope='city_related')
    node = dict(id='n', name=PRODUCT, sources=[source])
    row = dict(id='n', grade=grade, evidence_ids=['s'], reason=reason, action='核实原始记录。')
    analyze_nodes({'city': CITY, 'topic': '电子材料'}, {'chain': [{'nodes': [node]}]},
                  lambda *_: {'nodes': [row]})
    assert source['quote'] == text
    return node['development_analysis']


class StageGuardTests(unittest.TestCase):
    def test_named_local_plant_and_bare_predicate_keep_original_quote(self):
        for grade, predicate in [('A', '已正式量产'), ('B', '已开工'), ('C', '正在中试')]:
            for comma in ('', '，', ', '):
                text = '嘉兴晨光材料工厂的电子级清洗剂' + comma + predicate + '。'
                with self.subTest(text=text):
                    self.assertEqual(analyze(text, grade, text.replace(comma, ''))['grade'], grade)

    def test_plans_denials_and_changed_subjects_cannot_ground_an_operation(self):
        for text in (
            '嘉兴公司杭州分公司已批量生产电子级清洗剂。',
            '嘉兴甲厂的电子级清洗剂由外地工厂批量生产。',
            '嘉兴甲公司披露杭州乙厂已正式量产电子级清洗剂。',
            '嘉兴甲公司披露，杭州乙厂已正式量产电子级清洗剂。',
            '杭州乙厂为嘉兴甲公司批量生产电子级清洗剂。',
            '嘉兴甲公司考察的杭州工厂的电子级清洗剂，已正式量产。',
            '嘉兴甲公司的电子级清洗剂目前预计下月量产。',
            '嘉兴甲公司的电子级清洗剂已具备量产条件。',
            '嘉兴甲公司的电子级清洗剂已进入量产前的准备阶段。',
            '嘉兴甲公司的电子级清洗剂目前未实现量产。',
            '嘉兴甲公司的电子级清洗剂目前未进入量产阶段。',
            '嘉兴甲公司的电子级清洗剂已停止量产。',
            '嘉兴甲公司的电子级清洗剂已正式量产。上述表述有误，现更正为尚未投产。',
            '嘉兴甲公司的电子级清洗剂检测设备已正式量产。',
            '嘉兴甲公司面向电子级清洗剂的过滤材料已正式量产。',
            '嘉兴甲公司已批量生产使用电子级清洗剂的器件。',
            '嘉兴甲公司仅采购电子级清洗剂，已正式量产其他材料。',
        ):
            with self.subTest(text=text):
                self.assertTrue(invalid_operation(text.split('。')[0], PRODUCT, CITY, text))
                for reason in ('原文有进展记录。', '嘉兴甲公司的电子级清洗剂已正式量产。'):
                    result = analyze(text, reason=reason)
                    self.assertEqual(result['grade'], 'P')
                    self.assertNotEqual(result['reason'], reason)

    def test_pending_label_cannot_publish_a_retracted_claim_in_prose(self):
        text = '嘉兴甲公司的电子级清洗剂已正式量产。上述表述有误，现更正为尚未投产。'
        claim = '嘉兴甲公司的电子级清洗剂已正式量产。'
        self.assertNotEqual(analyze(text, 'P', claim)['reason'], claim)

    def test_negative_construction_and_pilot_stages(self):
        for grade, predicate in [('B', '已取消建设'), ('B', '建设已暂停'), ('C', '目前未进入中试阶段'),
                                 ('C', '预计下季度开始中试')]:
            with self.subTest(predicate=predicate):
                self.assertEqual(analyze('嘉兴电子级清洗剂项目' + predicate + '。', grade)['grade'], 'P')

    def test_unrelated_denial_and_customer_destination_do_not_suppress_operation(self):
        for text in ('嘉兴甲厂已批量生产电子级清洗剂。其他项目尚未投产。',
                     '嘉兴甲厂生产的电子级清洗剂已交付外地客户。',
                     '嘉兴甲公司的嘉兴工厂已批量生产电子级清洗剂。'):
            with self.subTest(text=text):
                self.assertFalse(invalid_operation(text.split('。')[0], PRODUCT, CITY, text))
                self.assertEqual(analyze(text)['grade'], 'A')

    def test_adjacent_progress_requires_same_agreement(self):
        agreement = '嘉兴企业与客户签订合同，约定交付电子级清洗剂。'
        when = '截至2024年10月30日公司披露2024年三季报时，'
        for update in ('该合同仅完成交付进度15%。', when + '上述合同仅完成交付进度15%。',
                       '截至2024年底，交付进度仅为15%。'):
            with self.subTest(update=update):
                result = analyze(agreement + update)
                self.assertTrue(result['delivery_risk'])
                self.assertIn('交付', result['action'])
        for text in (agreement + when + '另一家公司履约风险较高。',
                     agreement + '另一份合同仅完成交付进度15%。',
                     '嘉兴甲厂已批量生产电子级清洗剂，上海另一公司存在履约风险。',
                     '嘉兴甲厂签订电子级清洗剂合同，另签一笔服务合同。该合同仅完成交付进度15%。',
                     agreement + '该合同不存在履约风险。',
                     agreement + '客户另签一笔订单。上述合同仅完成交付进度15%。',
                     '嘉兴甲厂已批量生产电子级清洗剂。该合同仅完成交付进度15%。'):
            with self.subTest(text=text):
                self.assertFalse(analyze(text)['delivery_risk'])
