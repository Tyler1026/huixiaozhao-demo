"""Publication must use an in-body source and keep refreshed cards evidence-bound."""
import hashlib
import json
import unittest
from unittest.mock import patch

from backend.topic_report_route import serve_topic_report
from backend.topic_priorities_route import serve_topic_priorities
from backend.topic_reports import build_report, render_report
import test_topic_report_pipeline as reports
import test_topic_priorities_route as directions


class PublicationGuardTests(unittest.TestCase):
    def run_report(self, mode, *, basis, stream=True):
        handler = reports.Handler(reports.state())
        body = dict(mode=mode, stream=stream, projectKey='p', topic='氢能', reportRequestId='r1',
                    confirmations=[{'text': '核实需求', 'status': 'confirmed'}] if mode == 'full' else [])
        plan = dict(basis=basis, chain=reports.plan()['chain'], companies=[], priorities=[], questions=[])
        audits = []
        with patch('backend.topic_report_route.require_session', return_value=handler._principal), \
                patch('backend.topic_report_route.scoped_sync_view', side_effect=lambda state, _: state):
            serve_topic_report(handler, body, read_state=lambda: handler._scoped_state,
                               complete=lambda *args: plan, audit=audits.append,
                               package_loader=lambda *args: reports.bundle())
        return handler.status, handler.wfile.getvalue().decode(), audits[-1]

    def test_hidden_chain_sources_do_not_make_a_report_publishable(self):
        # The draft omits chain-only sources. A limited full report may keep
        # them in metadata with no citation in the body.
        for mode in ('draft', 'full'):
            with self.subTest(mode=mode):
                _, reply, audit = self.run_report(mode, basis=[])
                self.assertIn('insufficient_topic_evidence', reply)
                self.assertEqual(audit['outcome'], 'incomplete')
                self.assertNotIn('research.complete', reply)
                self.assertNotIn('[DONE]', reply)
                self.assertNotIn('"content":', reply)
                status, reply, _ = self.run_report(mode, basis=[], stream=False)
                self.assertEqual(status, 422)
                self.assertEqual(json.loads(reply)['error'], 'insufficient_topic_evidence')

    def test_bibliography_does_not_replace_a_citation_in_the_final_render(self):
        def bibliography_only(*args):
            text, sources = render_report(*args)
            return '## 参考文献\n' + text.split('## 参考文献')[-1], sources
        with patch('backend.topic_reports.render_report', side_effect=bibliography_only):
            _, reply, audit = self.run_report('full', basis=reports.plan()['basis'])
        self.assertIn('insufficient_topic_evidence', reply)
        self.assertEqual(audit['outcome'], 'incomplete')

    def test_card_metadata_must_match_the_reviewed_plan(self):
        def stale_metadata(*args, **kwargs):
            result = build_report(*args, **kwargs)
            result['analysis']['priorities'] = [dict(state='reviewed_inference',
                                                     evidence_ids=reports.plan()['basis'])]
            return result
        with patch('backend.topic_report_route.build_report', side_effect=stale_metadata):
            _, reply, audit = self.run_report('draft', basis=reports.plan()['basis'])
        self.assertIn('evidence_validation_failed', reply)
        self.assertEqual(audit['outcome'], 'incomplete')
        self.assertNotIn('research.complete', reply)

    def test_cited_basis_survives_with_an_unused_chain_source(self):
        for mode in ('draft', 'full'):
            with self.subTest(mode=mode):
                status, reply, _ = self.run_report(mode, basis=reports.plan()['basis'], stream=False)
                self.assertEqual(status, 200)
                self.assertIn(reports.bundle()['evidence'][0]['url'],
                              json.loads(reply)['choices'][0]['message']['content'])


class RefreshGuardTests(unittest.TestCase):
    def refresh(self, modify, build=directions.plan):
        state = directions.state()
        saved = state['REPORTSTATE']['p']['researchByTopic'][directions.TOPIC]
        # Same original in the current catalog, under a previous card ID.
        previous = dict(directions.findings()['evidence'][0], id='old')
        saved['sources'].append(previous)
        old = dict(focus='中试验证', scope='industry', state='reviewed_inference',
                   comparison='原文披露已完成中试验证', reason='建议先核实可用的验证条件',
                   action='核实是否已签约及合作条件', evidence_ids=['old'])
        saved['analysis']['priorities'] = [old]
        modify(saved, old)
        handler = directions.Handler(state)
        with patch('backend.topic_priorities_route.require_session', return_value=handler._principal):
            serve_topic_priorities(handler, directions.body(handler), complete=lambda *args: {},
                                   build=build, package_loader=lambda *args: directions.findings(),
                                   audit=lambda row: None)
        return handler, json.loads(handler.wfile.getvalue())

    def test_valid_old_card_survives_new_id_collisions(self):
        handler, reply = self.refresh(lambda *args: None)
        self.assertEqual(handler.writes, 1)
        saved = reply['reportResearch']
        self.assertEqual(saved['analysis']['priorities'][-1]['evidence_ids'], ['old'])
        self.assertEqual(len(saved['analysis']['priorities']), 2)

    def test_hash_bound_saved_excerpt_outside_refresh_budget_can_survive(self):
        def archived(saved, row):
            source = saved['sources'][-1]
            source['url'] = 'https://www.shanghai.gov.cn/archive'
            digest = hashlib.sha256((source['url'] + '\0' + source['quote']).encode()).hexdigest()
            source['id'] = 'tr_' + digest[:20]
            row['evidence_ids'] = [source['id']]
        _, reply = self.refresh(archived)
        self.assertEqual(len(reply['reportResearch']['analysis']['priorities']), 2)

    def test_old_cards_cannot_inherit_evidence_or_bypass_premise_review(self):
        for modify in (
            lambda saved, row: row.update(action='请联系已签约入驻的项目业主核实扩产计划'),
            lambda saved, row: row.update(evidence_ids=['missing']),
            lambda saved, row: saved.update(reportText='另一版本的报告正文'),
            lambda saved, row: saved['sources'][-1].update(quote='已被替换的历史片段'),
            lambda saved, row: saved['sources'].insert(0, dict(saved['sources'][-1], quote='冲突来源')),
        ):
            with self.subTest(change=modify.__code__.co_firstlineno):
                handler, reply = self.refresh(modify)
                self.assertEqual(handler.writes, 1)
                cards = reply['reportResearch']['analysis']['priorities']
                self.assertEqual([r['focus'] for r in cards], ['液流电池隔膜'])
                self.assertEqual(cards, handler.data['REPORTSTATE']['p']['researchByTopic'][
                    directions.TOPIC]['analysis']['priorities'])

    def test_an_unreviewed_or_empty_new_card_cannot_be_saved(self):
        for broken in ({'state': 'pending_review'}, {'evidence_ids': []}):
            with self.subTest(broken=broken):
                result = directions.plan()
                result['plan']['analytical_priorities'][0].update(broken)
                handler, reply = self.refresh(lambda *args: None, build=lambda *args, **kwargs: result)
                self.assertEqual(handler.status, 422)
                self.assertEqual(reply['error'], 'evidence_validation_failed')
                self.assertEqual(handler.writes, 0)


