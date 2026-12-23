"""Public intentions, individual works and open questions are different objects."""
import json
import unittest

from backend.claim_support import premise_error
from backend.evidence_grounding import funnel_demand_anchors
from backend.opportunity_rules import PRIORITY_FIELDS, SELECTION_GUIDE
from backend.report_analysis import analytical_priority, review_priorities, policy_context
from backend.topic_reports import (_selection_rejections, build_report, evidence_catalog,
                                   normalize_plan, plan_prompt, render_report)
from backend.topic_report_route import _check_publication
from tests.test_public_directions import CITY, reply


CTX = dict(city=CITY, topic='传感器')


def sample():
    row = reply()
    return dict(status='ready', **CTX,
                evidence=[dict(id='R', source_id='doc', source_type='government', status='source',
                               title='本市工业方向公开答复', quote=row['quote'], url=row['url'])],
                sources={'doc': dict(fulltext=row['_fulltext'], url=row['url'], source_type='government',
                                     fulltext_sha256=row['fulltext_sha256'])})


def invitation():
    return dict(focus='压力传感器', scope='local', opportunity_type='planned_development',
                basis_type='public_direction', evidence_ids=['R'], policy_ids=[],
                comparison='公开答复提出引进压力传感器等企业，不能据此确认企业已量产或已有本地采购需求。',
                reason='压力传感器列在招引对象中，可先确认应用条件。',
                action='先向属地核实压力传感器承接条件，再向使用方核实具体需求。')


def project():
    return dict(focus='智能传感专业园区', scope='project', opportunity_type='project_followup',
                evidence_ids=['R'], comparison='答复提出打造智能传感专业园区，当前建设进度待核。',
                reason='可核查园区传感器项目承接条件。', action='向园区核实建设进展和准入要求。')


def verdict(*_args):
    return dict(verdicts=[dict(index=0, valid=True, reason='复核意见同意')])

