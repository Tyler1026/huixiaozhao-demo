"""Offline city delivery -> report input -> citations. Original texts are fictional."""
import copy
import json
import unittest
from unittest.mock import patch

from backend.city_fact_passages import keep_groups
from backend.city_report_evidence import package_research
from backend.report_analysis import analytical_priority, review_priorities
from backend.topic_composition import _bounded_catalog, _source_view
from backend.topic_reports import TopicReportError, evidence_catalog, normalize_plan, plan_prompt, render_report
from backend.topic_research import validate_report
from report_service.city_delivery import _evidence
from report_service.city_facts import review
from tests.test_city_facts import document, proposal, model
from tests.test_city_filing_records import (CERT_FIELDS, CHANGE, HEADER, IDENTITY, ISSUER,
                                            REGION, SIGN, SIGN_FIELDS)
from tests.test_city_table_records import A, BODY, ISSUER as MANUFACTURER
from tests.test_city_industry_records import (CAPTION, REPORT, STATS, OUTPUT, FIELDS, SOURCE,
                                              CLAUSE, HEAD, FOOT, TITLE, REVENUE)

INFO = dict(id='sample', city=REGION[1], province=REGION[0], version=2)
PARTS = '汽车零部件'
FIRM = '常州北河汽车配件股份有限公司'


def published(doc, candidates):
    facts = review(candidates, [doc], *REGION, model)
    assert all(f['status'] == 'verified' for f in facts)
    return json.loads(_evidence(INFO, dict(facts=facts), [doc]))


def filing(issuer=FIRM):
    heading = HEADER.replace(ISSUER, issuer)
    identity = IDENTITY.replace(ISSUER, issuer)
    doc = document(heading + identity + '\f' + SIGN + '\f' + CHANGE,
                   title='问询回复.pdf')
    return published(doc, [proposal(doc, identity, sentence, kind='event', topic='存量企业',
                                    subject=issuer, location='常州', **fields)
                           for sentence, fields in [(SIGN, SIGN_FIELDS), (CHANGE, CERT_FIELDS)]])


def factory():
    text = BODY.replace(MANUFACTURER, '北河光学材料有限公司')
    doc = document(text, title='年度报告.pdf')
    first = text[:text.index(A) + len(A)]
    return published(doc, [proposal(doc, q, kind='stat', topic='产业基础', subject=site,
                                    predicate='产能利用率', value=val, period='2023年', location='常州')
                           for q, site, val in [(first, '常州薄膜工厂', '88.65%'), (text, '常州晶圆工厂', '61.54%')]])


def run(doc, topic=PARTS, mode='full'):
    return package_research(doc, '常州市', topic, 'request', mode=mode, allow_supplement=True)


def records(doc, topic=PARTS, mode='full'):
    return [row for row in run(doc, topic, mode)['evidence'] if row.get('city_record')]


