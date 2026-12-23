"""Public city research. Discovery identifies URLs, never facts or customers."""
from __future__ import annotations

import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from functools import partial
from urllib.parse import urlsplit

from backend import public_originals
from backend.source_article import source_publication_date
from .full_contract import canonical_url
from .providers import _is_retrieval_timeout, validate_https_url

_SEARCH_SECONDS = 40
_FETCH_SECONDS = 25
_RESULTS = 4
_RESERVES = 3
_DISCOVERY_CAP = 10
_CACHE_SECONDS = 3600
_MAX_CHARS = 120_000
_RETRIEVALS = {'fetched', 'openai_discovery_original', 'exa_fulltext'}
fetch_public_originals = partial(public_originals.fetch_public_originals, city=True)
_PLAN = (
    ('government', '城市基础', '统计局 最新国民经济和社会发展统计公报 地区生产总值 规上工业 固定资产投资 财政收入 site:gov.cn'),
    ('government', '城市基础', '统计年鉴 常住人口 人才 就业 交通货运 物流枢纽 官方数据 site:gov.cn'),
    ('industry', '产业基础', '制造业重点产业集群 主导产业 细分行业 产业规模 代表性产品 行业协会 调研报告'),
    ('industry', '产业基础', '本地产业链 上游原材料 关键零部件 配套供应商 下游客户 应用场景 供需对接清单'),
    ('company', '存量企业', '本市生产基地 工厂地址 主营产品 产能利用率 销量 上市公司 年度报告 原文'),
    ('company', '存量企业', '本地制造企业 主要产品 原材料采购 客户认证 批量交付 招股说明书 公告原文'),
    ('government', '空间载体', '开发区 工业园区 控制性详细规划 工业用地 供电 供水 排污 总量指标 site:gov.cn'),
    ('company', '空间载体', '企业建设项目 环境影响报告书 竣工环保验收 厂址 生产线 产品方案 主要原辅材料'),
    ('government', '政策规划', '产业发展专项规划 重点产业链 产业布局 重点项目 政府工作报告 site:gov.cn'),
    ('government', '政策规划', '现行制造业扶持政策 实施细则 适用范围 补助标准 申报条件 有效期 site:gov.cn'),
    ('industry', '区域竞争', '区域产业比较研究 与周边城市 主导产业集群 同类产业园 产业配套区位差异'),
    ('industry', '区域竞争', '周边地区 产业协同 跨区供应链 物流成本 产业转移 承接条件 比较研究 原文'),
)


def _digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def plan(province, city):
    """Stable task identities, independent of accounts, uploads and prior reports."""
    if not all(isinstance(s, str) and re.fullmatch(r'[\w·（）()-]{1,64}', s.strip())
               for s in (province, city)):
        raise ValueError('invalid region')
    tasks = []
    for channel, topic, terms in _PLAN:
        query = f'{province.strip()} {city.strip()} {terms}'
        tasks.append(dict(id='cc_' + _digest(query)[:20], channel=channel, topic=topic, query=query))
    return tasks


def _url_key(url):
    """Preserve article IDs in query strings, even if citations strip them."""
    try:
        validate_https_url(url)
        parsed = urlsplit(url)
        if (len(url) > 4096 or re.search(r'[\s\\]', url) or parsed.port not in (None, 443)
                or not parsed.hostname or '.' not in parsed.hostname):
            return ''
        return canonical_url(url) + ('?' + parsed.query if parsed.query else '')
    except (TypeError, ValueError):
        return ''


def is_placeholder(text):
    """Exclude teaser mirrors and unrendered directories, not filed report summaries."""
    if not isinstance(text, str):
        return False
    if (re.search(r'(?:\[摘要\]|【摘要】|内容摘要|摘要\s*[:：]|\babstract\b)', text[:2000], re.I)
            and re.search(r'(?:阅读|查看|下载)全文|read full (?:text|article)', text, re.I)):
        return True
    if text.count('{{') >= 5:
        fields = re.findall(r'\{\{[^{}\n]{1,200}\}\}', text)
        return len(fields) >= 5 and sum(map(len, fields)) >= len(text) / 10
    return False


def _body(row):
    # The legacy search normalizer folds snippets and full text together.
    # Work on the original transport response and never upgrade a snippet.
    text = row.get('text')
    if (not isinstance(text, str) or len(text.strip()) < 40
            or re.search(r'[\x00\ud800-\udfff]', text)):
        return ''
    if any(text.strip() == str(row.get(k, '')).strip() for k in ('description', 'snippet', 'summary')):
        return ''
    if re.match(r'\s*(?:access denied|403 forbidden|404 not found|请完成安全验证|验证码验证)', text, re.I):
        return ''
    if is_placeholder(text):
        return ''
    return text[:_MAX_CHARS]