class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.research = sample()
        self.catalog = evidence_catalog(self.research)

    def test_shared_contract_and_feedback_for_evidence_only_project(self):
        system, prompt = plan_prompt(CTX, self.research, 2)
        self.assertIn(SELECTION_GUIDE, system)
        self.assertEqual(len(PRIORITY_FIELDS['opportunity_type'].split('或')), 5)
        self.assertIn('evidence_ids', PRIORITY_FIELDS)
        self.assertNotIn('priorities有四类', system)
        self.assertIn('压力传感器', json.loads(prompt)['evidence'][0]['public_targets'])
        proposals = [dict(project(), evidence_ids=[]), dict(project(), focus='传感技术园'),
                     dict(project(), focus='压力传感器'), dict(invitation(), evidence_ids=['unknown'])]
        result = _selection_rejections({'priorities':proposals},
            {'analytical_priorities':[], 'companies':[]}, self.catalog, CTX)
        self.assertEqual([r['code'] for r in result],
                         ['missing_evidence_ids','object_not_found','no_local_project','missing_evidence_ids'])
        self.assertNotIn('实际约束', str(result))

    def test_project_and_direction_need_separate_reviews_and_proofs(self):
        for item in (invitation(), project()):
            candidate = analytical_priority(item, self.catalog, CTX, [])
            self.assertEqual(candidate['state'], 'pending_review')
            ref = candidate['public_references']['R']
            for field in ('match','section','context'):
                part = ref[field]
                self.assertEqual(self.catalog['R']['_fulltext'][part['start']:part['end']], part['quote'])
            approved, _ = review_priorities([candidate], self.catalog, CTX, verdict)
            self.assertEqual(approved[0]['state'], 'reviewed_inference')
            self.assertFalse(review_priorities([candidate], self.catalog, CTX, lambda *a: {})[0])
            self.assertIsNone(analytical_priority(item, self.catalog, dict(CTX, topic='编织设备'), []))
            self.assertIsNone(analytical_priority(item, self.catalog, dict(CTX, city='江州市'), []))
            self.assertIsNone(analytical_priority(dict(item, evidence_ids=['R','bad']), self.catalog, CTX, []))
            self.assertIsNone(analytical_priority(dict(item, reason='项目已经落地。'), self.catalog, CTX, []))

    def test_no_promotion_by_relabelling_or_display_hints(self):
        row = self.catalog['R']
        self.assertIsNone(policy_context(dict(row, source_excerpt=row['_fulltext'], title='江浦市产业规划答复意见')))
        for item in (dict(invitation(), basis_type='formal_plan', policy_ids=['R']),
                     dict(invitation(), policy_ids=['R']), dict(invitation(), focus='智能传感专业园区'),
                     dict(invitation(), reason='本地存在压力传感器供应缺口。'),
                     dict(invitation(), comparison='正式规划提出引进压力传感器等企业。'),
                     dict(project(), comparison='园区建设已确认十家采购订单。')):
            self.assertIsNone(analytical_priority(item, self.catalog, CTX, []))
        row['_selection_hints']['public_targets'].append('甲类仪器')
        row['_excluded_ranges'] = [[0, len(row['_fulltext'])]]
        self.assertIsNone(analytical_priority(invitation(), self.catalog, CTX, []))

    def test_real_retry_receives_actionable_feedback(self):
        calls = []
        def model(system, prompt, tokens):
            req = json.loads(prompt)
            calls.append(req)
            if 'proposals' in req:
                return verdict()
            self.assertIn(SELECTION_GUIDE, system)
            if 'selection_feedback' in req:
                self.assertEqual(req['selection_feedback']['rejected'][0]['code'], 'missing_evidence_ids')
                return dict(priorities=[project()])
            return dict(basis=['R'], priorities=[dict(project(), evidence_ids=[])])
        report = build_report(CTX, self.research, 1, model)
        self.assertEqual(len(calls), 3)
        self.assertEqual(report['analysis']['priorities'][0]['scope'], 'project')

    def test_chain_source_only_published_when_question_has_exact_text_and_reference(self):
        for phase in (1, 2):
            for focus in ('压力传感器','微型仪表'):
                plan = normalize_plan(dict(chain=['R'], questions=[
                    dict(focus=focus, evidence_ids=['R'], action='verify_supply')]), self.research, CTX)
                text, sources = render_report(plan, CTX, self.research, phase)
                if focus == '压力传感器':
                    self.assertIn('待核问题的原文背景', text)
                    self.assertIn('引进压力传感器', text)
                    _check_publication(dict(plan=plan, sources=sources, text=text,
                                            analysis={'priorities':[]}), self.catalog, phase)
                else:
                    self.assertNotIn('待核问题的原文背景',text)
                    self.assertNotIn('引进压力传感器',text)
                self.assertFalse(plan['analytical_priorities'])

    def test_listing_appendix_cannot_be_used_as_a_legacy_matching_anchor(self):
        intro = '已通过来源核实的报告依据和分析内容。'
        text = intro + '\n## 待核实技术线索\n一条尚未核实发布主体的匿名技术任务。'
        result = funnel_demand_anchors(dict(topic='T',reportState=dict(topic='T',text=text,phase=2)))
        self.assertEqual([r['quote'] for r in result], [intro])

    def test_nonassertions_cannot_cover_other_claims_or_serve_as_proof(self):
        for text in ('不能据此确认甲公司已量产或已有本地采购需求。',
                     '取得建设批复、环评文件和项目入驻清单后再评估。',
                     '先确认是否有明确认证、送样或采购需求。'):
            self.assertFalse(premise_error(text, []))
        for text in ('不能据此确认企业已投产，但甲公司已量产。',
                     '不能据此确认产能且甲公司已量产。', '不能据此确认产能，甲公司已投产。',
                     '取得规划批复、项目入驻清单后再对接已投产的企业。',
                     '确认是否有订单，甲公司已投产。', '不能据此确认乙公司已投产但甲公司已投产。'):
            self.assertTrue(premise_error(text, []), text)
        self.assertTrue(premise_error('甲公司已有采购需求。', [{'quote':'不能据此确认甲公司已有采购需求。'}]))