class CityFactPassagesTest(unittest.TestCase):
    def test_tables_survive_paragraph_split_without_duplicating_nested_rows(self):
        doc = factory()
        for mode in ('draft', 'full'):
            table, = records(doc, '光学材料补链', mode)
            self.assertEqual(table['city_record'], 'factory')
            self.assertEqual(table['quote'], doc['facts'][1]['evidence'][0]['quote'])
            self.assertIn('产能利用率（%）', table['quote'])
            self.assertIn('88.65', table['quote'])
            self.assertIn('61.54', table['quote'])
        self.assertFalse(records(doc, '光学材料', 'chain'))
        self.assertFalse(records(doc, '大型工程机械'))

    def test_filing_preserves_identity_and_separate_events_in_both_prompts_and_sources(self):
        doc = filing()
        ctx = dict(city=REGION[1], topic=PARTS)
        for phase, mode in enumerate(('draft', 'full'), 1):
            research = run(doc, mode=mode)
            system, prompt = plan_prompt(ctx, research, phase)
            items = json.loads(prompt)['evidence']
            identity, = [row for row in items if row.get('city_record') == 'context']
            events = [row for row in items if row.get('city_record') == 'filing']
            self.assertEqual({e['quote'] for e in events}, {SIGN, CHANGE})
            self.assertTrue(all(e['city_context_ids'] == [identity['id']] for e in events))
            self.assertIn('不能推定本地生产', system)
            plan = normalize_plan(dict(basis=[e['id'] for e in events]), research, ctx)
            text, sources = render_report(plan, ctx, research, phase)
            self.assertEqual(len(sources), 3)
            self.assertEqual(len({s['source_id'] for s in sources}), 1)
            self.assertEqual(text.count(FIRM), 1)
            self.assertIn('供应商认证', text)
            if phase == 2:
                self.assertEqual(len({s['label'] for s in sources}), 1)
            claims = '\n'.join(s['quote'].replace('\n', ' ') + ' [' + s['id'] + ']' for s in sources)
            checks = validate_report(claims, research, require_citations=False)
            self.assertFalse(checks.get('issues'))
            self.assertFalse(any(c['support_status'] == 'cross_checked' for c in checks['checks']))
            with self.assertRaises(TopicReportError):
                normalize_plan(dict(basis=[identity['id']]), research, ctx)
            research['evidence'] = [e for e in research['evidence'] if e['id'] != identity['id']]
            with self.assertRaises(TopicReportError):
                render_report(plan, ctx, research, phase)

    def test_scope_is_not_inferred_from_title_other_party_or_generic_suffix(self):
        doc = filing()
        for topic in ('新能源汽车', '新能源汽车零部件', '铁路零部件', '零部件', '远山机电'):
            self.assertFalse(records(doc, topic))
        other = filing(ISSUER)
        other['stages']['public_originals']['evidence'][0]['title'] = PARTS
        for fact in other['facts']:
            fact['company'] = FIRM
        self.assertFalse(records(other))
        for topic in ('汽车配件', '汽车零配件', '汽车零部件补链'):
            self.assertEqual(len(records(doc, topic)), 3)

    def test_chain_selection_survives_limited_report_without_becoming_a_recommendation(self):
        ctx = dict(city=REGION[1], topic=PARTS)
        for phase, mode in enumerate(('draft', 'full'), 1):
            research = run(filing(), mode=mode)
            event = next(e for e in research['evidence'] if e['quote'] == CHANGE)
            plan = normalize_plan({'chain': [event['id']]}, research, ctx)
            text, sources = render_report(plan, ctx, research, phase)
            self.assertIn(FIRM, text)
            self.assertIn('直接供应商认证', text)
            self.assertIn('当前采购需求和投资意向仍需另行核实', text)
            self.assertNotIn('签署《配套协议》', text)
            self.assertEqual([r['city_record'] for r in sources], ['context', 'filing'])
            self.assertTrue(all(s.get('cited_in_report', True) for s in sources))
            self.assertFalse(plan['analytical_priorities'])

    def test_exclusion_blocks_every_dependent_event_and_prevents_row_promotion(self):
        doc = filing()
        ref = doc['facts'][0]['evidence'][0]
        original = doc['stages']['public_originals']['evidence'][0]
        original['excludedRanges'] = [[ref['start'] + 1, ref['start'] + 2]]
        self.assertFalse(records(doc))
        doc = factory()
        original = doc['stages']['public_originals']['evidence'][0]
        end = doc['facts'][0]['evidence'][0]['end']
        original['excludedRanges'] = [[end - 1, end]]
        self.assertFalse(records(doc, '光学材料'))

    def test_revalidate_the_entire_record_before_adding_any_verbatim_span(self):
        doc = filing()
        for fact in doc['facts']:
            fact['period'] = '1999年1月'
        self.assertFalse(records(doc))
        doc = factory()
        for fact in doc['facts']:
            fact['value'] = '99.99%'
        self.assertFalse(records(doc, '光学材料'))
        # Keep the original status and hash checks in front of grouping.
        for flag in ('pending', 'conflict'):
            changed = copy.deepcopy(doc)
            changed['facts'][0]['status'] = flag
            with self.assertRaises(TopicReportError):
                run(changed, '光学材料')

    def test_bulletin_title_and_entire_paragraph_anchor_the_correct_year(self):
        body = '全年工业增加值12亿元。' + STATS
        doc = document(CAPTION + '\n' + body, url=SOURCE)
        data = published(doc, [proposal(doc, REPORT, STATS, **dict(FIELDS, **OUTPUT))])
        rows = records(data, '陶瓷件')
        self.assertEqual([r['city_record'] for r in rows], ['context', 'industry'])
        self.assertIn(REPORT, rows[0]['quote'])
        self.assertIn(body, rows[1]['quote'])
        data['facts'][0]['period'] = '2022年'
        self.assertFalse(records(data, '陶瓷件'))

    def test_existing_whole_paragraph_is_not_split_into_shorter_quotes(self):
        text = CAPTION + '全年工业增加值12亿元。' + STATS
        doc = document(text, url=SOURCE)
        data = published(doc, [proposal(doc, REPORT, STATS, **dict(FIELDS, **OUTPUT))])
        row, = records(data, '陶瓷件')
        self.assertEqual(row['quote'], text)
        self.assertFalse(row.get('city_context_ids'))

    def test_existing_broader_statistic_keeps_its_issuer_but_cannot_expand_a_narrow_topic(self):
        title = '常州市工业和信息化局关于陶瓷行业发展现状和促进绿色制造的若干建议与意见的答复函'
        doc = document(HEAD.replace(TITLE, title) + '\n\n' + CLAUSE + FOOT, url=SOURCE)
        data = published(doc, [proposal(doc, title, CLAUSE, **dict(FIELDS, **REVENUE))])
        rows = records(data, '陶瓷企业技改')
        self.assertEqual([r['city_record'] for r in rows], ['context', 'industry'])
        self.assertIn('陶瓷及玻璃规上企业', rows[1]['quote'])
        self.assertEqual(rows[1]['city_context_ids'], [rows[0]['id']])
        self.assertFalse(records(data, '陶瓷釉料'))

    def test_table_header_and_historical_contract_do_not_create_a_project_or_order(self):
        ctx = dict(city=REGION[1], topic='光学材料')
        catalog = evidence_catalog(run(factory(), ctx['topic']))
        for focus in ('主要厂区或项目', '常州薄膜工厂', '常州晶圆工厂', '在建产能'):
            obj = dict(focus=focus, opportunity_type='project_followup', evidence_ids=list(catalog),
                       comparison='原文披露扩能建设项目', reason='核实在建项目建设计划', action='核实项目建设进度')
            self.assertIsNone(analytical_priority(obj, catalog, ctx, []))
        catalog = evidence_catalog(run(filing()))
        obj = dict(focus='设备合同', opportunity_type='constraint', demand_ids=list(catalog),
                   comparison='当前存在需求', reason='对接配套需求', action='核实项目进度')
        self.assertIsNone(analytical_priority(obj, catalog, dict(ctx, topic=PARTS), []))

    def test_writing_and_review_keep_linked_context_within_the_source_budget(self):
        catalog = evidence_catalog(run(filing()))
        event = next(row for row in catalog.values() if row.get('city_record') == 'filing')
        identity, = event['city_context_ids']
        plan = dict(basis=[event['id']])
        with patch('backend.topic_composition.MAX_INPUT_SOURCES', 1):
            self.assertIsNone(_bounded_catalog(catalog, plan))
            self.assertFalse(_bounded_catalog(catalog, {}))
        with patch('backend.topic_composition.MAX_INPUT_CHARS', 200):
            self.assertIsNone(_bounded_catalog(catalog, plan))
        with patch('backend.topic_composition.MAX_INPUT_SOURCES', 2):
            kept = _bounded_catalog(catalog, plan)
            self.assertEqual(list(kept), [identity, event['id']])
            self.assertEqual(_source_view(kept)[1]['city_context_ids'], [identity])
        requests = []
        def veto(system, prompt, budget):
            requests.append(json.loads(prompt))
            return dict(verdicts=[])
        review_priorities([{'focus': '认证'}], catalog, dict(city=REGION[1], topic=PARTS), veto)
        rows = {row['id']: row for row in requests[0]['sources']}
        self.assertEqual(rows[event['id']]['city_context_ids'], [identity])
        self.assertIn(FIRM, rows[identity]['quote'])

    def test_global_limit_does_not_orphan_event_or_pass_another_document_as_identity(self):
        group = records(filing())
        self.assertEqual(keep_groups(group, 1), [])
        selected = keep_groups(group, 2)
        self.assertEqual([r['city_record'] for r in selected], ['context', 'filing'])
        group[0]['source_id'] = 'other'
        self.assertFalse(keep_groups(group, 3))
