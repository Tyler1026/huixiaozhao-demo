"""A full city archive must still permit source-bound discoveries online."""
import json
import unittest

from backend.chain_node_research import city_targets
from backend.city_chain_supplement import supplement_city_chain
from backend.topic_chain import (MAX_SELECTION_PROMPT_CHARS, chain_prompt, chain_source_catalog)
from test_chain_city_targeted import CTX, OPERATION, PRODUCT, bundle, graph


class SupplementBudgetTests(unittest.TestCase):
    def test_full_package_keeps_online_original_in_prompt_and_normalization(self):
        base = bundle([f'湖州半导体电子材料补链原始资料第{i}条。' + '半导体材料应用情况。' * 50
                       for i in range(96)])
        extra = bundle(['其他城市的半导体电子材料应用情况，仅涉及行业用途。'] + [OPERATION])
        merged = supplement_city_chain(base, extra, CTX)
        self.assertEqual(merged['evidence'][:96], base['evidence'])
        self.assertEqual(len(chain_source_catalog(merged, CTX, limit=192)), 98)
        catalog = chain_source_catalog(merged, CTX)
        self.assertEqual(len(catalog), 96)
        prompt = json.loads(chain_prompt(CTX, merged)[1])['evidence']
        self.assertLessEqual(len(json.dumps(prompt, ensure_ascii=False)), MAX_SELECTION_PROMPT_CHARS)
        self.assertIn(OPERATION, [row['quote'] for row in prompt])
        self.assertTrue(set(r['id'] for r in prompt) <= set(catalog))
        self.assertEqual(graph(merged, [PRODUCT])['chain'][1]['nodes'][0]['name'], PRODUCT)
        # A priority slot never exempts an original from revalidation.
        merged['sources'][next(iter(extra['sources']))]['fulltext'] = '损坏的存档。'
        self.assertEqual(len(chain_source_catalog(merged, CTX)), 96)
        self.assertNotIn(OPERATION, chain_prompt(CTX, merged)[1])

    def test_contract_warning_keeps_a_supported_node_in_research(self):
        base = bundle([OPERATION, '湖州甲厂的碳化硅衬底截至本月仅完成交付进度的三成，合同仍在履行中。'])
        result = graph(base, [PRODUCT])
        key = result['chain'][1]['nodes'][0]['id']
        ratings = {'node_assessments': {key: {'judgment': {'level': 'strong'}}}}
        self.assertEqual([t['name'] for t in city_targets(result, ratings, base, CTX)], [PRODUCT])
