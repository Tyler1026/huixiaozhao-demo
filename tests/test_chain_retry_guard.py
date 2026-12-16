"""Drafts cannot start a chain job or receive a late result for an older report."""

import unittest
from unittest.mock import Mock

import test_topic_chain_route as route


class DraftGuardTests(unittest.TestCase):
    def run_route(self, handler, **kwargs):
        return route.ChainRouteTests().run_route(handler, **kwargs)

    def test_draft_guard_precedes_research_even_if_client_claims_full_report(self):
        for flags in ({'phaseByTopic': {'商业火箭': 1}, 'phase': 2},
                      {'phaseByTopic': {'商业火箭': '1'}}, {'phase': 1}):
            with self.subTest(flags=flags):
                base = route.state()
                base['REPORTSTATE']['p'].update(flags)
                handler = route.Handler(base)
                research = Mock(return_value=route.findings())
                body = dict(route.ChainRouteTests().body(handler), phase=2)
                text, _ = self.run_route(handler, research=research, body=body)
                self.assertEqual(handler.status, 409)
                self.assertIn('report_draft', text)
                research.assert_not_called()
                self.assertEqual(handler.writes, 0)

    def test_recheck_at_commit_even_when_draft_has_identical_text(self):
        base = route.state()
        base['REPORTSTATE']['p']['phaseByTopic'] = {'商业火箭': 2}
        handler = route.Handler(base)

        def research(*args, **kwargs):
            handler.data['REPORTSTATE']['p']['phaseByTopic']['商业火箭'] = 1
            return route.findings()

        text, _ = self.run_route(handler, research=research)
        self.assertIn('report_draft', text)
        self.assertNotIn('chain.result', text)
        self.assertEqual(handler.writes, 0)

    def test_legacy_without_phase_and_exact_full_report_still_work(self):
        for flags in ({}, {'phase': 1, 'topic': '其他方向'},
                      {'phase': 1, 'phaseByTopic': {'商业火箭': 2}}):
            with self.subTest(flags=flags):
                base = route.state()
                base['REPORTSTATE']['p'].update(flags)
                handler = route.Handler(base)
                text, _ = self.run_route(handler)
                self.assertIn('chain.result', text)
                self.assertEqual(handler.writes, 1)
