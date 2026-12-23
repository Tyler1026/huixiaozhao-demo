"""City HTML may expose candidate PDF links, never an inferred original."""
import unittest
from unittest.mock import patch

from backend import public_originals as public
from tests.test_public_originals import Response


PAGE = 'https://data.example/notice/2025/index.html'
TEXT = '这里是公开发布的研究资料，参见附件。' * 4


class CityPdfLinks(unittest.TestCase):
    def fetch(self, html, *, city=True, media='text/html', final=None):
        response = Response(html.encode(), media)
        if final:
            response.geturl = lambda: final
        with patch.object(public, '_public_destination') as destination, patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value = response
            rows = public.fetch_public_originals([PAGE], city=city)
        destination.assert_called_once_with(PAGE)
        self.assertEqual(1, build.return_value.open.call_count)
        return rows

    def test_two_distinct_files_from_final_url_without_changing_text(self):
        html = (f'<p>{TEXT}</p><a href="../one.PDF?x=1&amp;y=2#page=3">报告</a>'
                '<a href="../one.PDF?x=1&amp;y=2">重复</a><a href="/表.pdf">表</a>'
                '<a href="https://another.example/third.pdf">第三份</a>')
        row, = self.fetch(html, final='https://release.example/files/site/page')
        self.assertEqual(PAGE, row['url'])
        self.assertEqual(['https://release.example/files/one.PDF?x=1&y=2',
                          'https://release.example/%E8%A1%A8.pdf'], row.pop('attachments'))
        self.assertEqual([row], self.fetch(html, city=False))

    def test_short_pages_expose_candidates_without_creating_a_document(self):
        html = '<a href="download.pdf">附件</a>'
        self.assertEqual([dict(url=PAGE, attachments=['https://data.example/notice/2025/download.pdf'])],
                         self.fetch(html))
        self.assertEqual([], self.fetch(html, city=False))
        self.assertEqual([], self.fetch(html, media='text/plain'))

    def test_never_follow_navigation_malformed_or_untrusted_links(self):
        rejected = ['http://demo.example/one.pdf', 'https://secret@demo.example/t.pdf', 'https://[::1]/t.pdf',
                    'https://bad.example:8080/t.pdf', 'https://127.0.0.1/t.pdf', 'https://company.local/t.pdf',
                    'https://[bad/a.pdf', 'javascript:open.pdf', '/download?file=t.pdf', '/one.pdf.html',
                    'https://bad.example\\test.pdf', 'https://bad.example/a\nb.pdf']
        html = ('<nav><a href="/hidden.pdf">链接</a></nav><script>"/skip.pdf"</script>'
                + ''.join(f'<a href="{href}">x</a>' for href in rejected)
                + f'<p>{TEXT}</p>')
        row, = self.fetch(html)
        self.assertNotIn('attachments', row)
        self.assertIn(TEXT, row['text'])
