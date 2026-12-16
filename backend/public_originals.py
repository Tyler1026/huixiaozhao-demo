"""Bounded credential-free public HTML source reader for company discovery."""
import ipaddress
import socket
import re
import time
from io import BytesIO
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlsplit
from report_service.providers import _is_retrieval_timeout, validate_https_url
from report_service.openai_auxiliary import _OriginalText


def _public_destination(url):
    validate_https_url(url)
    parsed = urlsplit(url)
    if parsed.port not in (None,443):
        raise ValueError('unexpected_port')
    addresses = socket.getaddrinfo(parsed.hostname,443,type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(r[4][0]).is_global for r in addresses):
        raise ValueError('non_public_destination')


def fetch_public_originals(urls, *, deadline=None, timed_out=None):
    """Return fetched originals in discovery order, optionally by a monotonic deadline."""
    def timeout():
        if deadline is None:
            return 8
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        return min(8, remaining)

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            timeout()
            _public_destination(newurl)
            if deadline is not None:
                req.timeout = timeout()
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    def fetch(url):
        try:
            timeout()
            _public_destination(url)
            req=urllib.request.Request(url,headers={'User-Agent':'HuixiaozhaoSourceReader/1.0'})
            with urllib.request.build_opener(Redirect()).open(req,timeout=timeout()) as response:
                timeout()
                media=response.headers.get_content_type()
                if media not in ('text/html','text/plain','application/pdf'):
                    return None
                maximum=4_000_000 if media=='application/pdf' else 1_000_000
                raw=response.read(maximum+1)
                timeout()
                if len(raw)>maximum:
                    return None
                charset=response.headers.get_content_charset()
                if not charset:
                    meta=re.search(br'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)',raw[:16000],re.I)
                    charset=meta.group(1).decode('ascii') if meta else 'utf-8'
                if charset.lower() in ('gb2312','gbk'):
                    charset='gb18030'
                text=raw.decode(charset,errors='replace') if media!='application/pdf' else ''
            if media=='application/pdf':
                import pdfplumber
                with pdfplumber.open(BytesIO(raw)) as document:
                    if len(document.pages)>200:return None
                    pages=[];size=0
                    for page in document.pages[:20]:
                        timeout()
                        value=page.extract_text() or ''
                        pages.append(value);size+=len(value)
                        if size>=120000:break
                original='\n'.join(pages)[:120000]
                title='公开 PDF 原文（最多前20页）'
            else:
                parser=_OriginalText();parser.feed(text)
                original='\n'.join(p.strip() for p in ''.join(parser.parts).splitlines() if p.strip())[:120000]
                title=''.join(parser.title_parts).strip()
            timeout()
            if len(original)>=40:
                return {'url':url,'title':title or url,'text':original,'retrieval_provider':'public_original',
                        'extraction_scope':'first_20_pages' if media=='application/pdf' else 'bounded_text'}
        except Exception as error:
            if timed_out is not None and _is_retrieval_timeout(error):
                timed_out.set()
        return None
    ordered = list(dict.fromkeys(urls))[:16]
    if deadline is None:
        with ThreadPoolExecutor(max_workers=4) as executor:
            return [row for row in executor.map(fetch, ordered) if row]
    # One slow site must not hide already verified originals. A context manager
    # would join workers on exit even after the shared search deadline.
    executor = ThreadPoolExecutor(max_workers=4)
    try:
        futures = [executor.submit(fetch, url) for url in ordered]
        done, pending = wait(futures, timeout=max(0, deadline - time.monotonic()))
        if pending and timed_out is not None:
            timed_out.set()
        return [row for task in futures if task in done and (row := task.result())]
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