class ProjectPremiseTests(unittest.TestCase):
    """Hold the model's approval fixed, vary only the project's actual status."""
    context = {'city': '闵行区', 'topic': directions.TOPIC}
    sid = 'tr_' + '1' * 20
    action = '请对接已投产的储能装备项目业主，核实后续需求。'

    def findings(self, operational=False):
        result = directions.findings()
        stage = '已正式投产' if operational else '仍在规划，尚未投产'
        quote = f'闵行区储能装备项目{stage}，具体采购需求须另行核实。'
        result['evidence'][0].update(id=self.sid, quote=quote, origin_id='a', publisher_id='shanghai.gov.cn')
        result['sources']['a'].update(fulltext=quote, fulltext_sha256=hashlib.sha256(quote.encode()).hexdigest())
        return result

    def model(self, calls, *, supplement=False):
        proposal = dict(focus='储能装备项目', opportunity_type='project_followup', scope='project',
                        evidence_ids=[self.sid], comparison='项目采购情况仍需核实。',
                        reason='可向项目业主调研储能装备需求。', action=self.action)

        def complete(system, prompt, tokens):
            payload = json.loads(prompt)
            if 'proposals' in payload:
                calls.append('review')
                return {'verdicts': [dict(index=0, valid=True, reason='模拟审稿通过')]}
            if 'evidence' in payload:
                calls.append('select')
                return dict(basis=[self.sid], chain=[], priorities=[] if supplement else [proposal])
            calls.append('supplement' if 'previous_review' in payload else 'refresh')
            return dict(priorities=[proposal])
        return complete

    def test_unsupported_project_becomes_a_cited_task_without_a_reviewed_card(self):
        for phase in (1, 2):
            with self.subTest(phase=phase):
                calls = []
                report = build_report(self.context, self.findings(), phase, self.model(calls))
                self.assertEqual(calls, ['select', 'review'])
                self.assertEqual(report['analysis']['priorities'], [])
                self.assertEqual(report['analysis']['direction_generation']['status'], 'verification_only')
                task, = report['plan']['priorities']
                self.assertEqual((task['focus'], task['action'], task['evidence_ids']),
                                 ('储能装备项目', 'verify_timeline', [self.sid]))
                self.assertNotIn(self.action, report['text'])
                self.assertIn('进度', report['text'])
                self.assertIn(self.findings()['evidence'][0]['url'], report['text'])

    def test_supplementary_proposals_cannot_bypass_premise_checks(self):
        calls = []
        report = build_report(self.context, self.findings(), 2, self.model(calls, supplement=True))
        self.assertEqual(calls, ['select', 'supplement', 'review'])
        review, = report['analysis']['review_diagnostics']
        self.assertEqual((review['stage'], review['code']), ('supplement', 'unsupported_premise'))
        self.assertEqual(report['analysis']['priorities'], [])
        self.assertNotIn(self.action, report['text'])

    def test_standalone_refresh_only_saves_the_supported_project_premise(self):
        for operational in (False, True):
            with self.subTest(operational=operational):
                handler, calls = directions.Handler(), []
                with patch('backend.topic_priorities_route.require_session', return_value=handler._principal):
                    serve_topic_priorities(handler, directions.body(handler), complete=self.model(calls),
                                           package_loader=lambda *args: self.findings(operational),
                                           audit=lambda row: None)
                self.assertEqual(calls, ['refresh', 'review'])
                self.assertEqual(handler.status, 200)
                self.assertEqual(json.loads(handler.wfile.getvalue())['updated'], operational)
                self.assertEqual(handler.writes, int(operational))
                saved = handler.data['REPORTSTATE']['p']['researchByTopic'][directions.TOPIC]
                cards = saved['analysis']['priorities']
                self.assertEqual([row['action'] for row in cards], [self.action] if operational else [])
                if operational:
                    cited = {row['id']: row['quote'] for row in saved['sources']}
                    self.assertIn('已正式投产', cited[cards[0]['evidence_ids'][0]])
