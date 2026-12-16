"""Bounded supplementary research selected from server-grounded chain nodes."""
from __future__ import annotations

import copy
import re

MAX_MERGED_EVIDENCE = 192


def select_node_targets(chain, assessment, limit=6, include_supported=False):
    ratings = assessment.get('node_assessments') or {}
    groups = []
    for segment in list(chain.get('chain', [])) + [{'nodes': chain.get('unclassified', [])}]:
        candidates = []
        for node in segment.get('nodes', []):
            name = node.get('name')
            if not isinstance(name, str) or not name.strip() or len(name) > 100:
                continue
            judgment = (ratings.get(node.get('id')) or {}).get('judgment') or {}
            if judgment.get('level') == 'strong' and not include_supported:
                continue
            # Search specific products before generic category labels.
            generic = bool(re.fullmatch(r'(?:关键|重要|高端)?(?:原材料|材料|耗材|试剂|设备|装备)', name))
            candidates.append((generic, judgment.get('level') != 'unknown', node))
        groups.append([row[2] for row in sorted(candidates, key=lambda row: row[:2])])
    selected, seen = [], set()
    while any(groups) and len(selected) < min(30, max(0, limit)):
        for group in groups:
            if not group or len(selected) >= min(30, max(0, limit)):
                continue
            node = group.pop(0)
            if node['name'] not in seen:
                seen.add(node['name'])
                selected.append({'id': node.get('id'), 'name': node['name']})
    return selected


_RISK = re.compile(r'延期|违约|履约风险|交付进度仅|仅完成交付|交付计划.{0,8}不能完成|未能交付|尚未投产|停产|终止|撤回|产能不足|供应中断')
_GENERIC = re.compile(r'^(?:(?:关键|重要|高端)?(?:原材料|材料|耗材|试剂|设备|装备)|终端应用|解决方案|中游|下游|上游)$')


def _family(name):
    # Only group searches. Each node still needs its own exact supporting passage.
    if re.fullmatch(r'(?:半导体|中小尺寸|小尺寸|大尺寸|重掺|轻掺)?硅片(?:产品|材料)?', name):
        return '硅片'
    return name


def _all_nodes(graph):
    return [n for group in graph.get('chain', []) for n in group.get('nodes', [])] + graph.get('unclassified', [])


def _matches(row, name, topic):
    from .topic_chain import _node_source_supports
    from .chain_assessment import _literal_span
    text = row.get('quote', '')
    return _literal_span(name, text) and _node_source_supports(name, text, topic)


def city_targets(graph, assessment, findings, context):
    """Only send verified public labels to search. Never send report or interview prose."""
    from .topic_chain import chain_source_catalog
    from .public_research import _city_terms, _entity_names
    from .chain_node_analysis import _stage_supported

    catalog = chain_source_catalog(findings, context, limit=192)
    nodes = {n['id']: n for n in _all_nodes(graph) if n.get('id')}
    for node in nodes.values():
        node['research_status'] = 'not_targeted'
    ratings = assessment.get('node_assessments') or {}
    cities = _city_terms(context['city'])
    groups = {}
    for target in select_node_targets(graph, assessment, limit=30, include_supported=True):
        name, key = target['name'], target['id']
        if key not in nodes or _GENERIC.fullmatch(name):
            continue
        matches = [row for row in catalog.values() if _matches(row, name, context['topic'])]
        if not matches:
            continue
        local = [s for s in matches if s.get('source_scope') == 'city_related']
        risk = any(_RISK.search(s['quote']) for s in local)
        level = ((ratings.get(key) or {}).get('judgment') or {}).get('level')
        if not risk and level == 'strong' and _stage_supported('A', local, name, context['city']):
            nodes[key]['research_status'] = 'existing'
            continue
        companies = set()
        for row in local:
            for sentence in re.split(r'[。！？；;\n]', row['quote']):
                if name in sentence and any(city in sentence for city in cities):
                    companies.update(n for n in _entity_names(sentence, cities)
                                     if n in sentence and n.endswith(('有限公司', '有限责任公司')))
        label = _family(name)
        group = groups.setdefault(label, {'name': label, 'id': key, 'members': [],
                                          'priority': 2, 'companies': set()})
        group['members'].append({'id': key, 'name': name})
        group['companies'].update(companies)
        group['priority'] = min(group['priority'], 0 if risk else 1 if local else 2)
    # Round-robin order within each priority band comes from select_node_targets.
    selected = []
    for group in sorted(groups.values(), key=lambda g: g['priority']):
        companies = group.pop('companies')
        group.pop('priority')
        if len(companies) == 1:
            group['public_company'] = next(iter(companies))
        selected.append(group)
    return selected


