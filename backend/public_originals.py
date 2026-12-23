"""Bounded credential-free public HTML source reader for company discovery."""
import ipaddress
import socket
import ssl
import re
import time
from io import BytesIO
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import quote, urljoin, urlsplit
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


class _CityText(_OriginalText):
    """Keep table rows distinct when reading online filings as plain text."""
    def __init__(self, page_url=None):
        super().__init__()
        self.page_url = page_url
        self.attachments = []

    def _pdf_link(self, href):
        # Discovery only. The normal reader checks DNS and every redirect at fetch time.
        if not href or len(href) > 4096 or re.search(r'[\x00-\x1f\\]', href):
            return
        try:
            link = urlsplit(urljoin(self.page_url, href.strip()))
            if (not link.path.lower().endswith('.pdf') or link.port not in (None, 443)
                    or '@' in link.netloc or not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*',
                                                               link.hostname or '')):
                return
            url = link._replace(fragment='', path=quote(link.path, safe="/%:;=&$+@!,-_.*~()"),
                                query=quote(link.query, safe="/%:;=&$+@!?,-_.*~()")).geturl()
            validate_https_url(url)
        except ValueError:
            return
        if len(url) <= 4096 and url not in self.attachments:
            self.attachments.append(url)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if not self._ignored_tag:
            if tag in ('table', 'caption', 'tr'):
                self.parts.append('\n')
            elif tag in ('td', 'th'):
                self.parts.append(' ')
            elif tag == 'a' and self.page_url and len(self.attachments) < 2:
                self._pdf_link(dict(attrs).get('href'))

    def handle_endtag(self, tag):
        if not self._ignored_tag and tag in ('title', 'table', 'caption', 'tr'):
            self.parts.append('\n')
        super().handle_endtag(tag)


def _city_page_text(page):
    """Allow a small vertical offset for inline decimals, never join table rows."""
    text = page.extract_text() or ''
    lines = text.splitlines()
    decimals = [i for i, line in enumerate(lines) if re.fullmatch(r'\s*\d+[.．]\d+\s*', line)]
    if len(decimals) != 1:
        return text
    # A different font can shift the baseline of a number. Accept the second
    # layout only when the sole change is moving that same isolated number
    # inside a neighbouring line, immediately before a compatible unit.
    alternative = (page.extract_text(y_tolerance=5) or '').splitlines()
    if len(alternative) != len(lines) - 1:
        return text
    i = decimals[0]
    number = lines[i].strip()
    for j in (i - 1, i + 1):
        if not 0 <= j < len(lines):
            continue
        new_line = alternative[min(i, j)]
        if not re.search(r'[^\s\d,.，．+−/-]\s*' + re.escape(number) +
                         r'\s*(?:平方公里|公顷|亩|平方米|万吨|万元|亿元|[%％])', new_line):
            continue
        without_number = ''.join(new_line.replace(number, '').split())
        if new_line.count(number) != 1 or without_number != ''.join(lines[j].split()):
            continue
        check = list(lines)
        check[j] = new_line
        del check[i]
        if check == alternative:
            return '\n'.join(alternative)
    return text


def _city_pdf(pages, deadline):
    # Keep a contiguous prefix so material across omitted pages cannot be
    # mistaken for a continuous quote. Release each page's layout immediately.
    if not 0 < len(pages) <= 320:
        return None
    parts = []
    size = 0
    last_seconds = 0.
    for page in pages[:60]:
        start = time.monotonic()
        if parts and deadline is not None and deadline - start < max(.2, 2 * last_seconds):
            break
        try:
            value = _city_page_text(page)
        finally:
            if hasattr(page, 'close'):
                page.close()
        last_seconds = time.monotonic() - start
        size += len(value) + bool(parts)
        parts.append(value)
        if size >= 120000:
            break
    scope = f'pdf_pages_1_{len(parts)}_of_{len(pages)}'
    title = f'公开 PDF 原文（读取前 {len(parts)} 页，共 {len(pages)} 页'
    if size > 120000:
        title += '，末页部分截取'
        scope += '_truncated'
    # Keep real page boundaries for footer recovery and same-page table checks.
    return '\f'.join(parts)[:120000], title + '）', scope


def fetch_public_originals(urls, *, deadline=None, timed_out=None, city=False):
    """Return fetched originals in discovery order, optionally by a monotonic deadline.

    The city collector opts into longer PDFs and per-URL failure records.
    Other callers only receive successful originals and a collective signal.
    """
    def failure(url):
        if city:
            return {'url': url, 'error': 'timeout'}
        if timed_out is not None:
            timed_out.set()
        return None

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
                page_url = None
                if city and media == 'text/html':
                    page_url = response.geturl() if hasattr(response, 'geturl') else url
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
            scope = 'bounded_text'
            attachments = []
            if media=='application/pdf':
                import pdfplumber
                with pdfplumber.open(BytesIO(raw)) as document:
                    if city:
                        result = _city_pdf(document.pages, deadline)
                        if result is None:
                            return None
                        original, title, scope = result
                    else:
                        if len(document.pages)>200:return None
                        pages=[];size=0
                        for page in document.pages[:20]:
                            timeout()
                            value=page.extract_text() or ''
                            pages.append(value);size+=len(value)
                            if size>=120000:break
                        original='\n'.join(pages)[:120000]
                        title='公开 PDF 原文（最多前20页）'
                        scope='first_20_pages'
            else:
                parser = _CityText(page_url) if city else _OriginalText()
                parser.feed(text)
                if city:
                    attachments = parser.attachments
                original='\n'.join(p.strip() for p in ''.join(parser.parts).splitlines() if p.strip())[:120000]
                title=''.join(parser.title_parts).strip()
            timeout()
            if len(original) < 40:
                return {'url': url, 'attachments': attachments} if attachments else None
            row = {'url': url, 'title': title or url, 'text': original, 'retrieval_provider': 'public_original',
                   'extraction_scope': scope}
            if attachments:
                row['attachments'] = attachments
            return row
        except Exception as error:
            if city and isinstance(getattr(error, 'reason', error), ssl.SSLCertVerificationError):
                return {'url': url, 'error': 'tls_certificate'}
            if city and isinstance(error, urllib.error.HTTPError) and error.code in (404, 410):
                error.close()
                return {'url': url, 'error': f'http_{error.code}'}
            if _is_retrieval_timeout(error):
                return failure(url)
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
        done, _ = wait(futures, timeout=max(0, deadline - time.monotonic()))
        rows = [task.result() if task in done else failure(url) for task, url in zip(futures, ordered)]
        return [row for row in rows if row]
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
