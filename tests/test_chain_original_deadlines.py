"""Offline timing contracts for the city chain's OpenAI search route."""
import json
import threading
import time
import unittest
import urllib.error
from unittest.mock import Mock, patch

from backend.topic_chain import chain_source_catalog
from backend.topic_research import research_topic
from report_service.providers import OpenAIResearchProvider, ProviderError
from test_public_originals import Response


class ChainOriginalDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.provider = OpenAIResearchProvider.from_env({
            'HXZ_PRIMARY_PROVIDER': 'openai', 'HXZ_ENABLE_LIVE': '1',
            'HXZ_OPENAI_AUX_ENABLED': '1', 'HXZ_OPENAI_AUX_MODEL': 'offline',
            'OPENAI_API_KEY': 'offline', 'HXZ_MODEL_KEY': 'offline',
            'HXZ_MODEL_URL': 'https://model.example/chat/completions',
            'HXZ_MODEL_NAME': 'offline',
        })
        self.urls = ['https://www.huzhou.gov.cn/' + name for name in ('first', 'slow', 'last')]
        self.page = ('<article><p>' + '湖州市某厂的碳化硅衬底已正式量产。' * 4 + '</p></article>').encode()
        self.provider._primary_search = Mock(side_effect=AssertionError('unexpected provider'))
        self.addCleanup(self.provider._primary_search.assert_not_called)

    def discovery(self, request, *, timeout):
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, self.budget)
        payload = {'status': 'completed', 'output': [{
            'type': 'web_search_call', 'status': 'completed',
            'action': {'sources': [{'url': url} for url in self.urls]},
        }]}
        return 200, json.dumps(payload).encode(), request.full_url

    def search(self, seconds):
        self.budget = seconds
        self.provider.chain_search_deadline = time.monotonic() + seconds
        return self.provider._search('湖州市 碳化硅衬底 本地投产记录', 5)

    def test_slow_original_keeps_completed_rows_in_source_order(self):
        release, last, slow_done = threading.Event(), threading.Event(), threading.Event()
        timeouts = []

        def fetch(req, timeout):
            timeouts.append(timeout)
            if req.full_url == self.urls[1]:
                release.wait(2)
                slow_done.set()
            elif req.full_url == self.urls[0]:
                last.wait(1)
            else:
                last.set()
            return Response(self.page)

        opener = Mock()
        opener.open.side_effect = fetch
        with patch.object(self.provider, '_request', self.discovery), \
             patch('backend.public_originals._public_destination'), \
             patch('urllib.request.build_opener', return_value=opener):
            try:
                payload = self.search(.25)
                self.assertFalse(slow_done.is_set())
                self.assertEqual(len(timeouts), 3)
                self.assertTrue(all(0 < value <= self.budget for value in timeouts))
                self.assertTrue(payload['partial_timeout'])
                self.assertEqual([row['url'] for row in payload['results']], self.urls[::2])
            finally:
                release.set()
        self.assertTrue(slow_done.wait(1))
        self.assertEqual([row['url'] for row in payload['results']], self.urls[::2])

    def test_expired_budget_starts_no_discovery_or_originals(self):
        with patch.object(self.provider._auxiliary, 'discover') as discover, \
             patch('backend.public_originals.fetch_public_originals') as fetch:
            self.assertEqual(self.search(-1), {'results': [], 'partial_timeout': True})
            discover.assert_not_called()
            fetch.assert_not_called()

    def test_stalled_discovery_returns_on_deadline_and_never_starts_fetch(self):
        release, done = threading.Event(), threading.Event()

        def stall(request, *, timeout):
            release.wait(2)
            done.set()
            return self.discovery(request, timeout=timeout)

        with patch.object(self.provider, '_request', side_effect=stall), \
             patch('backend.public_originals.fetch_public_originals') as fetch:
            try:
                self.assertEqual(self.search(.15), {'results': [], 'partial_timeout': True})
                self.assertFalse(done.is_set())
            finally:
                release.set()
            self.assertTrue(done.wait(1))
            fetch.assert_not_called()

    def test_transport_timeout_is_distinct_from_other_provider_failures(self):
        with patch.object(self.provider, '_transport',
                          side_effect=urllib.error.URLError(TimeoutError('offline timeout'))):
            self.assertEqual(self.search(1), {'results': [], 'partial_timeout': True})
        with patch.object(self.provider, '_request', return_value=(429, b'', None)):
            with self.assertRaisesRegex(ProviderError, '429'):
                self.search(1)

    def test_fast_fetch_preserves_success_and_marks_only_real_timeouts(self):
        for failure, timed_out in [(None, False), (ValueError('invalid'), False),
                                   (urllib.error.URLError(TimeoutError()), True)]:
            with self.subTest(failure=failure):
                opener = Mock()
                def fetch(req, timeout):
                    if req.full_url == self.urls[1] and failure:
                        raise failure
                    return Response(self.page)
                opener.open.side_effect = fetch
                with patch.object(self.provider, '_request', self.discovery), \
                     patch('backend.public_originals._public_destination'), \
                     patch('urllib.request.build_opener', return_value=opener):
                    payload = self.search(1)
                self.assertEqual([r['url'] for r in payload['results']],
                                 self.urls[::2] if failure else self.urls)
                self.assertEqual(payload.get('partial_timeout', False), timed_out)

    def test_partial_retrieval_keeps_only_verified_originals_in_city_research(self):
        context = {'city': '湖州市', 'topic': '半导体电子材料补链'}
        quote = '湖州市某厂的碳化硅衬底已正式量产，本月已向合作方提供首批样品，并取得对方的签收凭证。'
        self.budget = 1
        opener = Mock()

        def fetch(req, timeout):
            if req.full_url == self.urls[0]:
                return Response(('<article><p>' + quote + '</p></article>').encode())
            raise TimeoutError('offline fixture')

        opener.open.side_effect = fetch
        with patch.object(self.provider, '_request', self.discovery), \
             patch('backend.public_originals._public_destination'), \
             patch('urllib.request.build_opener', return_value=opener):
            result = research_topic(**context, mode='chain', city_chain=True, provider=self.provider,
                                    node_targets=['碳化硅衬底'], deadline_seconds=self.budget)
        self.assertFalse(hasattr(self.provider, 'chain_search_deadline'))
        self.assertEqual(result['status'], 'pending')
        self.assertEqual([e['code'] for e in result['errors']], ['research_deadline'] * len(result['queries']))
        sources = list(chain_source_catalog(result, context).values())
        self.assertEqual([(s['url'], s['quote']) for s in sources], [(self.urls[0], quote)])
