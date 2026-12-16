"""Offline extraction controls: same original, company, variant and event."""
import unittest

from backend.chain_document_links import document_links


NAME = '导电型碳化硅衬底'
IDENTITY = '正源光电 指 湖州正源光电科技有限公司，为公司控股子公司'
PRODUCT = ('公司半导体材料行业产品以导电型碳化硅衬底为主，用于工业\n'
           '电子领域，同时正源光电正在布局半绝缘型碳化硅衬底。')
DELIVERY = '正源光电已向客户小批量交付8英寸导电型衬底。'


def report(event=DELIVERY, product=PRODUCT, identity=IDENTITY):
    return '\n'.join(['第一节 释义', identity, '4/20', '半年度报告', '主要业务如下。', product,
                      '8/20', '半年度报告', '碳化硅业务进展如下。', event, '9/20'])


def links(text, name=NAME, city='湖州市'):
    return document_links(text, name, city)


class DocumentLinkTests(unittest.TestCase):
    def test_short_name_records_keep_all_three_verbatim_spans(self):
        text = report() + '\n公司正在布局12英寸导电型和半绝缘型衬底，已部分送样。'
        for newline in ('\n', '\r\n'):
            source = text.replace('\n', newline)
            result, = links(source)
            self.assertEqual(result, dict(alias='正源光电', company='湖州正源光电科技有限公司',
                                          relation='short', product_span='导电型衬底', batch='small',
                                          identity_quote=IDENTITY, product_quote=PRODUCT.replace('\n', newline),
                                          delivery_quote=DELIVERY))
            for key in ('identity_quote', 'product_quote', 'delivery_quote'):
                self.assertIn(result[key], source)
                self.assertLessEqual(len(result[key]), 400)

    def test_explicit_legal_name_and_non_chip_product(self):
        name = '高精度工业传感器'
        identity = '嘉兴青松仪表股份有限公司（以下简称“青松仪表”）'
        for actor in ('青松仪表', '嘉兴青松仪表股份有限公司'):
            for predicate in ('已交付高精度工业传感器。', '已完成高精度工业传感器的交付。'):
                with self.subTest(actor=actor, predicate=predicate):
                    event = actor + predicate
                    text = identity + '。青松仪表主营产品为高精度工业传感器。' + event
                    row, = links(text, name, '嘉兴市')
                    self.assertEqual(row['relation'], 'exact')
                    self.assertEqual(row['batch'], 'unspecified')
                    self.assertEqual(row['delivery_quote'], event)
                    self.assertEqual(row['product_span'], name)

    def test_inline_glossary_and_product_after_header(self):
        definition = '嘉兴青松仪表有限公司（以下简称“青松仪表”）'
        for text in (definition + '已完成工业传感器的小批量交付。',
                     definition + '\n（二）主营业务\n青松仪表已交付小批量工业传感器。'):
            with self.subTest(text=text):
                row, = links(text, '工业传感器', '嘉兴市')
                self.assertEqual(row['batch'], 'small')
                self.assertEqual(row['relation'], 'exact')
                self.assertIn(row['delivery_quote'], text)

    def test_specification_preserves_number_and_raw_line_break(self):
        event = DELIVERY.replace('8英寸导电型衬底', '8 英寸导电型\n衬底')
        row, = links(report(event), '8英寸' + NAME)
        self.assertEqual(row['product_span'], '8 英寸导电型\n衬底')
        self.assertEqual(row['delivery_quote'], event)
        self.assertFalse(links(report(event), '6英寸' + NAME))
        self.assertFalse(links(report(event, PRODUCT.replace(NAME, '6英寸' + NAME))))

    def test_identity_ambiguity_or_mismatched_actors(self):
        for identity in ('', '正源光电 指 成都正源光电有限公司', IDENTITY + '\n正源光电 指 成都正源光电有限公司',
                         '正源光电 指 湖州正源光电科技有限公司，为公司下游客户'):
            with self.subTest(identity=identity):
                self.assertFalse(links(report(identity=identity)))
        self.assertFalse(links(report(), city='苏州市'))
        for actor in ('华源光电', '正源光电的客户', '客户正源光电', '正源光电委托外地工厂',
                      '正源光电的子公司', '正源光电公告称供应商', '受正源光电委托的企业'):
            with self.subTest(actor=actor):
                self.assertFalse(links(report(DELIVERY.replace('正源光电', actor))))
        self.assertFalse(links(report(product='其他公司的主要产品为导电型碳化硅衬底。')))
        self.assertFalse(links(report(product=PRODUCT.replace('正源光电', '外地公司'))))
        self.assertFalse(links(report(product=PRODUCT.replace('正源光电', '正源光电的客户'))))

    def test_no_delivery_from_plans_retractions_or_samples(self):
        for event in ('正源光电预计向客户小批量交付8英寸导电型衬底。',
                      '正源光电尚未向客户小批量交付8英寸导电型衬底。',
                      '正源光电已将8英寸导电型衬底送样。',
                      '正源光电已委托合作企业交付8英寸导电型衬底。',
                      '正源光电已停止交付8英寸导电型衬底。',
                      '正源光电已签署交付8英寸导电型衬底的合同。',
                      DELIVERY + '上述表述有误，实际尚未交付。',
                      DELIVERY + '更正：实际交付的是其他产品。'):
            with self.subTest(event=event):
                self.assertFalse(links(report(event)))

    def test_no_direction_or_product_transfer(self):
        self.assertFalse(links(report(), '半绝缘型碳化硅衬底'))
        self.assertFalse(links(report(), '碳化硅衬底'))
        self.assertFalse(links(report(product='导电型衬底用于功率器件。')))
        for item in ('半绝缘型衬底', '衬底', '导电型硅衬底', '导电型非碳化硅衬底',
                     '导电型氮化镓衬底', '导电型衬底检测设备', '导电型和半绝缘型衬底'):
            with self.subTest(item=item):
                self.assertFalse(links(report(DELIVERY.replace('导电型衬底', item))))
        self.assertFalse(links(report() + '\n公司还销售导电型氮化镓衬底。'))

    def test_no_cross_document_join_or_guess_on_empty_input(self):
        for source in ('', None, report(event=''), report(product=''), report(identity='')):
            with self.subTest(source=source):
                self.assertFalse(links(source))