def _document(row, retrieval):
    text = _body(row)
    if not text or not _url_key(row.get('url')):
        return None
    title = row.get('title')
    published = row.get('publishedDate') or row.get('published') or row.get('date')
    scope = row.get('extraction_scope')
    if retrieval == 'exa_fulltext':
        scope = 'exa_text'
    elif not isinstance(scope, str) or not re.fullmatch(
            r'first_20_pages|pdf_pages_1_\d{1,2}_of_\d{1,3}(?:_truncated)?', scope):
        scope = 'bounded_text'
    return dict(id=_digest(text), url=row['url'], urls=[row['url']], text=text,
                title=title[:500] if isinstance(title, str) and title.strip() else row['url'],
                published=source_publication_date(text, published),
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                retrieval=retrieval, scope=scope, hits=[])


def _region(task):
    parts = task.get('query', '').split(maxsplit=2) if isinstance(task, dict) else []
    return parts[:2] if len(parts) == 3 else None


def _cached(cache, url, task):
    key = _url_key(url)
    doc = cache.get(key) or cache.get(canonical_url(url))
    if not isinstance(doc, dict) or doc.get('retrieval') not in _RETRIEVALS:
        return None
    region = _region(task)
    if not region or not doc.get('hits') or any(_region(hit) != region for hit in doc['hits']):
        return None
    if not any(_url_key(u) == key for u in doc.get('urls', [doc.get('url')])):
        return None
    try:
        stamp = datetime.fromisoformat(doc['retrieved_at'].replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - stamp).total_seconds()
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if not 0 <= age <= _CACHE_SECONDS:
        return None
    original = _document(dict(doc, extraction_scope=doc.get('scope')), doc['retrieval'])
    if not original or original['id'] != doc.get('id'):
        return None
    # Do not bring historical task IDs, operator metadata or customer fields
    # into this version. A cache hit does not advance the retrieval time.
    original.update(retrieved_at=doc['retrieved_at'], urls=list(dict.fromkeys([doc['url'], url])))
    return original


def merge_documents(documents):
    """Deduplicate the exact archived body, retaining all search hits and URLs."""
    merged = {}
    for doc in documents:
        key = doc['id']
        if key not in merged:
            merged[key] = dict(doc, urls=[], hits=[])
        entry = merged[key]
        if entry['text'] != doc['text']:
            raise ValueError('conflicting city document identity')
        for url in [doc['url'], *doc.get('urls', [])]:
            if url not in entry['urls']:
                entry['urls'].append(url)
        for task in doc['hits']:
            if task not in entry['hits']:
                entry['hits'].append(dict(task))
    return list(merged.values())


def _ranked_sources(urls):
    """Prefer distinct hosts, preserving discovery order within each round."""
    seen, counts, ranked = set(), {}, []
    for url in urls:
        if not _url_key(url):
            continue
        parsed = urlsplit(url)
        # Preserve article IDs, repeated parameters and their original encoding.
        query = '&'.join(p for p in parsed.query.split('&') if not p.lower().startswith('utm_'))
        clean = parsed._replace(query=query).geturl()
        key = _url_key(clean)
        if not key or key in seen:
            continue
        seen.add(key)
        host = parsed.hostname.removeprefix('www.')
        rank = counts.get(host, 0)
        ranked.append((rank, clean))
        counts[host] = rank + 1
    return [{'url': url} for _, url in sorted(ranked, key=lambda item: item[0])]


def _discover(provider, query):
    if getattr(provider, '_openai_search_first', False):
        # The provider's company_mode searches nationwide. For city research
        # keep the locality-bound prompt and fetch unique URLs after discovery.
        limit = getattr(provider, 'discovery_limit', None)
        limit = min(_DISCOVERY_CAP, max(_RESULTS, limit)) if type(limit) is int else _RESULTS
        urls = provider._auxiliary.discover(query, provider._request, max_sources=limit,
                                            company_mode=False)
        if limit > _RESULTS:
            return _ranked_sources(urls[:limit])
        return [{'url': u} for u in urls[:_RESULTS]]
    payload = provider._search(query, _RESULTS)
    web = payload.get('web')
    rows = (web if isinstance(web, dict) else payload).get('results')
    return rows[:_RESULTS] if isinstance(rows, list) else []