def _target_rows(targets):
    return [member for t in targets for member in (t.get('members') or [t])]


def validated_supplement(extra, base, context, targets):
    """Reserve space for targeted originals before a general result can fill the budget."""
    from .topic_chain import chain_source_catalog
    if any(extra.get(k) != context[k] for k in ('city', 'topic')):
        return {k: extra.get(k) for k in ('city', 'topic')}
    valid = chain_source_catalog(extra, context, limit=192)
    existing = base.get('sources', {})
    groups = {t['name']: [] for t in _target_rows(targets)}
    for row in extra.get('evidence', []):
        if not isinstance(row, dict) or row.get('id') not in valid:
            continue
        source = valid[row['id']]
        sid = source['source_id']
        if sid in existing and any(existing[sid].get(k) != source[k] for k in ('fulltext_sha256', 'url')):
            continue
        for name, rows in groups.items():
            if _matches(source, name, context['topic']):
                rows.append(dict(row, source_scope=source['source_scope']))
    for rows in groups.values():
        rows.sort(key=lambda r: (r['source_scope'] == 'city_related', bool(_RISK.search(r['quote'])),
                                 str(r.get('published_at') or '')), reverse=True)
    chosen = {}
    while any(groups.values()):
        for rows in groups.values():
            if rows:
                row = rows.pop(0)
                chosen.setdefault(row['id'], row)
    used = {r['source_id'] for r in chosen.values()}
    return dict(extra, evidence=list(chosen.values()), sources={k: extra['sources'][k] for k in used})


def annotate_research(graph, findings):
    """Show search completion independently from source coverage and model approval."""
    summary = findings.get('node_research')
    nodes = {n['id']: n for n in _all_nodes(graph) if n.get('id')}
    if not summary:
        if not nodes:
            return
        summary = findings['node_research'] = {'status':'not_requested', 'targets':[], 'batches':[]}
    for batch in summary.get('batches', []):
        for target in _target_rows(batch.get('targets', [])):
            node = nodes.get(target['id'])
            if not node:
                continue
            status = batch.get('status')
            if any(e.get('code') == 'node_research_budget_exhausted' for e in batch.get('errors', [])
                   if isinstance(e, dict)):
                status = 'deferred'
            elif status == 'ready' and (batch.get('discarded_evidence_count') or batch.get('errors')):
                status = 'partial'
            node['research_status'] = status
    # Only count retained, revalidated, newly added excerpts attached to the
    # specific product. Batch completion is independent of evidence coverage.
    new_ids = set(findings.get('_node_supplement_ids', ()))
    hits, city_hits = set(), set()
    for key, node in nodes.items():
        # attach_source_statements has already rebuilt the bound sources.
        for row in node.get('sources', []):
            if row.get('id') in new_ids:
                hits.add(key)
                if row.get('source_scope') == 'city_related':
                    city_hits.add(key)
    summary['coverage'] = {
        'total': len(nodes),
        'new_originals': len(hits),
        'city_related_originals': len(city_hits),
        'completed': sum(n.get('research_status') == 'ready' for n in nodes.values()),
        'deferred': sum(n.get('research_status') == 'deferred' for n in nodes.values()),
        'existing': sum(n.get('research_status') == 'existing' for n in nodes.values()),
        'not_targeted': sum(n.get('research_status') == 'not_targeted' for n in nodes.values()),
        'incomplete': sum(n.get('research_status') in ('pending', 'scope_mismatch', 'partial', 'unavailable', 'failed')
                          for n in nodes.values()),
    }


