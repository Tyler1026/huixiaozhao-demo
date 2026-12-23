"""Offline regressions for the city reader; ordinary clients keep their bounds."""
from __future__ import annotations

import importlib.util
import ssl
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from backend import public_originals as public
from report_service import city_collect as city
from tests.test_public_originals import Response


ROOT = 'https://archive.example.gov.cn/'
TEXT = '公开研究资料中披露的产业指标及对应年度、生产基地、现有产品和实际交付情况。' * 3


def _pdf(count):
    """Plain PDF fixture with a decimal offset four points below the unit."""
    page_ids = [4 + 2 * n for n in range(count)]
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        ('<< /Type /Pages /Kids [' + ' '.join(f'{i} 0 R' for i in page_ids) +
         f'] /Count {count} >>').encode(),
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    for n, page_id in enumerate(page_ids, 1):
        stream = (f'BT /F1 12 Tf 20 260 Td (Public record page {n} annual production.) Tj ET\n'
                  'BT /F1 12 Tf 20 225 Td (Proportion) Tj ET\n'
                  'BT /F1 12 Tf 118 225 Td (% of total.) Tj ET\n'
                  'BT /F1 12 Tf 85 221 Td (86.9) Tj ET').encode()
        objects.append(('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 300] '
                        '/Resources << /Font << /F1 3 0 R >> >> '
                        f'/Contents {page_id + 1} 0 R >>').encode())
        objects.append(f'<< /Length {len(stream)} >>\nstream\n'.encode() +
                       stream + b'\nendstream')
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f'{number} 0 obj\n'.encode() + body + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode())
    for offset in offsets:
        pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(pdf)