def _inline_original(provider, row):
    # Only Exa's actual text response or a known credential-free original
    # reader may bypass the public fetch. Brave result text is discovery only.
    transport = row.get('retrieval_provider')
    if getattr(provider, 'search_provider', None) != 'exa':
        return None
    if transport == 'openai_discovery_government_original':
        return _document(row, 'fetched')
    if (transport in (None, 'openai_discovery_exa_original')
            and row.get('retrieval') in (None, 'exa_fulltext')):
        return _document(row, 'exa_fulltext')
    return None


def _batch(tasks, provider, cache, workers, pool, metrics, errors):
    futures = [pool.submit(_discover, provider, task['query']) for task in tasks]
    metrics['queries'] += len(futures)
    budget = getattr(provider, 'search_deadline_seconds', None)
    if type(budget) not in (int, float) or not budget > 0:
        budget = _SEARCH_SECONDS
    _, late = wait(futures, timeout=min(80, budget))
    for future in late:
        future.cancel()
    candidates = {}
    # Round robin keeps a slow site in the first task from consuming the
    # entire fetch budget. Keep discovery order regardless of completion time.
    results = []
    for task, future in zip(tasks, futures):
        try:
            if future in late:
                raise TimeoutError()
            rows = future.result()
            if not rows:
                errors[task['id']] = 'no_sources'
            results.append((task, rows))
        except Exception as error:
            errors[task['id']] = 'timeout' if _is_retrieval_timeout(error) else 'search_failed'
            if errors[task['id']] == 'timeout':
                metrics['search_timeouts'] += 1
    for rank in range(_RESULTS):
        for task, rows in results:
            if rank >= len(rows):
                continue
            row = rows[rank]
            url = row.get('url') if isinstance(row, dict) else None
            key = _url_key(url)
            if not key:
                metrics['rejected'] += 1
                continue
            candidate = candidates.setdefault(key, {'url': url, 'hits': [], 'doc': None})
            if task not in candidate['hits']:
                candidate['hits'].append(task)
            if candidate['doc'] is None:
                candidate['doc'] = _inline_original(provider, row)

    deadline = time.monotonic() + _FETCH_SECONDS
    queues = [(task, rows[_RESULTS:]) for task, rows in results if len(rows) > _RESULTS]
    # A single deadline includes the original four and all reserve downloads.
    first_deadline = deadline - (_FETCH_SECONDS / 5 if queues else 0)
    _fetch_candidates(candidates, provider, cache, workers, metrics, first_deadline)
    if queues:
        _recover(queues, candidates, provider, cache, workers, metrics, deadline)

    documents = []
    for key, candidate in candidates.items():
        doc = candidate['doc']
        if doc is not None:
            doc['hits'] = candidate['hits']
            documents.append(doc)
            cache[key] = doc
    for task in tasks:
        matches = [c for c in candidates.values() if task in c['hits']]
        if matches and not any(c['doc'] for c in matches):
            reasons = {c.get('error', 'no_original') for c in matches}
            errors[task['id']] = ('timeout' if 'timeout' in reasons else
                                  reasons.pop() if len(reasons) == 1 else 'no_original')
        elif not matches:
            errors.setdefault(task['id'], 'no_original')
    return documents


def _recover(queues, candidates, provider, cache, workers, metrics, deadline):
    """Try one extra URL per unserved task per round, never query the model again."""
    def missing(task):
        return not any(c['doc'] and task in c['hits'] for c in candidates.values())

    eligible = [(task, rows) for task, rows in queues if missing(task)]
    before = metrics['fetched']
    for turn in range(_RESERVES):
        active = [(task, rows) for task, rows in eligible if rows and missing(task)]
        now = time.monotonic()
        if not active or now >= deadline:
            break
        rounds_left = min(_RESERVES - turn, max(len(rows) for _, rows in active))
        fresh = {}
        for task, rows in active:
            while rows:
                url = rows.pop(0)['url']
                key = _url_key(url)
                if key not in candidates:
                    fresh[key] = candidates[key] = {'url': url, 'hits': [], 'doc': None}
                elif key not in fresh and not candidates[key]['doc']:
                    # A failed URL from another task is not a new chance.
                    continue
                candidates[key]['hits'].append(task)
                break
        _fetch_candidates(fresh, provider, cache, workers, metrics, now + (deadline - now) / rounds_left)
    metrics['backup_fetched'] += metrics['fetched'] - before
    metrics['backup_recovered'] += sum(not missing(task) for task, _ in eligible)


