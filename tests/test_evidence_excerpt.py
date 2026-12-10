import unittest
from report_service.evidence_excerpt import evidence_excerpt, place_terms


class EvidenceExcerptTests(unittest.TestCase):
    def test_explicit_geography_does_not_guess_from_an_unspecified_place(self):
        self.assertEqual(place_terms('浙江省湖州市',explicit_only=True),('湖州市','湖州'))
        self.assertEqual(place_terms('上海市闵行区',explicit_only=True),('闵行区','闵行'))
        self.assertEqual(place_terms('离线城',explicit_only=True),())
    def test_late_city_release_is_preserved_instead_of_only_the_document_contents(self):
        fact = '湖州市2025年地区生产总值4452.8亿元，同比增长5.9%。'
        raw = '省政府公报目录\n' + '目录及其他城市资料。' * 1200 + '\n' + fact + '\n产业结构和财政统计原文。' * 100
        result = evidence_excerpt(raw, '浙江省湖州市 地区生产总值 GDP 总量', '浙江省湖州市', 3000)
        self.assertIn(fact, result)
        self.assertEqual(len(result), 3000)
        self.assertIn(result, raw)

    def test_other_city_numeric_density_cannot_displace_the_requested_region(self):
        other = '杭州市地区生产总值 GDP 总量 增速 财政 投资。' * 250
        fact = '湖州市地区生产总值的原文指标与年份。'
        raw = other + '\n' + fact + '\n' + '本地原文。' * 1000
        result = evidence_excerpt(raw, '浙江省湖州市 地区生产总值 GDP 总量', '浙江省湖州市', 3000)
        self.assertIn(fact, result)
        self.assertIn(result, raw)

    def test_issuer_boilerplate_does_not_cut_off_the_later_city_table(self):
        preamble='湖州市产业投资公司2025年营业收入100亿元。'*400+'全国GDP统计背景。'*50
        table='湖州市经济财政情况，2025年，单位亿元。\n地区生产总值（GDP）4452.8，增长5.9%。\n固定资产投资增长-4.3%。\n资料来源：2025年湖州市统计公报。'
        raw=preamble+table+'\n其他章节。'*900
        result=evidence_excerpt(raw,'浙江省湖州市 2025年 地区生产总值 GDP 亿元','浙江省湖州市',3000)
        self.assertIn(table,result)
        self.assertIn(result,raw)

    def test_short_missing_unmatched_and_unicode_offsets_do_not_invent_or_change_text(self):
        for raw in ('政策必须满足三个条件。', '无关原文。' * 2000, 'ß' + '原文。' * 2000):
            result = evidence_excerpt(raw, '湖州市 GDP', '浙江省湖州市', 3000)
            self.assertIn(result, raw)
            self.assertLessEqual(len(result), 3000)
        self.assertEqual(evidence_excerpt(None, '湖州市 GDP', '浙江省湖州市', 3000), '')