class CitySources(unittest.TestCase):
    def setUp(self):
        self.tasks = city.plan('离线省', '样例市')[:3]
        self.provider = SimpleNamespace(enabled=True, search_provider='brave', _search=self.search)
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError('unexpected DNS')))
        self.enterContext(patch.object(public, '_public_destination'))
        self.opener = self.enterContext(patch('urllib.request.build_opener')).return_value

    def search(self, query, count):
        n = next(i for i, task in enumerate(self.tasks) if task['query'] == query)
        return {'results': [{'url': ROOT + str(n)}]}

    def openai(self, by_task, limit=10):
        def discover(query, request, *, max_sources, company_mode):
            index = next(i for i, task in enumerate(self.tasks) if task['query'] == query)
            return by_task[index][:max_sources]
        self.provider._openai_search_first = True
        self.provider._request = Mock()
        self.provider.discovery_limit = limit
        self.provider._auxiliary = SimpleNamespace(discover=Mock(side_effect=discover))
        return self.provider._auxiliary.discover

    def test_certificate_failure_does_not_trigger_an_unverified_connection(self):
        from urllib.error import URLError
        self.opener.open.side_effect = URLError(ssl.SSLCertVerificationError('certificate failure'))
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(1, self.opener.open.call_count)
        self.assertEqual([], result['documents'])
        self.assertEqual('tls_certificate', result['errors'][0]['code'])
        self.assertEqual(1, result['metrics']['fetch_tls_certificate'])
        self.assertEqual(0, result['metrics']['fetch_timeouts'])

    def test_more_sources_use_distinct_hosts_and_preserve_article_parameters(self):
        url = ROOT + 'report?id=a%2Fb&id=x'
        records = [url + '&utm_source=openai', url, ROOT + 'other', url + '&UTM_MEDIUM=search',
                   'https://b.example/b', 'https://c.example/c', 'https://d.example/d', ROOT + 'last']
        discover = self.openai([records])
        self.opener.open.return_value = Response(TEXT.encode())
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(discover.call_count, 1)
        self.assertEqual(discover.call_args.kwargs['max_sources'], 10)
        self.assertEqual(result['documents'][0]['urls'], [url] + records[4:7])
        self.assertEqual(result['metrics']['fetched'], 4)
        self.assertEqual(result['metrics']['backup_fetched'], 0)

    def test_single_task_falls_back_after_four_404s_and_stops_at_first_original(self):
        records = [ROOT + str(i) for i in range(10)]
        discover = self.openai([records])
        def respond(req, **_):
            if req.full_url == records[5]:
                return Response(TEXT.encode())
            code = 410 if req.full_url == records[4] else 404
            raise HTTPError(req.full_url, code, 'offline', None, None)
        self.opener.open.side_effect = respond
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(discover.call_count, 1)
        self.assertEqual(result['documents'][0]['url'], records[5])
        self.assertEqual(result['errors'], [])
        metrics = result['metrics']
        self.assertEqual((metrics['fetch_http_404'], metrics['fetch_http_410']), (4, 1))
        self.assertEqual((metrics['backup_fetched'], metrics['backup_recovered']), (2, 1))
        self.assertEqual(metrics['fetch_timeouts'], 0)
        self.assertEqual(self.opener.open.call_count, 6)

    def test_three_tasks_share_backups_only_when_all_their_primary_links_fail(self):
        records = [[ROOT + str(task) + '/' + str(i) for i in range(10)] for task in range(3)]
        records[1][4] = records[2][4] = ROOT + 'shared'
        discover = self.openai(records)
        def respond(req, **_):
            if req.full_url in (records[0][0], ROOT + 'shared'):
                return Response((TEXT + req.full_url).encode())
            raise HTTPError(req.full_url, 404, 'offline', None, None)
        self.opener.open.side_effect = respond
        result = city.collect(self.tasks, self.provider)
        self.assertEqual(discover.call_count, 3)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['documents'][1]['hits'], self.tasks[1:])
        self.assertEqual(result['metrics']['backup_recovered'], 2)
        self.assertEqual(result['metrics']['backup_fetched'], 1)
        self.assertEqual(self.opener.open.call_count, 13)

    def test_reserve_count_and_total_time_are_bounded_even_when_all_links_are_gone(self):
        records = [[ROOT + str(task) + '/' + str(i) for i in range(20)] for task in range(3)]
        discover = self.openai(records, limit=1000)
        now, calls = [0.], []
        def fetch(urls, *, deadline, timed_out):
            calls.extend(urls)
            now[0] = deadline
            return [{'url':url, 'error':'http_410'} for url in urls]
        with patch.object(city, 'time', SimpleNamespace(monotonic=lambda:now[0])), \
                patch.object(city, 'fetch_public_originals', side_effect=fetch):
            result = city.collect(self.tasks, self.provider)
        self.assertEqual(discover.call_count, 3)
        self.assertEqual(discover.call_args.kwargs['max_sources'], 10)
        self.assertEqual(len(calls), 21)
        self.assertEqual(now[0], city._FETCH_SECONDS)
        self.assertEqual(result['metrics']['fetch_http_410'], 21)
        self.assertEqual(result['metrics']['backup_fetched'], 9)
        self.assertEqual(result['metrics']['backup_recovered'], 0)
        self.assertEqual(result['errors'], [{'id':task['id'], 'code':'http_410'} for task in self.tasks])

    def test_other_providers_do_not_request_reserves(self):
        discover = self.openai([[ROOT + str(i) for i in range(10)]], limit=Mock())
        self.opener.open.side_effect = ValueError('offline')
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(discover.call_args.kwargs['max_sources'], 4)
        self.assertEqual(result['metrics']['fetched'], 4)
        self.assertEqual(result['metrics']['backup_fetched'], 0)

    def test_search_budget_is_opt_in_numeric_and_capped(self):
        self.opener.open.return_value = Response(TEXT.encode())
        for value, expected in [(None, 40), (Mock(), 40), ('80', 40), (True, 40),
                                (-1, 40), (float('nan'), 40), (69.5, 69.5), (80, 80), (200, 80)]:
            self.provider.search_deadline_seconds = value
            with self.subTest(value=value), patch.object(city, 'wait', wraps=city.wait) as wait:
                result = city.collect(self.tasks[:1], self.provider)
                self.assertEqual(wait.call_args.kwargs['timeout'], expected)
                self.assertEqual(result['errors'], [])

    def test_discovery_timeout_count_is_separate_from_fetch(self):
        self.provider._search = Mock(side_effect=TimeoutError())
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(result['metrics']['search_timeouts'], 1)
        self.assertEqual(result['metrics']['fetch_timeouts'], 0)
        self.opener.open.assert_not_called()

    def test_one_url_timing_out_does_not_mask_another_url_rejected_for_missing_text(self):
        def respond(req, **_):
            if req.full_url == ROOT + '0':
                raise TimeoutError()
            return Response(b'too short' if req.full_url == ROOT + '1' else TEXT.encode())
        self.opener.open.side_effect = respond
        result = city.collect(self.tasks, self.provider)
        self.assertEqual({r['id']:r['code'] for r in result['errors']},
                         {self.tasks[0]['id']:'timeout', self.tasks[1]['id']:'no_original'})
        self.assertEqual([d['url'] for d in result['documents']], [ROOT + '2'])
        self.assertEqual(result['metrics']['fetch_timeouts'], 1)
        self.assertEqual(result['metrics']['search_timeouts'], 0)

    def test_timeout_wait_marks_only_outstanding_downloads(self):
        release = threading.Event()
        def respond(req, **_):
            if req.full_url == ROOT + '0':
                release.wait(1)
            return Response(b'too short')
        self.opener.open.side_effect = respond
        try:
            rows = city.fetch_public_originals([ROOT+'0', ROOT+'1'], deadline=time.monotonic()+.15)
            self.assertEqual(rows, [{'url':ROOT+'0', 'error':'timeout'}])
        finally:
            release.set()

    def test_every_rank_gets_a_chance_under_one_bounded_deadline(self):
        def discover(query, count):
            url = self.search(query, count)['results'][0]['url']
            return {'results':[{'url':url + '/' + str(rank)} for rank in range(count)]}
        self.provider._search = discover
        now, calls = [5.], []
        def fetch(urls, *, deadline, timed_out):
            calls.append((urls, deadline - now[0]))
            if len(calls) < 4:
                now[0] = deadline
                return [{'url':url, 'error':'timeout'} for url in urls]
            return [{'url':url, 'text':TEXT} for url in urls]
        with patch.object(city, 'time', SimpleNamespace(monotonic=lambda:now[0])), \
                patch.object(city, 'fetch_public_originals', side_effect=fetch):
            result = city.collect(self.tasks, self.provider)
        self.assertEqual(len(calls), 4)
        for rank, (urls, budget) in enumerate(calls):
            self.assertEqual(urls, [ROOT + str(i) + '/' + str(rank) for i in range(3)])
            self.assertAlmostEqual(budget, city._FETCH_SECONDS/4)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['metrics']['fetched'], 12)
        self.assertEqual(result['metrics']['fetch_timeouts'], 9)
        self.assertEqual(len(result['documents'][0]['hits']), 3)

    def test_abstract_landing_page_is_not_evidence_or_cacheable(self):
        teaser = '年度统计公报\n[摘要] ' + TEXT + '\n>>阅读全文'
        self.opener.open.return_value = Response(teaser.encode())
        result = city.collect(self.tasks[:1], self.provider)
        self.assertEqual(result['documents'], [])
        self.assertEqual(result['metrics']['placeholder_rejected'], 1)
        self.assertEqual(result['errors'][0]['code'], 'no_original')
        self.assertIsNone(city._document(dict(url=ROOT, text=teaser), 'exa_fulltext'))
        self.assertIsNotNone(city._document(dict(url=ROOT, text='年度报告摘要\n'+TEXT), 'fetched'))
        self.assertTrue(city.is_placeholder('导航模板 {{item.name}}\n' * 7))
        self.assertFalse(city.is_placeholder('公告 {{item.name}}\n' + TEXT))

    def test_distinct_tables_and_repeated_rows_do_not_run_together(self):
        html = ('<title>年报正文</title><nav><table><tr><td>忽略菜单</td></tr></table></nav>'
                '<table><caption>主要产品的产能情况</caption><tr><th>产品</th><th>设计产能</th></tr>'
                '<tr><td>工业材料</td><td>3万吨</td></tr></table>'
                '<table><caption>主要园区产品种类</caption><tr><td>样例产业园</td><td>工业材料</td></tr></table>')
        self.opener.open.return_value = Response(html.encode())
        doc, = city.collect(self.tasks[:1], self.provider)['documents']
        self.assertEqual(doc['text'].splitlines(), ['年报正文', '主要产品的产能情况', '产品 设计产能',
                                                   '工业材料 3万吨', '主要园区产品种类', '样例产业园 工业材料'])

    @unittest.skipUnless(importlib.util.find_spec('pdfplumber'), 'needs application PDF reader')
    def test_real_long_pdf_keeps_later_pages_but_honours_city_page_cap_and_scope(self):
        self.opener.open.return_value = Response(_pdf(227), 'application/pdf')
        result = city.collect(self.tasks[:1], self.provider)
        doc, = result['documents']
        self.assertIn('page 60 annual', doc['text'])
        self.assertNotIn('page 61 annual', doc['text'])
        self.assertRegex(doc['text'], r'Proportion\s*86\.9\s*% of total')
        self.assertEqual(doc['scope'], 'pdf_pages_1_60_of_227')
        self.assertEqual(doc['text'].count('\f'), 59)
        self.assertIn('60 页', doc['title'])
        repeated = city.collect(self.tasks[:1], self.provider, cache={doc['url']:doc})
        self.assertEqual(repeated['metrics']['cache_hits'], 1)
        self.assertEqual(repeated['documents'][0]['scope'], doc['scope'])
        self.assertEqual(public.fetch_public_originals([doc['url']]), [])

    def test_pdf_does_not_rearrange_ambiguous_lines_or_unbounded_inputs(self):
        page = Mock()
        page.extract_text.side_effect = ['row A\n32.1\nrow B unit', 'row A\nrow B 32.1 unit']
        self.assertEqual(public._city_page_text(page), 'row A\n32.1\nrow B unit')
        page.extract_text.side_effect = ['规划面积1平方米\n32.1', '规划面积132.1平方米']
        self.assertEqual(public._city_page_text(page), '规划面积1平方米\n32.1')
        self.assertIsNone(public._city_pdf([page]*321, None))
        page.extract_text.side_effect = None
        page.extract_text.return_value = 'a' * 120001
        body, title, scope = public._city_pdf([page]*2, None)
        self.assertEqual(len(body), 120000)
        self.assertIn('部分截取', title)
        self.assertEqual(scope, 'pdf_pages_1_1_of_2_truncated')
        page.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
