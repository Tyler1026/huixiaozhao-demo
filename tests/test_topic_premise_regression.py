"""An approving reviewer must not turn unrelated evidence into a factual premise."""
import json
import unittest

from backend.claim_support import premise_error
from backend.topic_composition import CHAPTERS, compose_report
from backend.topic_reports import evidence_catalog, render_report
from test_report_analysis import bundle, skeleton
from test_topic_composition import approve


# Identical claim, one contradictory excerpt and one supporting excerpt.
PAIRS = (
    ('E01', '甲方负责电子材料的研发和供应。',
     '甲方负责展会接待，乙方负责电子材料的研发和供应。',
     '乙方负责展会接待，甲方负责电子材料的研发和供应。'),
    ('E02', '项目公司的生产基地设在湖州市。',
     '项目公司注册在湖州市，生产基地设在苏州市。',
     '项目公司注册在苏州市，生产基地设在湖州市。'),
    ('E03', '该项目固定资产投资金额为2亿元。',
     '项目总投资2亿元，具体固定资产投资金额尚未披露。',
     '项目总投资尚未披露，固定资产投资2亿元。'),
    ('E04', '该项目的电子材料生产线已正式投产。',
     '项目电子材料生产线尚未投产，仍在验收。',
     '项目电子材料生产线已通过验收并正式投产。'),
    ('E05', '该企业目前明确表达了来湖州投资的意向。',
     '企业曾表达来湖州投资意向，最新公告明确撤回该意向。',
     '企业此前未作决定，最新公告明确表达来湖州投资意向。'),
    ('E06', '园区目前有可立即交付的洁净厂房。',
     '园区正在征询洁净厂房建设需求，目前没有可交付的洁净厂房。',
     '园区已建成洁净厂房，当前有空置洁净厂房可立即交付。'),
    ('E07', '全市电子材料规上企业共计205家。',
     '全市半导体及光电规上企业合计205家，未披露电子材料规上企业数量。',
     '全市电子材料规上企业合计205家，未披露半导体及光电规上企业数量。'),
    ('E08', '该项目2025年实际产值为10亿元。',
     '2024年实际产值为10亿元，2025年实际产值为6亿元。',
     '2024年实际产值为6亿元，2025年实际产值为10亿元。'),
    ('E09', '甲方已与乙方正式签署采购合同。',
     '甲方向乙方索取了产品报价，尚未签署采购合同。',
     '甲方向乙方索取了产品报价，双方随后正式签署采购合同。'),
    ('E10', '该园区已向该项目开放检测服务。',
     '园区拟向项目提供检测服务，目前服务尚未开放。',
     '园区已面向该项目正式开放检测服务。'),
    ('E11', '参会企业已提交采购需求信息表。',
     '请参会企业在指定日期前提交采购需求信息表。',
     '回执显示参会企业已提交采购需求信息表。'),
    ('E12', '该企业已交付6英寸衬底13.5万片。',
     '合同约定该企业年内交付6英寸衬底13.5万片。',
     '履约记录显示该企业已交付6英寸衬底13.5万片。'),
    ('E13', '东港电子材料工厂已正式投产。',
     '西港电子材料工厂已正式投产。东港电子材料工厂尚未投产。',
     '东港电子材料工厂已正式投产。西港电子材料工厂尚未投产。'),
    ('E14', '企业的电子材料产线已正式投产。',
     '企业的电子材料产线已具备投产条件。',
     '企业的电子材料产线已通过验收并正式投产。'),
    ('E15', '该公司的电子材料项目已投产。',
     '公司承诺电子材料项目年底前投产。',
     '公司的电子材料项目已于年初投产。'),
)

# Shortened offline fixture based on 雅克科技 2025 年度报告摘要, p. 3.
DISCLOSURE = {
    'url': 'https://static.cninfo.com.cn/finalpage/2026-04-28/1225216876.PDF',
    'source_type': 'disclosure',
    'quote': ('湖州雅克华飞电子材料有限公司“年产3.9万吨半导体核心材料项目”完成原材料产线建设，'
              '雅克先科（成都）电子材料有限公司“年产2.4万吨电子材料项目”已有9条产线转入批量生产。'),
}
CONTEXT = {'city': '湖州市', 'topic': '半导体电子材料补链'}


