"""Credential-free bounded originals for OpenAI-selected research, offline only."""
import sys
import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from backend.public_originals import _public_destination, fetch_public_originals


class Response:
    def __init__(self, body, media='text/html'):
        self.body=body
        self.headers=SimpleNamespace(get_content_type=lambda:media, get_content_charset=lambda:'utf-8')
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,limit):return self.body[:limit]


class PublicOriginalTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('pdfplumber'),'PDF extraction dependency unavailable')
    def test_actual_pdf_parser_reads_the_original_bytes(self):
        stream=b'BT /F1 12 Tf 20 260 Td (OFFLINE original statistics: annual output is 42.1 billion.) Tj ET'
        objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                 b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 300] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
                 b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream',
                 b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
        body=b'%PDF-1.4\n';offsets=[0]
        for number,obj in enumerate(objects,1):
            offsets.append(len(body));body+=str(number).encode()+b' 0 obj\n'+obj+b'\nendobj\n'
        start=len(body)
        body+=b'xref\n0 6\n0000000000 65535 f \n'+b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
        body+=b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+str(start).encode()+b'\n%%EOF\n'
        opener=Mock();opener.open.return_value=Response(body,'application/pdf')
        with patch('backend.public_originals._public_destination'),patch('urllib.request.build_opener',return_value=opener):
            result=fetch_public_originals(['https://statistics.gov.cn/offline.pdf'])
        self.assertIn('annual output is 42.1 billion',result[0]['text'])

    def test_company_html_is_real_original_with_title_and_no_credentials(self):
        html=('<title>测试公司产品</title><nav>忽略菜单</nav><article><p>'+'真实产品介绍与技术参数。'*8+'</p></article>').encode()
        opener=Mock();opener.open.return_value=Response(html)
        with patch('backend.public_originals._public_destination'),patch('urllib.request.build_opener',return_value=opener):
            result=fetch_public_originals(['https://company.example/product'])
        self.assertEqual(result[0]['title'],'测试公司产品')
        self.assertIn('真实产品介绍',result[0]['text'])
        self.assertNotIn('忽略菜单',result[0]['text'])
        request=opener.open.call_args.args[0]
        self.assertNotIn('Authorization',dict(request.header_items()))
        self.assertNotIn('X-api-key',dict(request.header_items()))

    def test_official_pdf_is_extracted_with_page_bound_and_labelled_scope(self):
        pages=[SimpleNamespace(extract_text=Mock(return_value='公开统计原文。'*20)) for _ in range(21)]
        document=Mock();document.__enter__=Mock(return_value=SimpleNamespace(pages=pages));document.__exit__=Mock()
        library=SimpleNamespace(open=Mock(return_value=document))
        opener=Mock();opener.open.return_value=Response(b'%PDF-offline-fixture','application/pdf')
        with patch('backend.public_originals._public_destination'),patch('urllib.request.build_opener',return_value=opener),patch.dict(sys.modules,{'pdfplumber':library}):
            result=fetch_public_originals(['https://statistics.gov.cn/report.pdf'])
        self.assertEqual(result[0]['extraction_scope'],'first_20_pages')
        self.assertIn('公开统计原文',result[0]['text'])
        self.assertEqual(sum(page.extract_text.call_count for page in pages),20)

    def test_disclosed_pdf_above_two_megabytes_is_read_but_four_megabyte_cap_still_holds(self):
        document=Mock();document.__enter__=Mock(return_value=SimpleNamespace(pages=[
            SimpleNamespace(extract_text=Mock(return_value='OFFLINE city annual statistics. '*5))]));document.__exit__=Mock()
        library=SimpleNamespace(open=Mock(return_value=document))
        for size,accepted in ((2_121_052,True),(4_000_001,False)):
            with self.subTest(size=size):
                library.open.reset_mock()
                opener=Mock();opener.open.return_value=Response(b'%PDF-'+b'x'*(size-5),'application/pdf')
                with patch('backend.public_originals._public_destination'),patch('urllib.request.build_opener',return_value=opener),patch.dict(sys.modules,{'pdfplumber':library}):
                    result=fetch_public_originals(['https://disclosure.example/report.pdf'])
                self.assertEqual(bool(result),accepted)
                self.assertEqual(library.open.call_count,int(accepted))

    def test_private_destinations_and_nonstandard_ports_are_rejected(self):
        for url in ('https://127.0.0.1/a','https://company.example:8080/a'):
            with self.assertRaises(ValueError):_public_destination(url)
        with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('10.0.0.1',443))]):
            with self.assertRaises(ValueError):_public_destination('https://company.example/a')

    def test_oversized_or_unsupported_responses_never_become_evidence(self):
        for response in (Response(b'x'*1_000_001),Response(b'executable','application/octet-stream')):
            opener=Mock();opener.open.return_value=response
            with patch('backend.public_originals._public_destination'),patch('urllib.request.build_opener',return_value=opener):
                self.assertEqual(fetch_public_originals(['https://company.example/a']),[])
