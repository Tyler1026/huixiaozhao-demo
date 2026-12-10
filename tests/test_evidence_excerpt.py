import unittest
from report_service.evidence_excerpt import evidence_excerpt


class EvidenceExcerptTests(unittest.TestCase):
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

    def test_short_missing_unmatched_and_unicode_offsets_do_not_invent_or_change_text(self):
        for raw in ('政策必须满足三个条件。', '无关原文。' * 2000, 'ß' + '原文。' * 2000):
            result = evidence_excerpt(raw, '湖州市 GDP', '浙江省湖州市', 3000)
            self.assertIn(result, raw)
            self.assertLessEqual(len(result), 3000)
        self.assertEqual(evidence_excerpt(None, '湖州市 GDP', '浙江省湖州市', 3000), '')