def merge_node_research(base, extra, targets, *, max_new=None):
    """Keep original graph evidence even if the supplement fails or changes."""
    merged = copy.deepcopy(base)
    previous = merged.get('node_research') or {}
    target_map = {x['id']: x for x in previous.get('targets', []) + targets}
    batches = copy.deepcopy(previous.get('batches') or [])
    # Preserve failures from the previous, summary-only shape as well. This is
    # not a new search and must not be represented as one with invented counts.
    if not batches and previous.get('status'):
        batches.append({'index': 0, 'legacy_summary': True,
                        'targets': copy.deepcopy(previous.get('targets') or []),
                        'status': previous['status'],
                        'errors': copy.deepcopy(previous.get('errors') or []),
                        'discarded_evidence_count': 0})
    same_scope = extra.get('city') == base.get('city') and extra.get('topic') == base.get('topic')
    batch = {'index': sum(not item.get('legacy_summary') for item in batches) + 1,
             'targets': copy.deepcopy(targets),
             'status': extra.get('status', 'unavailable') if same_scope else 'scope_mismatch',
             'errors': copy.deepcopy(extra.get('errors') or []),
             'queries': copy.deepcopy(extra.get('queries') or []),
             'received_evidence_count': sum(isinstance(row, dict) and bool(row.get('id'))
                                            for row in extra.get('evidence', [])),
             'new_evidence_count': 0, 'retained_new_evidence_count': 0,
             'discarded_evidence_count': 0}
    if same_scope:
        rows = {row['id']: row for row in merged.get('evidence', []) if isinstance(row, dict) and row.get('id')}
        old_ids = set(rows)
        for row in extra.get('evidence', []):
            if isinstance(row, dict) and row.get('id'):
                rows.setdefault(row['id'], copy.deepcopy(row))
        cap = MAX_MERGED_EVIDENCE if max_new is None else min(MAX_MERGED_EVIDENCE, len(old_ids) + max_new)
        retained = list(rows.values())[:cap]
        if max_new is not None:
            merged.setdefault('_node_supplement_ids', []).extend(row['id'] for row in retained if row['id'] not in old_ids)
        batch['new_evidence_count'] = len(set(rows) - old_ids)
        batch['retained_new_evidence_count'] = sum(row['id'] not in old_ids for row in retained)
        batch['discarded_evidence_count'] = max(0, len(rows) - len(retained))
        merged['evidence'] = retained
        archives = merged.setdefault('sources', {})
        used = {row.get('source_id') for row in retained}
        for key, value in (extra.get('sources') or {}).items():
            if max_new is None or key in used:
                archives.setdefault(key, copy.deepcopy(value))
        merged['queries'] = list(dict.fromkeys((merged.get('queries') or []) + (extra.get('queries') or [])))
    batches.append(batch)
    errors = [copy.deepcopy(error) for item in batches for error in item.get('errors', [])]
    truncated = [item for item in batches if item.get('discarded_evidence_count', 0)]
    statuses = [item['status'] for item in batches]
    if all(status == 'ready' for status in statuses) and not errors and not truncated:
        status = 'ready'
    elif all(status == 'scope_mismatch' for status in statuses):
        status = 'scope_mismatch'
    elif all(status == 'unavailable' for status in statuses):
        status = 'unavailable'
    else:
        status = 'partial'
    merged['node_research'] = {
        'targets': copy.deepcopy(list(target_map.values())), 'status': status,
        'errors': errors, 'batches': batches,
        'truncation': {'evidence_limit': MAX_MERGED_EVIDENCE,
                       'events': len(truncated),
                       # Cumulative discarded rows per merge, not distinct
                       # source identities (a later retry can return one again).
                       'discarded_evidence_count': sum(item['discarded_evidence_count'] for item in truncated)}}
    return merged
