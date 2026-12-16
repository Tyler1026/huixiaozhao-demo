"""Revisit a bounded set of previously verified public filings for this report.

Do not reuse prior claims, grades or a browser-supplied URL. Re-fetch only
canonical public filing paths and require the original archived body hash.
"""
import datetime
import re
import threading
import time

from report_service.full_contract import canonical_url
from report_service.full_synthesis import _eligible_body
from .chain_document_links import document_links
from .chain_identity import identity_matches
from .public_originals import fetch_public_originals
from .topic_chain import _digest, _node_source_supports, chain_source_catalog
from .topic_research import select_source_paragraphs

_FILING = re.compile(r'https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/\d{6,16}\.pdf', re.I)


def previous_filings(report, identity):
    # A malformed legacy graph must not invalidate the current city package.
    try:
        return _selected_filings(report, identity)
    except (TypeError, AttributeError, KeyError):
        return {}


def _selected_filings(report, identity):
    topic = identity['topic']
    meta = (report.get('chainEvidenceByTopic') or {}).get(topic)
    if (not isinstance(meta, dict) or meta.get('contract') != 'source-bound-chain-v2'
            or meta.get('scope') != 'current-topic-v2' or meta.get('topic') != topic
            or not identity_matches(meta.get('sourceIdentity'), identity)):
        return {}
    checked = {c['evidence_id'] for c in meta.get('checks', []) if isinstance(c, dict)
               and c.get('kind') == 'archive_match' and isinstance(c.get('evidence_id'), str)}
    sources = {s['id']: s for s in meta.get('sources', []) if isinstance(s, dict)
               and isinstance(s.get('id'), str) and s['id'] in checked}
    groups = (report.get('chainByTopic') or {}).get(topic) or []
    nodes = [n for g in groups if isinstance(g, dict) for n in g.get('nodes', []) if isinstance(n, dict)]
    # Review unresolved links first. A hit merely seeds this run's search.
    def priority(node):
        j = (node.get('assessment') or {}).get('judgment') or {}
        return (j.get('evaluation_state') not in ('source_binding_failed', 'review_rejected'),
                len(node.get('sources', [])))
    selected = {}
    for node in sorted(nodes, key=priority):
        name = node.get('name')
        if not isinstance(name, str) or not 2 <= len(name) <= 60:
            continue
        for eid in node.get('evidence_ids', []):
            s = sources.get(eid) if isinstance(eid, str) else None
            if not s or s.get('source_type') != 'disclosure' or s.get('retrieval') != 'fetched':
                continue
            url, quote = s.get('url'), s.get('quote')
            if not isinstance(url, str) or not isinstance(quote, str) or name not in quote:
                continue
            path = url.split('?')[0].split('#')[0]
            if (not _FILING.fullmatch(path) or eid != 'tr_' + _digest(url+'\0'+quote)[:20]
                    or not re.fullmatch(r'[0-9a-f]{64}', str(s.get('fulltext_sha256')))):
                continue
            if len(selected) < 4 or path in selected:
                selected.setdefault(path, []).append((name, s, (node.get('classification') or {}).get('lane')))
    return selected


def recheck_filings(selected, context):
    """Only retain products with fresh same-document candidate evidence."""
    if not selected:
        return {}
    data = dict(city=context['city'], topic=context['topic'], evidence=[], sources={})
    timeout = threading.Event()
    files = fetch_public_originals(list(selected), deadline=time.monotonic()+16, timed_out=timeout)
    data['incomplete'] = timeout.is_set() or bool(selected.keys() - {f['url'] for f in files})
    for fetched in files:
        url = fetched['url']
        text = _eligible_body(fetched['text']).strip()
        digest = _digest(text)
        sid = 'source_' + _digest(canonical_url(url)+'\0'+text)[:20]
        for name, old, lane in selected.get(url, []):
            if digest != old['fulltext_sha256'] or old.get('source_id') != sid or old['quote'] not in text:
                data['incomplete'] = True
                continue
            if not document_links(text, name, context['city']):
                continue
            paragraphs = select_source_paragraphs(text, context['topic'], limit=4, mode='chain',
                source_title=fetched.get('title', ''), node_targets=[name], city=context['city'])
            for p in paragraphs:
                if name not in p['quote'] or not _node_source_supports(name, p['quote'], context['topic']):
                    continue
                source = dict(id=sid, url=url, title=fetched['title'], source_type='disclosure',
                              fulltext=text, fulltext_sha256=digest, retrieval='fetched',
                              retrieved_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                              published_at=old.get('published_at', ''), publisher_id='cninfo.com.cn',
                              origin_id='origin_'+digest[:20])
                data['sources'][sid] = source
                data['evidence'].append(dict(p, id='tr_'+_digest(url+'\0'+p['quote'])[:20], url=url,
                    source_id=sid, retrieval='fetched', status='source', product=name, prior_lane=lane))
                break
    return data


def include_filings(findings, data, context):
    """Reconcile duplicate tracking URLs, using the current archive as authority."""
    if not data:
        return []
    catalog = chain_source_catalog(data, context)
    rows = {r['id']: r for r in findings['evidence']}
    selections = []
    for row in data['evidence']:
        if row['id'] not in catalog:
            continue
        sid = row['source_id']
        source = findings['sources'].get(sid, data['sources'][sid])
        if source['fulltext_sha256'] != data['sources'][sid]['fulltext_sha256']:
            continue
        eid = 'tr_' + _digest(source['url']+'\0'+row['quote'])[:20]
        if eid not in rows:
            if len(rows) >= 192:
                continue
            findings['sources'].setdefault(sid, source)
            findings['evidence'].append(dict(row, id=eid, url=source['url']))
            rows[eid] = row
        selections.append({'name': row['product'], 'evidence_ids': [eid], 'lane': row['prior_lane'],
                           'role_basis': '沿用同一报告中该产品的环节分类，供复核产业位置。'})
    # Preserve the validated excerpts even when the city package has 96 rows.
    if selections:
        priority = [s['evidence_ids'][0] for s in selections]
        findings['_chain_supplement_ids'] = priority + findings.get('_chain_supplement_ids', [])
        findings['evidence'].sort(key=lambda row: row['id'] not in priority)
    return selections
