"""Offline city collection tests. No search keys, DNS, model or customer storage."""
import copy
import hashlib
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from backend.city_report_evidence import ORIGINAL_RETRIEVALS
from report_service import city_collect as cc
from report_service.full_contract import canonical_url
from report_service.full_provider import FullLiveProvider
from report_service.providers import OpenAIResearchProvider, ProviderError

URL = 'https://archive.example.gov.cn/annual'
TEXT = ('发布日期：2025年12月6日\n离线甲市制造业统计公报。'
        '统计期为2024年，生产基地位于甲市工业园，主要产品是测试用部件。')
OTHER = '乙市对照资料，' + TEXT


def original(url=URL, text=TEXT, **extra):
    return dict(url=url, text=text, title='离线原文', retrieval_provider='public_original', **extra)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.live = OpenAIResearchProvider(
            model_url='https://chat.example/unused', api_key='offline', search_key='offline',
            enabled=True, transport=Mock(side_effect=AssertionError('unexpected network')))
        self.live._search = Mock(return_value={'web': {'results': [{'url': URL, 'snippet': '搜索摘要'}]}})
        self.tasks = cc.plan('离线省', '甲市')
        self.fetch = self.enterContext(patch.object(cc, 'fetch_public_originals', return_value=[original()]))
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError('unexpected DNS')))

    def test_stable_local_queries_only(self):
        tasks = self.tasks
        self.assertEqual(tasks, cc.plan('离线省', '甲市'))
        self.assertEqual(len({t['id'] for t in tasks}), 12)
        self.assertEqual({t['channel'] for t in tasks}, {'government', 'industry', 'company'})
        self.assertEqual({t['topic'] for t in tasks},
                         {'城市基础', '产业基础', '存量企业', '空间载体', '政策规划', '区域竞争'})
        for task in tasks:
            self.assertTrue(task['query'].startswith('离线省 甲市 '))
            self.assertEqual(set(task), {'id', 'query', 'channel', 'topic'})
        for term in ('生产基地', '原材料', '下游', '客户认证', '批量交付'):
            self.assertIn(term, ' '.join(t['query'] for t in tasks))
        with self.assertRaises(ValueError):
            cc.plan('离线省', '甲市\n任意额外问题')

    def test_brave_summary_is_not_a_source_and_one_fetch_can_serve_three_channels(self):
        tasks = [self.tasks[0], self.tasks[2], self.tasks[4]]
        self.live._search.return_value = {'web': {'results': [{'url': URL, 'description': OTHER, 'text': OTHER}]}}
        result = cc.collect(tasks, FullLiveProvider(self.live))
        self.assertEqual(result['errors'], [])
        doc, = result['documents']
        self.assertEqual(doc['hits'], tasks)
        self.assertEqual(doc['id'], hashlib.sha256(TEXT.encode()).hexdigest())
        self.assertEqual(doc['text'], TEXT)
        self.assertEqual(doc['published'], '2025-12-06')
        self.assertEqual(doc['scope'], 'bounded_text')
        self.assertIn(doc['retrieval'], ORIGINAL_RETRIEVALS)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertEqual(self.fetch.call_args.args[0], [URL])
        self.assertGreater(self.fetch.call_args.kwargs['deadline'], 0)
        self.assertEqual(result['metrics']['queries'], 3)
        self.assertEqual(result['metrics']['fetched'], 1)
        self.assertNotIn('offline', json.dumps(doc))

    def test_openai_only_discovers_then_downloads_and_does_not_use_nationwide_mode(self):
        self.live._openai_search_first = True
        self.live._auxiliary = Mock()
        self.live._auxiliary.discover.return_value = [URL, URL]
        self.fetch.return_value = [original(extraction_scope='first_20_pages')]
        result = cc.collect(self.tasks[4:6], self.live)
        self.live._search.assert_not_called()
        self.assertEqual(self.live._auxiliary.discover.call_count, 2)
        self.assertFalse(self.live._auxiliary.discover.call_args.kwargs['company_mode'])
        self.assertEqual(self.fetch.call_args.args[0], [URL])
        doc, = result['documents']
        self.assertEqual(doc['retrieval'], 'openai_discovery_original')
        self.assertEqual(doc['scope'], 'first_20_pages')

    def test_exa_only_accepts_actual_text_never_highlights_or_summary(self):
        self.live.search_provider = 'exa'
        self.live._search.return_value = {'results': [
            {'url': URL, 'text': TEXT, 'description': OTHER, 'publishedDate': '2025-03-01'},
            {'url': URL + '2', 'highlights': [OTHER]},
            {'url': URL + '3', 'summary': OTHER, 'text': OTHER},
            {'url': URL + '4', 'retrieval': 'brave_snippet', 'text': OTHER}]}
        self.fetch.return_value = []
        result = cc.collect(self.tasks[:1], self.live)
        doc, = result['documents']
        self.assertEqual((doc['retrieval'], doc['text'], doc['published']), ('exa_fulltext', TEXT, '2025-03-01'))
        self.assertEqual(result['metrics']['rejected'], 3)
        self.assertEqual(self.fetch.call_args.args[0], [URL + '2', URL + '3', URL + '4'])

    def test_failed_fetch_and_invalid_destinations_never_save_snippets(self):
        self.live._search.return_value = {'results': [
            {'url': 'https://127.0.0.1/local'}, {'url': 'https://token@archive.example/a'},
            {'url': 'http://archive.example/a'}, {'url': URL, 'snippet': TEXT}]}
        self.fetch.return_value = [original(text='太短'), original('https://unrequested.example/a')]
        result = cc.collect(self.tasks[:1], self.live)
        self.assertEqual(self.fetch.call_args.args[0], [URL])
        self.assertEqual(result['documents'], [])
        self.assertEqual(result['errors'], [{'id': self.tasks[0]['id'], 'code': 'no_original'}])

    def test_content_identity_merges_aliases_hits_and_preserves_input(self):
        self.live.search_provider = 'exa'
        self.live._search.side_effect = lambda query, count: {
            'results': [dict(url=URL + ('?doc=1' if query == self.tasks[0]['query'] else '?doc=2'), text=TEXT)]}
        original_docs = [cc.collect([task], self.live)['documents'][0] for task in self.tasks[:2]]
        before = copy.deepcopy(original_docs)
        merged, = cc.merge_documents(original_docs + original_docs)
        self.assertEqual(merged['hits'], self.tasks[:2])
        self.assertEqual(merged['urls'], [URL + '?doc=1', URL + '?doc=2'])
        self.assertEqual(original_docs, before)
        self.fetch.assert_not_called()

    def test_cache_is_recent_local_verified_and_never_attaches_private_context(self):
        original_doc, = cc.collect(self.tasks[:1], self.live)['documents']
        original_doc['private'] = 'unrelated'
        cache = {canonical_url(URL): original_doc}
        before = copy.deepcopy(cache)
        self.fetch.reset_mock()
        result = cc.collect([dict(self.tasks[3], private='ignored')], self.live, cache=cache)
        doc, = result['documents']
        self.assertEqual(doc['hits'], [self.tasks[3]])
        self.assertNotIn('private', doc)
        self.assertEqual(doc['retrieved_at'], original_doc['retrieved_at'])
        self.assertEqual(cache, before)
        self.assertEqual(result['metrics']['cache_hits'], 1)
        self.fetch.assert_not_called()
        for changes in (
            {'retrieved_at': (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()},
            {'retrieval': 'snippet'}, {'text': OTHER}, {'hits': cc.plan('离线省', '乙市')[:1]},
            {'hits': cc.plan('另省', '甲市')[:1]}, {'url': URL + '?article=7', 'urls': [URL + '?article=7']},
        ):
            with self.subTest(changes=list(changes)):
                self.fetch.reset_mock()
                out = cc.collect(self.tasks[:1], self.live, cache={canonical_url(URL): dict(original_doc, **changes)})
                self.assertEqual(out['metrics']['cache_hits'], 0)
                self.fetch.assert_called_once()

    def test_late_search_cannot_start_a_download_or_erase_another_result(self):
        release = threading.Event()
        def discover(query, count):
            if query == self.tasks[1]['query']:
                release.wait(2)
                return {'results': [{'url': URL + 'late'}]}
            if query == self.tasks[2]['query']:
                raise ProviderError('do not persist token')
            return {'results': [{'url': URL}]}
        self.live._search.side_effect = discover
        try:
            with patch.object(cc, '_SEARCH_SECONDS', .1):
                result = cc.collect(self.tasks[:3], self.live, max_workers=100)
        finally:
            release.set()
        self.assertEqual(result['documents'][0]['text'], TEXT)
        self.assertEqual(result['errors'], [{'id': self.tasks[1]['id'], 'code': 'timeout'},
                                            {'id': self.tasks[2]['id'], 'code': 'search_failed'}])
        self.assertNotIn('token', json.dumps(result))
        self.assertEqual(self.fetch.call_args.args[0], [URL])

    def test_fetch_timeout_keeps_completed_document_and_identifies_missing_task(self):
        self.live._search.side_effect = [{'results': [{'url': URL}]}, {'results': [{'url': URL + '2'}]}]
        def partial(urls, *, deadline, timed_out):
            timed_out.set()
            return [original(urls[0])]
        self.fetch.side_effect = partial
        result = cc.collect(self.tasks[:2], self.live)
        self.assertEqual(len(result['documents']), 1)
        self.assertEqual(result['errors'], [{'id': self.tasks[1]['id'], 'code': 'timeout'}])

    def test_doc_size_and_number_of_fallback_requests_are_bounded(self):
        self.live._search.return_value = {'results': [{'url': URL + str(n)} for n in range(50)]}
        self.fetch.side_effect = lambda urls, **kwargs: [original(u, '离线正文' * 31000) for u in urls]
        result = cc.collect(self.tasks[:1], self.live)
        self.assertEqual(len(result['documents'][0]['text']), 120000)
        self.assertEqual(result['metrics']['fetched'], 4)
        self.assertTrue(all(len(call.args[0]) <= 3 for call in self.fetch.call_args_list))

    def test_disabled_provider_does_not_start_discovery(self):
        self.live.enabled = False
        result = cc.collect(self.tasks[:1], self.live)
        self.assertEqual(result['errors'][0]['code'], 'configuration')
        self.live._search.assert_not_called()
        self.fetch.assert_not_called()
