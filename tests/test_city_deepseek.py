"""Offline tests for the city-specific Messages transport and source boundary."""
import json
import unittest
from unittest.mock import Mock
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler

from report_service import city_deepseek as ds
from report_service.providers import ProviderError


KEY = 'test-only-deepseek'
QUERY = '示例省 示例市 本地制造企业 主要产品'


def message(content, **fields):
    data = dict(type='message', role='assistant', model='deepseek-flash', content=content, stop_reason='end_turn')
    data.update(fields)
    return 200, json.dumps(data).encode(), ds.ENDPOINT


class CityDeepSeekTests(unittest.TestCase):
    def test_both_efforts_use_server_search_and_keep_key_off_redirects(self):
        for tier in ('high', 'max'):
            send = Mock(return_value=message([]))
            sources, usage = ds.discover(QUERY, tier, KEY, send, timeout=117)
            self.assertEqual([], sources)
            self.assertEqual(tier, usage['effort'])
            self.assertEqual('end_turn', usage['reason'])
            self.assertEqual(1, send.call_count)
            req = send.call_args.args[0]
            self.assertEqual(117, send.call_args.kwargs['timeout'])
            self.assertEqual('https://api.deepseek.com/anthropic/v1/messages', req.full_url)
            self.assertEqual('POST', req.get_method())
            self.assertEqual('2023-06-01', req.get_header('Anthropic-version'))
            self.assertEqual(KEY, req.get_header('X-api-key'))
            self.assertNotIn(KEY.encode(), req.data)
            redirected = HTTPRedirectHandler().redirect_request(req, None, 302, '', {}, 'https://other.example/')
            self.assertFalse(redirected.has_header('X-api-key'))
            body = json.loads(req.data)
            self.assertEqual('deepseek-flash', body['model'])
            self.assertEqual({'type': 'enabled'}, body['thinking'])
            self.assertEqual({'effort': tier}, body['output_config'])
            self.assertEqual([{'type': 'deepseek_web_search', 'name': 'deepseek_web_search'}], body['tools'])
            self.assertEqual(5200, body['max_tokens'])
            self.assertTrue(body['messages'][0]['content'].endswith(QUERY))

    def test_truncated_generation_keeps_only_structured_public_links_and_numeric_usage(self):
        content = [
            dict(type='web_search_tool_result', content=[
                dict(type='web_search_result', url='https://source.example/detail?id=1&utm_test=xx', snippet='untrusted'),
                dict(type='web_search_result', url='https://source.example/detail?id=2'),
                dict(type='fake', url='https://bogus.example/')]),
            dict(type='web_fetch_tool_result', content=dict(type='web_fetch_result',
                 url='https://filing.example/公告.pdf#page=9', content='untrusted')),
            dict(type='web_fetch_tool_result', content=dict(type='web_fetch_tool_result_error',
                 url='https://failed.example/')),
            dict(type='text', text='https://prose.example/', citations=[
                dict(type='web_search_result_location', url='https://source.example/detail?id=2', cited_text='untrusted')])]
        usage = dict(input_tokens=201, cache_read_input_tokens=50, cache_creation_input_tokens=6, output_tokens=17,
                     server_tool_use=dict(tool_search=3, web_search_requests=2, web_fetch_requests=4), other=KEY)
        send = Mock(return_value=message(content, usage=usage, stop_reason='max_tokens'))
        urls, receipt = ds.discover(QUERY, 'max', KEY, send, timeout=119)
        self.assertEqual([{'url': 'https://source.example/detail?id=2'},
                          {'url': 'https://filing.example/%E5%85%AC%E5%91%8A.pdf'},
                          {'url': 'https://source.example/detail?id=1'}], urls)
        self.assertEqual(dict(model='deepseek-flash', effort='max', reason='max_tokens', inputTokens=257,
                              cachedTokens=50, cacheWriteTokens=6, outputTokens=17, toolCalls=3,
                              webSearchRequests=2, webFetchRequests=4), receipt)

    def test_model_prose_private_hosts_and_malformed_urls_are_not_sources(self):
        bad = [None, [], 21, 'http://source.example/', 'https://localhost/', 'https://127.0.0.1/',
               'https://[::1]/', 'https://user:pass@outside.example/', 'https://outside.example:9000/',
               'https://bad.example/\ninvalid', 'https://outside.example/?echo=' + KEY, 'https://[']
        send = Mock(return_value=message([
            dict(type='web_search_tool_result', content=[dict(type='web_search_result', url=x) for x in bad]),
            dict(type='text', text='参照 https://unverified.example/', citations=[{'url': 'https://fake.example/'}]),
            None]))
        self.assertEqual([], ds.discover(QUERY, 'high', KEY, send, timeout=120)[0])

    def test_configuration_fails_before_transport(self):
        send = Mock()
        for effort, key in [('high', None), ('max', ''), ('high', 'abc\nunsafe'), ('other', KEY)]:
            with self.assertRaisesRegex(ProviderError, 'configuration'):
                ds.discover(QUERY, effort, key, send, timeout=120)
        send.assert_not_called()

    def test_rejections_do_not_disclose_body_credentials_or_redirects(self):
        for response in [(401, KEY.encode(), ds.ENDPOINT), (429, KEY.encode(), ds.ENDPOINT),
                         (200, KEY.encode(), ds.ENDPOINT), (200, b'{}', 'https://redirect.example/' + KEY),
                         message([], model='unexpected'), message([], stop_reason='refusal')]:
            with self.subTest(status=response[0]), self.assertRaises(ProviderError) as caught:
                ds.discover(QUERY, 'high', KEY, Mock(return_value=response), timeout=120)
            self.assertNotIn(KEY, str(caught.exception))
        with self.assertRaises(ProviderError) as caught:
            ds.discover(QUERY, 'high', KEY, Mock(side_effect=OSError(KEY)), timeout=120)
        self.assertNotIn(KEY, str(caught.exception))

    def test_timeout_is_distinct_from_provider_failure(self):
        for request in (Mock(return_value=(504, b'', ds.ENDPOINT)), Mock(side_effect=URLError(TimeoutError(KEY)))):
            with self.assertRaises(TimeoutError) as caught:
                ds.discover(QUERY, 'max', KEY, request, timeout=120)
            self.assertNotIn(KEY, str(caught.exception))
