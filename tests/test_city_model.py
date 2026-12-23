"""No external requests. Exercise both city requests using the real serialization path."""
import copy
import json
import os
import unittest
from unittest.mock import Mock, patch

from report_service.city_model import city_provider, CITY_MODEL, CHAT_URL
from report_service.city_collect import _discover
from report_service.city_facts import _passages, extract
from report_service.city_pack import _complete
from report_service.providers import OpenAIResearchProvider, ProviderError

ENV = dict(HXZ_PRIMARY_PROVIDER='openai', HXZ_OPENAI_AUX_ENABLED='1', HXZ_ENABLE_LIVE='1',
           OPENAI_API_KEY='fake-openai', HXZ_MODEL_KEY='fake-main', HXZ_MODEL_URL=CHAT_URL,
           HXZ_PRIMARY_MODEL='gpt-5.5', HXZ_MODEL_NAME='gpt-5.5', HXZ_OPENAI_AUX_MODEL='gpt-5.5')


class CityModelTests(unittest.TestCase):
    def test_city_worker_does_not_reconfigure_any_other_request(self):
        env = copy.deepcopy(ENV)
        city = city_provider(env)
        regular = OpenAIResearchProvider.from_env(env)
        self.assertEqual(env, ENV)
        for provider, model, effort, calls, budget, timeout in [
            (regular, 'gpt-5.5', 'low', 2, 1500, 35),
            (city, 'gpt-6.3-astra', 'medium', 3, 3200, 75)
        ]:
            self.assertEqual(model, provider.model_name)
            provider._request = Mock(return_value=(200, b'{"status":"completed","output":[]}', None))
            self.assertEqual([], _discover(provider, '浙江省 台州市 统计公报'))
            req = provider._request.call_args.args[0]
            self.assertEqual('https://api.openai.com/v1/responses', req.full_url)
            self.assertEqual(timeout, provider._request.call_args.kwargs['timeout'])
            payload = json.loads(req.data)
            self.assertEqual(model, payload['model'])
            self.assertFalse(payload['store'])
            self.assertEqual(effort, payload['reasoning']['effort'])
            self.assertEqual(calls, payload['max_tool_calls'])
            self.assertEqual(budget, payload['max_output_tokens'])
            self.assertEqual([{'type':'web_search'}], payload['tools'])

    def test_both_extraction_and_review_are_high_json_only(self):
        provider = city_provider(ENV)
        provider._request = Mock(return_value=(200, b'{"choices":[{"message":{"content":"{}"}}]}', None))
        for system in ('extract', 'review'):
            self.assertEqual('{}', _complete(provider, system, 'test'))
            req = provider._request.call_args.args[0]
            self.assertEqual(CHAT_URL, req.full_url)
            self.assertEqual('Bearer fake-openai', req.get_header('Authorization'))
            payload = json.loads(req.data)
            self.assertEqual(CITY_MODEL, payload['model'])
            self.assertEqual('high', payload['reasoning_effort'])
            self.assertFalse(payload['store'])
            self.assertEqual(12000, payload['max_completion_tokens'])
            self.assertNotIn('temperature', payload)
            self.assertEqual('json_object', payload['response_format']['type'])
            self.assertEqual(120, provider._request.call_args.kwargs['timeout'])

    def test_failure_cannot_leave_openai_or_silently_switch_model(self):
        with patch.dict(os.environ, HXZ_PRIMARY_PROVIDER='openai', DEEPSEEK_API_KEY='not-for-city'):
            provider = city_provider(ENV)
            provider._request = Mock(return_value=(429, b'{}', None))
            with self.assertRaises(ProviderError):
                _complete(provider, 'extract', 'content')
            self.assertEqual(1, provider._request.call_count)
            with self.assertRaises(ProviderError):
                provider._post_json('https://example.org', {'model':CITY_MODEL})
            self.assertEqual(1, provider._request.call_count)
        with self.assertRaises(ValueError):
            city_provider(dict(ENV, OPENAI_API_KEY=''))

    def test_long_windows_keep_exact_glossary_and_corrections_in_budget(self):
        address = '青园生产基地指位于浙江省台州市开发区新路5号'
        correction = '更正：此前所称已投产有误。'
        text = '材料。' * 9300 + address + '产量100吨。' * 4200 + correction + '材料。' * 3000
        spans = _passages(text, '台州市')
        self.assertTrue(all(s in text for s in spans))
        self.assertTrue(any(address in s for s in spans))
        self.assertTrue(any(correction in s for s in spans))
        self.assertLessEqual(sum(map(len, spans)), 18000)
        self.assertEqual([text[:9900]], _passages(text[:9900], '台州市'))

    def test_old_archive_teaser_never_reaches_model(self):
        model = Mock()
        self.assertEqual([], extract([dict(id='t', text='[摘要]产量100吨。>>阅读全文',
                                           retrieval='fetched')], '浙江省', '台州市', model))
        model.assert_not_called()
