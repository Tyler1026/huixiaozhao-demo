"""Recover intact structured city records for report selection only.

The publisher stored the *original* spans already. Recheck the binding before
using them outside the ordinary prose splitter. Never turn a model-supplied
field, a topic alias, or adjoining passages into a new quotation.
"""
from __future__ import annotations

import hashlib
import re

from report_service import city_facts
from report_service.city_filing_records import bind_filing
from report_service.city_industry_records import bind_industry
from report_service.city_table_records import bind_table
from report_service.full_synthesis import _eligible_body
from .source_article import source_article_spans, source_article_body
from .topic_research import (_research_tags, energy_topic_branches, overlaps_excluded,
                             page_for_quote)


def evidence_id(url, quote):
    return 'tr_' + hashlib.sha256((url + '\0' + quote).encode()).hexdigest()[:20]


def _phrase(value):
    # A whole industry phrase only. In particular, do not widen a vehicle
    # component sub-sector to arbitrary components or new energy vehicles.
    value = re.sub(r'\s+', '', value).casefold()
    return re.sub('汽车(?:零配件|配件)', '汽车零部件', value)


def _direction(topic):
    term = re.sub(r'(?:产业链|产业|行业|补链|强链|延链|招商|招引|方向)+$', '', _phrase(topic))
    if len(term) < 2 or term in ('企业', '生产', '公司', '工厂', '产能', '零部件', '配件', '产品', '材料'):
        return ''
    return term


def _record(fact, doc, province, city, direction, already_selected):
    candidate = city_facts._candidate(fact, {doc['id']: doc})
    if not candidate or not candidate['predicate']:
        return None
    refs = candidate['evidence']
    if refs != fact['evidence'] or any(len(ref['quote'].strip()) < 20 for ref in refs):
        return None
    # Re-derive the issuer and role from the exact text, never from metadata.
    if candidate['kind'] == 'event':
        kind, bind = 'filing', bind_filing
    elif fact.get('site'):
        kind, bind = 'factory', bind_table
    else:
        kind, bind = 'industry', bind_industry
        # Review expands a bulletin sentence to its full paragraph. Locate
        # the original sentence and demand the identical expansion on replay.
        if len(refs) == 2 and refs[0]['quote'].endswith('国民经济和社会发展统计公报'):
            sentences = [s[0] for s in re.finditer(r'[^。]+。', refs[1]['quote'])
                         if candidate['predicate'] in s[0]]
            if len(sentences) != 1:
                return None
            span = city_facts._span(doc, sentences[0])
            if not span:
                return None
            candidate['evidence'] = [refs[0], span]
    if (bind(candidate, doc, province, city) is not True
            or candidate['evidence'] != fact['evidence']):
        return None
    # A legal identity can select its own disclosed events, never a customer's
    # sector, the report title in metadata, or a mention elsewhere in the PDF.
    fields = {'factory': ('company', 'site'), 'filing': ('company', 'product'),
              'industry': ('subject', 'predicate')}[kind]
    if not (kind == 'industry' and already_selected) and not any(
            direction in _phrase(candidate.get(key, '')) for key in fields if candidate.get(key) != city):
        return None
    return kind, [r['quote'] for r in refs]


