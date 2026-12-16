"""Offline checks for public node research and exact excerpt retention."""
import hashlib
import json
import unittest

from backend.topic_chain import chain_source_catalog
from backend.topic_research import node_search_plan, research_topic, search_plan, select_source_paragraphs
from test_topic_research import FakeSearch


CITY = '湖州市'
TOPIC = '半导体电子材料补链'
URL = 'https://www.huzhou.gov.cn/fixture.html'
SUBSTRATE = '碳化硅衬底'
SUPPLY = '湖州市某厂的碳化硅衬底已正式量产，本月已向合作方提供首批样品，并取得对方的签收凭证。'
RISK = '湖州甲厂的碳化硅衬底交付进度仅为原合同约定的一部分，存在履约风险。'
TARGET = '超高纯金属溅射靶材'
TRIAL = '湖州乙厂的超高纯金属溅射靶材目前处于中试阶段，尚未确认下一轮送样安排。'


class TargetedSearchTests(unittest.TestCase):
    def test_semiconductor_search_vocabulary_and_saved_excerpt(self):
        queries = search_plan(CITY, TOPIC, 'chain')
        self.assertEqual(len(queries), 9)
        self.assertIn('电子特气', queries[0])
        self.assertIn(SUBSTRATE, queries[1])
        self.assertIn('晶圆制造', queries[2])
        self.assertNotRegex(' '.join(queries), '救援|控制器|总装')
        for sentence in (SUPPLY, SUPPLY.replace(SUBSTRATE, '半导体用' + SUBSTRATE)):
            rows = select_source_paragraphs(sentence, TOPIC, mode='chain', source_title='月度记录')
            self.assertEqual([r['quote'] for r in rows], [sentence])
        other = '湖州市某地的交通救援服务已经开展数月，全市安排专人跟踪各项业务并定期检查应急能力。'
        self.assertEqual(select_source_paragraphs(other, TOPIC, mode='chain'), [])

    def test_six_products_two_queries_each_and_public_names_only(self):
        company = '湖州甲材料有限公司'
        targets = [{'name': SUBSTRATE, 'public_company': company, 'action': 'PRIVATE'},
                   SUBSTRATE, '解决方案', '产品供应信息表',
                   {'name': TARGET, 'public_company': 'PRIVATE@company.example'}]
        queries = node_search_plan(CITY, TOPIC, targets + ['产品第' + str(n) for n in range(10)])
        self.assertEqual(len(queries), 12)
        self.assertTrue(queries[0].startswith(CITY + ' ' + SUBSTRATE))
        self.assertIn(company, queries[6])
        self.assertIn('履约风险', queries[6])
        self.assertNotRegex(' '.join(queries), 'PRIVATE|解决方案|信息表|产品第4')

    def test_first_round_covers_every_product_before_any_follow_up(self):
        company = '湖州甲材料有限公司'
        names = [SUBSTRATE, TARGET, '半导体精密零部件', '硅片', '电子特气', '磷化铟衬底（单晶片）']
        targets = [{'name': SUBSTRATE, 'public_company': company}, *names[1:]]
        first = [f'{CITY} {name} 生产基地 企业 项目进展 投产 供应 采购需求' for name in names]
        second = [f'{company if name == SUBSTRATE else CITY} {name} 年度报告 交付 履约风险 进口依赖 技术瓶颈'
                  for name in names]
        self.assertEqual(node_search_plan(CITY, TOPIC, targets), first + second)

    def test_targeted_passage_can_match_a_product_absent_from_the_topic_vocabulary(self):
        quote = '湖州某厂的电子级清洗剂正在送样，尚未通过量产验证。'
        rows = select_source_paragraphs(quote, TOPIC, mode='chain', node_targets=['电子级清洗剂'])
        self.assertEqual([row['quote'] for row in rows], [quote])
        self.assertEqual(rows[0]['target_nodes'], ['电子级清洗剂'])
        self.assertNotIn('grade', rows[0])

    def test_target_must_match_product_and_industry_in_the_passage(self):
        quote = '报告期内本市ＳＯＩ产品的客户验证工作仍在推进中。'
        self.assertEqual(select_source_paragraphs(quote, TOPIC, mode='chain',
                                                  node_targets=['SOI'])[0]['quote'], quote)
        cases = [('电子组装', '本公司从事半导体设备研发。另一子公司为家居灯具提供电子组装业务，已建成本地工厂。'),
                 ('硅片', '湖州某单位开展半导体行业研究。另有光伏硅片项目正式投产并完成首批交付。'),
                 ('SOI', '半导体材料技术进展资料提及SOIL，仅列基础背景，项目实际运行情况尚不明确。'),
                 (SUBSTRATE, '湖州某厂半导体硅片项目已正式投产，目前尚未对外公布产量和客户名单。')]
        for name, quote in cases:
            with self.subTest(name=name):
                self.assertEqual(select_source_paragraphs(quote, TOPIC, mode='chain',
                                                         node_targets=[name]), [])

    def test_local_risk_and_second_product_survive_a_full_first_document(self):
        background = [f'异地第{i}厂披露半导体芯片、碳化硅衬底的生产和交付，最新一期企业年报已经发布。'
                      for i in range(30)]
        rows = select_source_paragraphs('\n\n'.join(background + [SUPPLY, TRIAL, RISK]), TOPIC,
                                        mode='chain', city=CITY, limit=3, node_targets=[SUBSTRATE, TARGET])
        self.assertEqual([r['quote'] for r in rows], [RISK, TRIAL, SUPPLY])

    def test_retrieval_uses_whole_public_excerpts_and_verifiable_ids(self):
        text = '\n\n'.join([TRIAL, SUPPLY, RISK])
        provider = FakeSearch([{'url': URL, 'text': text, 'title': '月度记录'}])
        data = research_topic(CITY, TOPIC, mode='chain', provider=provider,
                              node_targets=[{'name': SUBSTRATE, 'public_company': '湖州甲材料有限公司'},
                                            TARGET], basis=['PRIVATE_NOTE'], questions=['PRIVATE_REPLY'])
        self.assertEqual(len(provider.calls), 4)
        self.assertNotIn('PRIVATE', json.dumps(provider.calls))
        self.assertEqual(data['status'], 'ready')
        self.assertEqual([r['quote'] for r in data['evidence']], [RISK, TRIAL, SUPPLY])
        original = next(iter(data['sources'].values()))
        self.assertEqual(original['fulltext_sha256'], hashlib.sha256(text.encode()).hexdigest())
        catalog = chain_source_catalog(data, {'topic': TOPIC, 'city': CITY})
        self.assertEqual(set(catalog), {r['id'] for r in data['evidence']})

    def test_snippet_does_not_count_and_invalid_label_does_not_start_a_search(self):
        provider = FakeSearch([{'url': URL, 'description': SUPPLY, 'title': '月度记录'}])
        for name in ('解决方案', '某人@样例', '13600000000'):
            self.assertEqual(research_topic(CITY, TOPIC, mode='chain', provider=provider,
                                            node_targets=[name])['evidence'], [])
        self.assertEqual(provider.calls, [])
        result = research_topic(CITY, TOPIC, mode='chain', provider=provider, node_targets=[SUBSTRATE])
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(result['evidence'], [])
        self.assertNotEqual(result['status'], 'ready')