class TopicPremiseRegressionTests(unittest.TestCase):
    def check_premise(self, source, chapter, kind, sentence, allowed, *, full=False, uncited=None):
        research = bundle([source, uncited] if uncited else [source], **CONTEXT)
        plan = skeleton(research)
        ref = research['evidence'][0]['id']
        plan['chain'] = [ref]
        plan['analytical_priorities'] = [{
            'state': 'reviewed_inference', 'evidence_ids': [ref], 'focus': '电子材料项目',
            'opportunity_type': 'project_followup', 'scope': 'project',
            'comparison': '尚需补充对照样本。', 'reason': '项目仍需进一步调研。',
            'action': '请向项目方核实具体建设进展及产品规格。',
        }]
        if full:
            plan['companies'] = [{'name': '湖州雅克华飞电子材料有限公司',
                                  'product': '半导体核心材料', 'evidence_ids': [ref]}]
        else:
            research['status'] = 'pending'

        def paragraph(cid, role, default):
            return {'kind': role, 'text': sentence if (cid, role) == (chapter, kind) else default,
                    'evidence_ids': [ref]}

        paragraphs = {
            'basis': [paragraph('basis', 'fact', source['quote']),
                      paragraph('basis', 'analysis', '项目进度需要按实施主体分别核实。')],
            'chain': [paragraph('chain', 'analysis', '具体供货情况需要补充其他材料。'),
                      paragraph('chain', 'recommendation', '请向项目方核实产品规格与客户需求。')],
            'priorities': [paragraph('priorities', 'analysis', '应先对照项目披露的产品规格。')],
            'companies': [paragraph('companies', 'fact', source['quote']),
                          paragraph('companies', 'analysis', '尚需向企业核实外供和采购情况。')],
            'actions': [paragraph('actions', 'recommendation', '请分别核实项目产能和外供范围。')],
        }
        requested = []

        def complete(system, prompt, budget):
            request = json.loads(prompt)
            if 'requested_chapters' not in request:
                return approve(request['chapters'])
            # Keep returning the same premise even on a targeted repair.
            ids = request['requested_chapters']
            requested.extend(ids)
            return {'chapters': [{'id': cid, 'paragraphs': paragraphs[cid]} for cid in ids]}

        result = compose_report(plan, CONTEXT, evidence_catalog(research), complete)
        self.assertEqual(set(requested), set(CHAPTERS) if full else {'chain'})
        self.assertNotIn('composition_unavailable', [d['code'] for d in result['diagnostics']])
        text, sources = render_report(dict(plan, composition=result), CONTEXT, research, 2)
        self.assertTrue(any(s['id'] == ref and s['cited_in_report'] for s in sources))
        published = {c['id']: c for c in result['chapters']}
        if allowed:
            self.assertEqual(result['status'], 'reviewed' if full else 'limited')
            self.assertIn({'kind': kind, 'text': sentence, 'evidence_ids': [ref]},
                          published[chapter]['paragraphs'])
            self.assertTrue(any(sentence in line and research['evidence'][0]['url'] in line
                                for line in text.splitlines()))
        else:
            self.assertNotIn(sentence, text)
            self.assertEqual(result['status'], 'limited')
            self.assertEqual(set(published), set(requested) - {chapter})
            self.assertTrue(any(d['chapter'] == chapter and d['code'] == 'chapter_quality_not_approved'
                                for d in result['diagnostics']))

    def test_paired_evidence_in_limited_chain(self):
        for case, claim, wrong, right in PAIRS:
            for kind in ('analysis', 'recommendation'):
                sentence = claim if kind == 'analysis' else claim + '建议安排现场核查。'
                for excerpt, allowed in ((wrong, False), (right, True)):
                    with self.subTest(case=case, kind=kind, allowed=allowed):
                        source = {'quote': '湖州市半导体电子材料专题记录。' + excerpt}
                        self.check_premise(source, 'chain', kind, sentence, allowed)

    def test_same_sentence_different_projects_and_production_stages(self):
        claims = (
            ('成都项目已有9条产线转入批量生产。', True),
            ('湖州项目已有9条产线转入批量生产。', False),
            ('湖州项目原材料产线建设完成。', True),
            ('湖州项目已实现年产3.9万吨。', False),
        )
        for chapter, kind in (('basis', 'fact'), ('chain', 'analysis'), ('actions', 'recommendation')):
            for claim, supported in claims:
                with self.subTest(chapter=chapter, claim=claim):
                    sentence = claim + '建议核实实际交付情况。' if kind == 'recommendation' else claim
                    # Even correct paraphrases may not replace a verbatim fact.
                    self.check_premise(DISCLOSURE, chapter, kind, sentence, supported and kind != 'fact', full=True)

    def test_verifying_a_contract_does_not_presuppose_one(self):
        source = {'quote': '湖州市电子材料项目正在洽谈，双方尚未签约，园区选址待确认。'}
        for sentence, allowed in (('请联系已签约入驻的项目业主，核实后续扩产计划。', False),
                                  ('请向项目业主核实是否签约以及拟选园区。', True)):
            with self.subTest(sentence=sentence):
                self.check_premise(source, 'chain', 'recommendation', sentence, allowed)

    def test_an_uncited_passage_at_the_same_url_cannot_supply_the_metric(self):
        total = '湖州市电子材料项目的总投资为2亿元，固定资产投资未披露。'
        fixed = '湖州市电子材料项目后续公告披露，固定资产投资为2亿元。'
        doc = {'url': 'https://fixture.example/investment', 'fulltext': total + '\n' + fixed}
        for cited, other, allowed in ((total, fixed, False), (fixed, total, True)):
            with self.subTest(cited=cited):
                self.check_premise(dict(doc, quote=cited), 'chain', 'analysis',
                                   '该项目固定资产投资金额为2亿元。', allowed, uncited=dict(doc, quote=other))


class PremiseBoundaryTests(unittest.TestCase):
    def test_actions_cannot_assert_completion_or_change_metric_scope(self):
        for original, unsafe, safe in (
            ('东港工厂计划投产，西港工厂已投产。', '请对接东港已投产企业。', '实际投产时间待核实。'),
            ('本项目仅通过了设备验收。', '本项目已通过客户认证。', '请核实是否已通过客户认证。'),
            ('该公司正在询问设备报价。', '该公司已经采购设备。', '请询问设备采购进度。'),
            ('全市33个项目备案固定资产投资合计280.04亿元。', '该项目实际固定资产投资达280.04亿元。',
             '全市33个项目备案固定资产投资合计280.04亿元。'),
            ('湖州项目正在开展技术验证。', '湖州项目已实现规模化生产。', '请核实是否有量产安排。'),
            ('湖州企业有合作意向。', '本地已具备生产能力。', '先核实是否具备生产能力。'),
            ('企业尚未提交采购需求。', '请跟进企业已提交的采购需求。', '请向企业核实是否已提交采购需求。'),
        ):
            with self.subTest(original=original):
                sources = [{'quote': original}]
                self.assertTrue(premise_error(unsafe, sources, city='湖州市'))
                self.assertFalse(premise_error(safe, sources, city='湖州市'))
