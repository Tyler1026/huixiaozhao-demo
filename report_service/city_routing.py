"""A bounded discovery batch for one tier; fetched originals are the only fact inputs."""
from __future__ import annotations

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlsplit

from . import city_collect as cc, city_gaps as gaps
from .providers import _is_retrieval_timeout

# Preserve top citations while favouring primary disclosure, authority and document URLs.
_FILINGS = ('cninfo.com.cn', 'sse.com.cn', 'szse.cn', 'bse.cn', 'neeq.com.cn', 'hkexnews.hk')
_PRIMARY = 4
_RESERVE = 3


def _rank(task, rows):
    ranked = []
    for pos, item in enumerate(rows):
        url = item['url']
        if not cc._url_key(url):
            continue
        parts = urlsplit(url)
        host = parts.hostname or ''
        filing = any(host == h or host.endswith('.' + h) for h in _FILINGS)
        official = host.endswith('.gov.cn')
        pdf = parts.path.lower().endswith('.pdf')
        n = task['number']
        bonus = 0
        if n in (5, 6):
            bonus = (10 if filing else 0) + (3 if pdf else 0)
        elif n in (7, 8):
            bonus = (5 if pdf else 0) + (3 if official else 0)
        elif n in (1, 2, 3, 9, 10):
            bonus = (7 if official else 0) + (2 if pdf else 0)
        elif n == 4 and re.search(r'need|demand|require|tech', url, re.I):
            bonus = 2
        ranked.append((pos - bonus, pos, url))
    return [url for _, _, url in sorted(ranked)[:10]]


def _search(provider, task):
    start = time.monotonic()
    meta = {}
    try:
        rows, meta = provider.discover_city(task)
        urls = _rank(task, rows)
        meta['discovered'] = len(rows)
        code = '' if urls else 'no_sources'
    except Exception as exc:
        urls = []
        code = 'timeout' if _is_retrieval_timeout(exc) else 'search_failed'
        status = re.fullmatch(r'upstream (?:DeepSeek|OpenAI) search HTTP (\d{3})', str(exc))
        if status:
            meta['httpStatus'] = int(status[1])
    meta['elapsedMs'] = round((time.monotonic() - start) * 1000)
    return urls, meta, code


def _ref(url):
    return hashlib.sha256(url.encode()).hexdigest()[:24]


def collect(tasks, provider, cache, metrics, errors):
    """Do not share mutable job state with discovery threads or wait for a late response."""
    tier = tasks[0]['tier']
    assert 1 <= len(tasks) <= 3 and all(task['tier'] == tier for task in tasks)
    limit = provider.search_limits[tier] + 3
    pool = ThreadPoolExecutor(max_workers=len(tasks))
    try:
        futures = [pool.submit(_search, provider, task) for task in tasks]
        _, late = wait(futures, timeout=limit)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    metrics['queries'] += len(tasks)
    receipts = metrics.setdefault('searchReceipts', [])
    found = []
    for task, future in zip(tasks, futures):
        urls, meta, code = ([], {'elapsedMs': limit * 1000}, 'timeout') if future in late else future.result()
        if code:
            errors[task['id']] = code
            metrics['search_timeouts'] += int(code == 'timeout')
        receipt = dict(meta, id=task['id'], number=task['number'], tier=tier,
                       candidateIds=[_ref(u) for u in urls])
        receipts.append(receipt)
        found.append((task, urls, receipt))

    # Fetch the first results round-robin. Reserve budget for explicit PDF attachments
    # and for tasks whose first results were unrelated, boilerplate or unreachable.
    candidates = {}

    def enqueue(group, task, url):
        key = cc._url_key(url)
        if not key:
            return
        if key not in candidates:
            candidates[key] = group[key] = dict(url=url, hits=[], doc=None)
        if task not in candidates[key]['hits']:
            candidates[key]['hits'].append(task)

    def fetch(group, deadline):
        cc._fetch_candidates(group, provider, cache, 4, metrics, deadline)

    def matches(task):
        return [r for r in candidates.values() if task in r['hits']]

    def relevant(task):
        return any(r['doc'] and gaps.relevant(task, r['doc']) for r in matches(task))

    group = {}
    for index in range(_PRIMARY):
        for task, urls, _ in found:
            if index < len(urls):
                enqueue(group, task, urls[index])
    deadline = time.monotonic() + 41
    fetch(group, deadline - 15)
    extra = {}
    previously_missing = []
    for task, urls, _ in found:
        primary = matches(task)
        links = list(dict.fromkeys(u for r in primary for u in r.get('attachments', [])))
        for url in links[:2]:
            enqueue(extra, task, url)
        if not relevant(task):
            previously_missing.append(task)
            for url in urls[_PRIMARY:_PRIMARY + _RESERVE]:
                enqueue(extra, task, url)
    before = metrics['fetched']
    fetch(extra, deadline)
    metrics['backup_fetched'] += metrics['fetched'] - before
    metrics['backup_recovered'] += sum(relevant(t) for t in previously_missing)

    documents = []
    metrics['pdfIndex'] = {key: r['attachments'] for key, r in candidates.items()
                           if r.get('attachments') and r['doc']}
    for row in candidates.values():
        if row['doc']:
            documents.append(dict(row['doc'], hits=row['hits']))
    for task, _, receipt in found:
        rows = matches(task)
        docs = [r['doc'] for r in rows if r['doc']]
        if not docs and task['id'] not in errors:
            reasons = {r.get('error', 'no_original') for r in rows}
            errors[task['id']] = ('fetch_timeout' if 'timeout' in reasons else
                                  reasons.pop() if len(reasons) == 1 else 'no_original')
        receipt.update(readIds=[_ref(r['url']) for r in rows], documents=list(dict.fromkeys(d['id'] for d in docs)),
                       error=errors.get(task['id'], ''), relevant=relevant(task))
    return documents
