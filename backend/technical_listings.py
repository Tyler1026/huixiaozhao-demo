"""Separate, pending-only register of archived anonymous technical calls.

Read the authorized delivery after load_city_document. This is a parser for one
known public detail-page format, never a source of claims for report generation.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from report_service.city_pack_store import region_key

_LOCAL = timezone(timedelta(hours=8))
_DETAIL = re.compile(
    r'https://(?:www\.)?kczg\.org\.cn/needs/detailThe\?'
    r'(?:type=1&id=([1-9][0-9]{0,15})|id=([1-9][0-9]{0,15})&type=1)'
)
# Match one complete breadcrumb, header and body. Never join fields found on
# separate pages or in related offers, navigation or a search-result summary.
_HEADER = re.compile(
    r'^需求库\n(?:[\ue000-\uf8ff]\n)?技术需求\n(?:[\ue000-\uf8ff]\n)?'
    r'(?P<title>[^\n]{4,100})\n(?P=title)\n'
    r'发布时间[:：]\n?(?P<published_at>[0-9]{4}-[0-9]{2}-[0-9]{2})\n'
    r'截止日期[:：]\n?(?P<deadline>[0-9]{4}-[0-9]{2}-[0-9]{2})\n'
    r'价格\n[^\n]{1,32}\n地区[:：]\n'
    r'(?P<region>[\u3400-\u9fff]{2,20}[ \t]+[\u3400-\u9fff]{2,20}'
    r'(?:[ \t]+[\u3400-\u9fff]{2,20})?)\n'
    r'需求方[:：]\n(?P<masked>[\u3400-\u9fff]{0,10})[*＊]{2,}(?:公司|企业|单位)?\n'
    r'行业领域\n[^\n]{1,240}\n需求背景\n', re.M,
)
_SECTIONS = ('需解决的主要技术难题', '期望实现的主要技术目标', '提交联系方式')
_CLOSED = re.compile(r'已(?:结束|截止|撤销|关闭|过期|成交|下架|解决)|作废|撤回|停止征集|终止征集')
_SENSITIVE = re.compile(
    r'公司|集团|研究院|大学|联系人|联系电话|先生|女士|邮箱|微信|电话|需求方|'
    r'采购|招标|落户|签约|预算|报价|万元|[¥￥*＊@<>]|https?://|(?:[0-9][ -]?){8,}'
)


def _listing_id(url):
    match = _DETAIL.fullmatch(url) if isinstance(url, str) else None
    return (match[1] or match[2]) if match else None


def _task(text, heading, topic):
    # Industry tags and general background alone cannot establish relevance.
    body, goals, end = [text.index('\n' + field + '\n') for field in _SECTIONS]
    if not heading.end() < body < goals < end:
        return
    term = re.sub(r'(?:产业链)?(?:补链|强链|延链)$', '', topic.strip())
    if len(term) < 3:
        return
    spans = {key: list(heading.span(key)) for key in ('title', 'region', 'published_at', 'deadline')}
    if term not in heading['title'] and term not in text[body:end]:
        # A generic headline may name a type of partner. Require both a project
        # definition and that same component in an actual problem or objective.
        stem = re.fullmatch(r'(.{3,})(?:设备|装备|装置|系统)', term)
        if not stem:
            return
        anchor = re.compile(
            r'本项目(?:即|为|是|拟研发)' + re.escape(stem[1]) +
            r'(?:设备|装备|装置|系统)的(?P<part>[\u3400-\u9fff]{3,24}?(?:设备|装备|装置|系统))'
        ).search(text, heading.end(), body)
        if not anchor:
            return
        term = anchor['part']
        spans['project_anchor'] = list(anchor.span())
    for line in re.compile(r'^[^\n]{18,240}$', re.M).finditer(text, body, end):
        task = line[0]
        if (term not in heading['title'] and term not in task) or task.endswith(('：', ':')):
            continue
        public = heading['title'] + '\n' + task
        if _SENSITIVE.search(public) or (heading['masked'] and heading['masked'] in public):
            return
        spans['task'] = list(line.span())
        return task, spans


def _parse(row, key, area, topic, today):
    # A legacy exclusion cannot be safely distinguished from a conflict.
    if row.get('conflictRanges', row.get('excludedRanges', [])) != []:
        return
    text = row['excerpt']
    urls = row.get('urls', [row['url']])
    if (row['retrieval'] not in ('fetched', 'reviewed_public_original', 'openai_discovery_original',
                                 'official_original')
            or row['id'] != hashlib.sha256(text.encode()).hexdigest()
            or not isinstance(urls, list) or not urls or any(_listing_id(url) != key for url in urls)
            or _CLOSED.search(text)
            or any(text.count(label) != 1 for label in
                   ('需求库', '发布时间', '截止日期', '需求方', '需求背景', *_SECTIONS))
            or any('\n' + field + '\n' not in text for field in _SECTIONS)):
        return
    header = _HEADER.search(text)
    if not header or text.split('\n', 1)[0] != header['title'] + '_科创中国':
        return
    if row.get('title') != text.split('\n', 1)[0] or row.get('published') != header['published_at']:
        return
    try:
        published, deadline = (date.fromisoformat(header[k]) for k in ('published_at', 'deadline'))
        if not published <= today <= deadline or region_key(*header['region'].split()[:2]) != area:
            return
        if row.get('retrieved_at'):
            fetched = datetime.fromisoformat(row['retrieved_at']).astimezone(_LOCAL).date()
            if not published <= fetched <= today:
                return
    except (TypeError, ValueError):
        return
    result = _task(text, header, topic)
    if result:
        task, spans = result
        return dict(id='kczg-' + key, status='pending_verification', source='科创中国',
                    title=header['title'], region=' '.join(header['region'].split()), task=task,
                    url=row['url'], published_at=header['published_at'], deadline=header['deadline'],
                    document_id=row['id'], spans=spans)


def technical_listings(document, city, topic, *, as_of=None):
    """Return traceable, unverified tasks only. Do not infer a buyer or project."""
    if (document.get('version') != 'city-pack-v1' or document.get('synthetic') is not False
            or not isinstance(topic, str)):
        return []
    try:
        area = region_key(document['province'], city)
        if area != region_key(document['province'], document['city']):
            return []
        rows = document['stages']['public_originals']['evidence']
        today = as_of or datetime.now(_LOCAL).date()
        if isinstance(today, str):
            today = date.fromisoformat(today)
        if isinstance(today, datetime):
            today = today.astimezone(_LOCAL).date() if today.tzinfo else today.date()
    except (KeyError, TypeError, ValueError):
        return []
    by_id = {}
    for row in rows:
        key = _listing_id(row['url'])
        if key:
            by_id.setdefault(key, []).append(row)
    # Multiple snapshots for one ID may disagree. Never take a convenient copy.
    return [item for key, versions in sorted(by_id.items()) if len(versions) == 1
            if (item := _parse(versions[0], key, area, topic, today))]
