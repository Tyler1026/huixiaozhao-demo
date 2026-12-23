"""Evidence-gathering language must never turn into a factual premise."""
import unittest

from backend.claim_support import premise_error, priority_error


class ClaimPolarityTests(unittest.TestCase):
    def test_reviewed_draft_and_complete_card_fragments(self):
        # Offline fragments from the two rejected cards, with policy evidence only.
        catalog = {'P': {'quote': '加速智能座舱系统及关键核心零部件的产业化。'}}
        for comparison, action in (
            ('现有材料未给出本地具体产品、产能、客户或采购需求同口径数据。',
             '取得样件、认证、定点或试点测试材料后，再进入招引或联合验证。'),
            ('本轮证据未提供湖州已有智能座舱系统供应商、产品送样、定点、量产或采购需求，'
             '不能把政策方向等同于现实短板或已发生订单。',
             '取得企业产品、测试认证、车企定点或试点场景材料后，再组织应用适配或联合验证对接。'),
        ):
            with self.subTest(action=action):
                row = {'evidence_ids': ['P'], 'comparison': comparison, 'action': action}
                self.assertEqual(priority_error(row, catalog, city='湖州市'), '')
                for field in ('focus', 'comparison', 'reason', 'action'):
                    unsafe = dict(row)
                    unsafe[field] = row.get(field, '') + '本地企业已量产。'
                    self.assertTrue(priority_error(unsafe, catalog, city='湖州市').startswith(field + '_'))
                self.assertTrue(priority_error(row, {}, city='湖州市'))

    def test_missing_record_and_future_collection_do_not_claim_the_event(self):
        for sentence in (
            '未提供已有量产证据。',
            '本次材料尚未披露该企业已批量生产的记录。',
            '现有资料未给出南通已有光学器件供应商、送样或量产数据。',
            '待取得认证材料后再行动。',
            '取得客户认证、样品或交付记录之后，再访谈项目方。',
            '若取得认证报告后，方可组织下一步核实。',
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(premise_error(sentence, [], city='南通市'), '')

    def test_embedded_statements_amounts_and_presuppositions_still_need_support(self):
        for sentence in (
            '本轮证据未提供本地已有量产证据，但企业已量产。',
            '未提供量产记录但企业已量产。',
            '不能证明已量产但另一企业已量产。',
            '本轮证据未提供甲项目已投产的供应商、送样或量产数据。',
            '本轮证据未提供本地已有订单，但甲方已签约。',
            '已有3家企业量产，待取得认证材料后再行动。',
            '未提供本市已有15家量产企业的证据。',
            '取得认证材料后，已完成客户验证。',
            '已取得客户认证材料后再行动。',
            '待取得已量产企业的认证材料后再行动。',
            '取得认证材料后再联系已签约企业。',
            '待取得认证材料后再对接量产企业。',
            '取得认证材料后，再向甲方核查已提交的采购需求。',
        ):
            with self.subTest(sentence=sentence):
                self.assertTrue(premise_error(sentence, [{'quote': '当地鼓励企业开展新产品试验。'}]))

    def test_absence_of_evidence_cannot_prove_or_disprove_the_event(self):
        for claim, source in (
            ('本地已量产。', '本轮证据未提供本地已有量产证据。'),
            ('本地尚未量产。', '本轮证据未提供本地已有量产证据。'),
            ('本地尚未量产。', '本地已量产。'),
            ('本地已量产。', '本地尚未量产。'),
            ('企业已取得认证。', '待取得认证材料后再行动。'),
            ('企业已取得认证。', '企业已取得认证材料。'),
            ('企业未取得认证。', '企业已取得认证。'),
            ('企业已取得认证。', '企业未取得认证。'),
            ('企业已有订单。', '未提供已有订单证据。'),
            ('本地已量产。', '本地量产企业筛选规则。'),
            ('甲方已量产。', '甲方量产记录及乙方已量产情况对照表。'),
        ):
            with self.subTest(claim=claim, source=source):
                self.assertTrue(premise_error(claim, [{'quote': source}]))

    def test_later_supported_assertion_is_checked_on_its_own(self):
        action = '待取得认证材料后再对接甲方已量产的产品。'
        self.assertEqual(premise_error(action, [{'quote': '甲方已量产。'}]), '')
        self.assertTrue(premise_error(action, [{'quote': '乙方已量产。'}]))