def report_passages(original, facts, province, city, topic, paragraphs, limit):
    """Reserve whole groups before filling spare slots with ordinary prose."""
    term = _direction(topic)
    if (not term or not facts or not isinstance(province, str) or not province
            or term in (city, city.removesuffix('市'), province, province.removesuffix('省'), '全市')):
        return paragraphs
    text = original['excerpt']
    doc = dict(id=original['id'], url=original['url'], text=text)
    excluded = original.get('excludedRanges', [])
    eligible = None
    groups = []
    for fact in facts:
        if fact.get('status') != 'verified' or fact.get('topic') not in ('产业基础', '存量企业'):
            continue
        # When normal topical retrieval already selected both a government
        # heading and its statistic, keep their attribution together. This
        # exception cannot add any new text from a broader industry.
        selected = (fact.get('kind') == 'stat' and len(fact['evidence']) == 2
                    and all(any(ref['quote'] in p['quote'] for p in paragraphs)
                            for ref in fact['evidence']))
        if not selected and not any(term in _phrase(r['quote']) for r in fact['evidence']):
            continue
        if eligible is None:
            eligible = list(source_article_spans(_eligible_body(text)))
        if any(overlaps_excluded(text, r['quote'], excluded) or not any(
                r['quote'] in block for block in eligible) for r in fact['evidence']):
            continue
        record = _record(fact, doc, province, city, term, selected)
        if record and record not in groups:
            groups.append(record)
    if not groups:
        return paragraphs
    # A later approved row in the same table may already contain its header
    # and earlier rows. Keep that entire original, never concatenate cells.
    chosen = {}
    for kind, quotes in sorted(groups, key=lambda pair: -len(pair[1][-1])):
        staged = {}
        context = []
        for i, q in enumerate(quotes):
            role = kind if i == len(quotes) - 1 else 'context'
            old = next((p for p in paragraphs if q in p['quote']), None)
            if role == 'factory' and any(q in quote and item['city_record'] == 'factory'
                                         for quote, item in chosen.items()):
                break
            quote = old['quote'] if old else q
            if source_article_body(quote) != quote or overlaps_excluded(text, quote, excluded):
                break
            branches, roles = _research_tags(quote, topic, original.get('title', ''))
            if energy_topic_branches(topic) and not branches:
                break
            item = dict(old or {}, quote=quote, city_record=role, research_branches=branches,
                        research_roles=roles, relevance_score=len(term))
            if not old:
                item['match_terms'] = [term] if term in quote else []
                page = page_for_quote(text, quote)
                if page is not None:
                    item['pdf_page'] = page
            if role == 'context':
                context.append(evidence_id(doc['url'], quote))
            elif context and quote not in staged:
                item['city_context_ids'] = context
            staged[quote] = item
        else:
            if len(chosen.keys() | staged.keys()) <= limit:
                chosen.update(staged)
    for p in paragraphs:
        if len(chosen) >= limit:
            break
        if not any(p['quote'] in q for q in chosen):
            chosen[p['quote']] = p
    return list(chosen.values())


def keep_groups(rows, limit):
    """Apply the global evidence budget without orphaning an alias or event."""
    index = {r['id']: r for r in rows}
    kept = {}
    for row in rows:
        if row.get('city_record') == 'context':
            continue
        context = row.get('city_context_ids', [])
        if any(key not in index or index[key]['source_id'] != row['source_id'] for key in context):
            continue
        if len(kept) + 1 + sum(key not in kept for key in context) > limit:
            continue
        kept.update((key, index[key]) for key in context)
        kept[row['id']] = row
    return list(kept.values())


def record_links(row):
    if not row.get('city_package_original') or not row.get('city_record'):
        return {}
    return {'city_record': row['city_record'], 'city_context_ids': row.get('city_context_ids', [])}


def with_context(ids, catalog):
    """Keep the original issuer/period passage when selecting its dependent record."""
    out = []
    for sid in ids:
        row = catalog[sid]
        for key in record_links(row).get('city_context_ids', []):
            other = catalog.get(key)
            if (not other or other.get('city_record') != 'context'
                    or not other.get('source_id') or row.get('source_id') != other['source_id']
                    or row.get('url') != other.get('url')):
                from .topic_reports import TopicReportError
                raise TopicReportError('evidence_validation_failed', '关联的原文依据缺失，请重新核对城市包。')
            out.append(key)
        out.append(sid)
    return list(dict.fromkeys(out))


RECORD_GUIDE = ('\ncity_record 标记同篇原文的用途。context 仅说明身份或统计范围，不能单独作为产业事实。'
                 '引用 filing 企业事件或 industry 统计时结合 city_context_ids 所指原文核对主体、年份和口径。'
                 'factory 按同年同厂区的表头和单位读取，区分设计、在建和实际产量。'
                 '公司名称只用于检索，不能推定本地生产、具体产品、持续供货或新增采购需求。')