def _fetch_candidates(candidates, provider, cache, workers, metrics, deadline):
    pending = []
    for key, candidate in candidates.items():
        if candidate['doc'] is not None:
            continue
        cached = _cached(cache, candidate['url'], candidate['hits'][0])
        if cached:
            candidate['doc'] = cached
            # The read cache keeps attachment pointers outside the public
            # document. A failed PDF read must not be hidden by a cached page.
            if 'tier' in candidate['hits'][0]:
                candidate['attachments'] = cache.get(('pdf', key), [])
            metrics['cache_hits'] += 1
        else:
            pending.append(key)
    metrics['urls'] += len(candidates)
    retrieval = 'openai_discovery_original' if getattr(provider, '_openai_search_first', False) else 'fetched'
    for start in range(0, len(pending), workers):
        group = pending[start:start + workers]
        timeout = threading.Event()
        expired = set()
        rows = []
        now = time.monotonic()
        if now >= deadline:
            timeout.set()
        else:
            # Reserve a fair share for every remaining group. Fast downloads
            # donate their unused time without increasing the batch deadline.
            groups_left = (len(pending) - start + workers - 1) // workers
            group_deadline = now + (deadline - now) / groups_left
            try:
                metrics['fetched'] += len(group)
                rows = fetch_public_originals([candidates[k]['url'] for k in group],
                                              deadline=group_deadline, timed_out=timeout)
            except Exception as error:
                if _is_retrieval_timeout(error):
                    timeout.set()
        for row in rows:
            key = _url_key(row.get('url')) if isinstance(row, dict) else None
            if key in group:
                if row.get('error') == 'timeout':
                    expired.add(key)
                    continue
                if row.get('error') in ('http_404', 'http_410', 'tls_certificate'):
                    candidates[key]['error'] = row['error']
                    metrics['fetch_' + row['error']] += 1
                    continue
                source = retrieval
                if candidates[key]['hits'][0].get('tier') in ('high', 'max'):
                    source = 'fetched'
                if row.get('attachments'):
                    candidates[key]['attachments'] = row['attachments']
                candidates[key]['doc'] = _document(row, source)
                if not candidates[key]['doc'] and is_placeholder(row.get('text')):
                    metrics['placeholder_rejected'] += 1
        for key in group:
            if candidates[key]['doc'] is None:
                metrics['rejected'] += 1
                if key in expired or timeout.is_set():
                    metrics['fetch_timeouts'] += 1
                    candidates[key]['error'] = 'timeout'


def collect(tasks, provider, *, cache=None, max_workers=3):
    """Collect a bounded batch of public tasks. Cache and caller inputs stay immutable."""
    started = time.monotonic()
    routed = bool(tasks and tasks[0].get('tier') and getattr(provider, 'tiered', False))
    fields = ('id', 'channel', 'topic', 'query') + (('tier', 'number', 'parent') if routed else ())
    tasks = [{k: task[k] for k in fields if k in task} for task in tasks]
    workers = max(1, min(int(max_workers), 3))
    cache = dict(cache or {})
    errors, documents = {}, []
    metrics = dict(tasks=len(tasks), queries=0, urls=0, fetched=0, cache_hits=0, rejected=0,
                   search_timeouts=0, fetch_timeouts=0, placeholder_rejected=0,
                   fetch_http_404=0, fetch_http_410=0, fetch_tls_certificate=0,
                   backup_fetched=0, backup_recovered=0)
    live = getattr(provider, '_live', provider)
    try:
        if not getattr(live, 'enabled', False):
            raise ValueError('disabled')
        if hasattr(live, '_validate_endpoints'):
            live._validate_endpoints()
    except (AttributeError, ValueError):
        errors.update((task['id'], 'configuration') for task in tasks)
    else:
        if routed:
            from .city_routing import collect as routed_collect
            documents = routed_collect(tasks, live, cache, metrics, errors)
        else:
            documents = _ordinary(tasks, live, cache, workers, metrics, errors)
    documents = merge_documents(documents)
    metrics.update(documents=len(documents), failed=len(errors),
                   elapsed_ms=int((time.monotonic() - started) * 1000))
    return dict(documents=documents, errors=[{'id': k, 'code': v} for k, v in errors.items()], metrics=metrics)


def _ordinary(tasks, live, cache, workers, metrics, errors):
    documents = []
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        for start in range(0, len(tasks), workers):
            documents.extend(_batch(tasks[start:start + workers], live, cache, workers, pool, metrics, errors))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return documents
