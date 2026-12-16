"""Whole, independently locatable disclosure excerpts from line-wrapped PDFs."""
import unittest

from backend.topic_research import page_for_quote, research_topic, select_source_paragraphs
from test_topic_research import FakeSearch


HEADER = '某电子股份有限公司2026年半年度报告'
TITLE = '公开 PDF 原文（最多前20页）'
TOPIC = '半导体电子材料补链'
PRODUCT = '导电型碳化硅衬底'
ROW = '甲半导体 指 湖州某半导体科技有限公司，为公司控股子公司'
PRODUCT_SENTENCE = ('公司半导体材料行业产品以导电型碳化硅衬底为主，应用于新能源汽车、\n'
                    '光伏储能等领域的功率器件，同时公司正在布局用于射频器件的半\n'
                    '绝缘型碳化硅衬底，仍需进行验证。')
DELIVERY = '甲半导体已向客户小批量交付8英寸导电型衬底。'
OTHER = '乙公司在外省开展光伏硅片的量产和交付，已向第三方交付首批光伏产品。'


def disclosure():
    pages = ['其他章节' * 230 for _ in range(9)]
    pages[3] = '第一节 释义\n' + ROW + '\n乙公司 指 某地其他业务有限公司'
    pages[7] = '（二）主要业务\n' + PRODUCT_SENTENCE + '行业市场仍有进一步发展空间。\n' + OTHER
    pages[8] = '2、半导体材料：营业收入增加\n' + DELIVERY + '乙公司未披露任何生产订单。'
    return '\n'.join(f'{HEADER}\n{body}\n{index} / 168' for index, body in enumerate(pages, 1))


class PdfPassageTests(unittest.TestCase):
    def test_paginated_report_preserves_original_newlines_and_sentences(self):
        for text in (disclosure(), disclosure().replace('\n', '\r\n')):
            expected = PRODUCT_SENTENCE.replace('\n', '\r\n') if '\r\n' in text else PRODUCT_SENTENCE
            rows = select_source_paragraphs(text, TOPIC, mode='chain', node_targets=[PRODUCT])
            self.assertEqual([(r['quote'], r['pdf_page']) for r in rows], [(expected, 8)])
            self.assertIn(expected, text)
            self.assertNotIn(OTHER, expected)
            self.assertEqual(page_for_quote(text, ROW), 4)
            self.assertEqual(page_for_quote(text, DELIVERY), 9)
            self.assertIsNone(page_for_quote(text, expected.replace('\n', '')))

    def test_does_not_guess_from_missing_or_conflicting_page_boundaries(self):
        text = disclosure()
        for invalid in [PRODUCT_SENTENCE, text.replace('8 / 168', '8 / 999'),
                        text.replace('7 / 168', '6 / 168'), text.replace(DELIVERY, PRODUCT_SENTENCE)]:
            self.assertIsNone(page_for_quote(invalid, PRODUCT_SENTENCE))
        self.assertIsNone(page_for_quote(text, '8 / 168\n' + HEADER))
        self.assertIsNone(page_for_quote(text, ''))
        self.assertIsNone(page_for_quote(text, '不存在的原文'))

    def test_pdf_without_verified_pages_does_not_guess_or_join_a_new_subject(self):
        text = PRODUCT_SENTENCE + '\n' + OTHER
        rows = select_source_paragraphs(text, TOPIC, source_title=TITLE, mode='chain', node_targets=[PRODUCT])
        self.assertEqual([r['quote'] for r in rows], [PRODUCT_SENTENCE])
        self.assertNotIn('pdf_page', rows[0])
        for boundary in ('\n第二节 主要业务\n', '\n5/168\n', '\n\n', '\n'):
            fragment = '本公司正在布局导电型碳化硅衬底，预计将应用于新能源汽车、'
            rows = select_source_paragraphs(fragment + boundary + OTHER, TOPIC, mode='chain',
                                            source_title=TITLE, node_targets=[PRODUCT])
            self.assertEqual(rows, [])

    def test_ordinary_web_blocks_keep_their_existing_boundaries(self):
        text = PRODUCT_SENTENCE + '\n' + OTHER
        rows = select_source_paragraphs(text, TOPIC, source_title='企业新闻', mode='chain', node_targets=[PRODUCT])
        self.assertEqual([r['quote'] for r in rows], [text])
        self.assertNotIn('pdf_page', rows[0])

    def test_new_company_line_never_drops_a_negation_or_borrows_another_issuer(self):
        ending = '甲公司已经投产导电型碳化硅衬底并向客户交付首批产品。'
        for prefix in ('尚无证据证明', '乙公司产品业务仅处于规划阶段，'):
            self.assertEqual(select_source_paragraphs(prefix + '\n' + ending, TOPIC, mode='chain',
                                                      source_title=TITLE, node_targets=[PRODUCT]), [])

    def test_pdf_excerpt_keeps_page_on_the_row_and_hashable_fulltext_in_archive(self):
        text = disclosure()
        provider = FakeSearch([{'url': 'https://www.huzhou.gov.cn/offline.pdf', 'title': TITLE, 'text': text}])
        result = research_topic('湖州市', TOPIC, mode='chain', provider=provider, node_targets=[PRODUCT])
        self.assertEqual(len(result['evidence']), 1)
        row = result['evidence'][0]
        original = result['sources'][row['source_id']]
        self.assertEqual(original['fulltext'], text)
        self.assertEqual((row['quote'], row['pdf_page']), (PRODUCT_SENTENCE, 8))
        self.assertNotIn('pdf_page', original)
