"""Size ranges belong to the literal product name, including their units."""
import unittest

from backend.topic_chain import chain_source_catalog, normalize_chain_plan
from test_topic_chain import nodes, plan, research


CONTEXT = {'city': '湖州市', 'topic': '半导体电子材料补链'}
PRODUCTS = ('8 英寸及以上硅单晶', '8 英寸及以上硅片')
QUOTE = '（' + '、'.join(PRODUCTS) + '） 生产企业享受税收优惠政策条件如下。'


def select(quotes, names):
    data = research(quotes, topic=CONTEXT['topic'])
    data.update(CONTEXT)
    assert len(chain_source_catalog(data, CONTEXT)) == len(quotes)
    return {n['name']: n for n in nodes(normalize_chain_plan(plan(data, names), data, CONTEXT))}


class SizeNameTests(unittest.TestCase):
    def test_policy_list_preserves_literal_size_product_and_spacing(self):
        for names in (PRODUCTS, ['、'.join(PRODUCTS)]):
            with self.subTest(names=names):
                selected = select([QUOTE], names)
                self.assertEqual(set(selected), set(PRODUCTS))
                for node in selected.values():
                    self.assertEqual(node['sources'][0]['quote'], QUOTE)
                    self.assertEqual(node['level'], 'unknown')

    def test_orphaned_bound_unit_count_or_quantity_never_becomes_a_node(self):
        quotes = [QUOTE, '集成电路包括28纳米及以下芯片、300mm以内晶圆，列有100套设备。']
        names = ['以上硅片', '及以上硅片', '英寸及以上硅片', '以上硅单晶', '8 英寸及以上',
                 '8 英寸', '以下芯片', '纳米及以下芯片', '以内晶圆', 'mm以内晶圆', '100套设备']
        self.assertEqual(select(quotes, names), {})

    def test_decimal_units_and_real_list_separator(self):
        names = ['28纳米及以下芯片', '300 mm晶圆', '6.5英寸硅片', '光刻胶']
        listing = '、'.join(names[:3]) + '及' + names[-1]
        self.assertEqual(set(select(['半导体材料包括' + listing + '。'], [listing])), set(names))

    def test_size_cannot_be_shortened_or_pulled_from_a_different_industry(self):
        name = '8英寸硅片'
        valid = '企业在本年度产品清单中披露半导体用8英寸硅片。'
        unrelated = [valid.replace('8英寸', '18英寸'), valid.replace('8英寸', '2.8英寸'),
                     valid.replace('半导体', '光伏')]
        selected = select([valid] + unrelated, [name])
        self.assertEqual([s['quote'] for s in selected[name]['sources']], [valid])
        self.assertEqual(select(unrelated, [name]), {})
