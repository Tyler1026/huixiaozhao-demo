"""Public half-year filing. Network-free CI uses only its three literal excerpts."""
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
import json
import unittest

from backend.chain_dimensions import review_document_links, assess_dimensions
from backend.chain_facts import attach_source_statements
from backend.chain_filing_recheck import previous_filings, recheck_filings
from backend.chain_node_analysis import analyze_nodes
from backend.chain_identity import chain_input_identity, identity_json
from backend.topic_chain import chain_source_catalog, normalize_chain_plan
from backend.topic_chain_route import serve_topic_chain
from backend.topic_research import research_topic
from test_chain_city_targeted import CTX, BASE, PRODUCT, RISK, bundle, graph
from test_topic_chain_route import Handler, state
from test_topic_research import FakeSearch

FILING = json.loads(Path(__file__).with_name('fixtures').joinpath('chain_document_1225505188.json').read_text())
NAME = '导电型碳化硅衬底'
TITLE = '公开 PDF 原文（最多前20页）'
TOPIC = CTX['topic']
REPORT = '已保存的五章报告。'*20


def excerpt_fixture():
    return '\n'.join(f"{FILING['header']}\n{FILING['excerpts'].get(str(i), '')}\n{i}/168" for i in range(1,10))


def retrieved(text):
    provider = FakeSearch([dict(url=FILING['url']+'?utm_source=openai', title=TITLE, text=text)])
    return research_topic(**CTX, provider=provider, city_chain=True, mode='chain', node_targets=[NAME])


def selected(data):
    catalog = chain_source_catalog(data, CTX)
    ids = [key for key, row in catalog.items() if NAME in row['quote']]
    return normalize_chain_plan(dict(nodes=[dict(name=NAME, lane='上游', role_basis='功率器件制造的材料投入',
                                                evidence_ids=ids)]), data, CTX)


def approve(*args):
    req = json.loads(args[1])
    return {'verdicts':[dict(id=row['id'], entity=True, product=True, event=True, conflict=False)
                        for row in req['document_links']]}


def records(text, reviewer=approve):
    data = retrieved(text)
    diagram = selected(data)
    attach_source_statements(diagram, data, CTX)
    links, diagnostics = review_document_links(diagram, data, CTX, reviewer)
    assess_dimensions(diagram, data, CTX, links)
    return diagram['chain'][0]['nodes'][0]['dimension_assessment'], diagnostics


def exercise_route(text, reviewer=approve):
    # Seed only a historically archive-checked public URL. A fresh read must
    # match that hash, even when the general search returns nothing.
    data = state()
    data['PROJECTS']['p'].update(CTX)
    report = data['REPORTSTATE']['p'] = dict(topic=TOPIC, aiReportByTopic={TOPIC:REPORT},phaseByTopic={TOPIC:2})
    old = selected(retrieved(text))
    meta = dict(contract='source-bound-chain-v2',scope='current-topic-v2', topic=TOPIC,
                sourceIdentity=identity_json(chain_input_identity(data, 'p', TOPIC)),
                sources=old['sources'],checks=[dict(kind='archive_match',evidence_id=s['id']) for s in old['sources']])
    report.update(chainByTopic={TOPIC:old['chain']},chainEvidenceByTopic={TOPIC:meta})
    base = bundle([BASE])
    handler = Handler(data)

    def model(system, payload, tokens):
        req = json.loads(payload)
        if 'document_links' in req:
            return reviewer(system,payload,tokens)
        if 'taxonomy' in req:
            return {'nodes':[dict(name=PRODUCT, lane='中游',role_basis='半导体材料环节的生产制造',
                                  evidence_ids=[base['evidence'][0]['id']])]}
        if 'proposals' in req:
            return {'verdicts':[]}
        return {'nodes':[]}

    with patch('backend.topic_chain_route.require_session', return_value=handler._principal), \
         patch('backend.chain_filing_recheck.fetch_public_originals',
               return_value=[dict(url=FILING['url'],text=text,title=TITLE)]) as fetch:
        serve_topic_chain(handler,dict(projectKey='p',reportRequestId='r1',topic=TOPIC,
                          purpose='chain_map',mode='chain',stream=True),
                          complete=model,audit=lambda _:None,package_loader=lambda *_:base,
                          research=lambda *_a,**_k:dict(CTX,evidence=[],sources={},status='pending'))
    assert fetch.call_args.args[0] == [FILING['url']]
    assert handler.writes==1, handler.wfile.getvalue().decode()[-400:]
    saved=handler.data['REPORTSTATE']['p']
    assert saved['aiReportByTopic']=={TOPIC:REPORT}
    node=next(node for group in saved['chainByTopic'][TOPIC] for node in group['nodes'] if node['name']==NAME)
    return node,saved['chainEvidenceByTopic'][TOPIC],meta,data


class DimensionTests(unittest.TestCase):
    def test_actual_excerpts_are_traceable_but_do_not_establish_city_capacity(self):
        text = excerpt_fixture()
        dims, review = records(text)
        self.assertEqual(review, {'proposed':1, 'accepted':1})
        rows = {r['key']:r for r in dims['rows']}
        self.assertEqual({k:r['status'] for k,r in rows.items()},
                         dict(enterprise='lead', technology='unknown', delivery='supported', risk='unknown', supply='unknown'))
        self.assertIn('小批量交付', rows['delivery']['text'])
        self.assertIn('湖州东尼半导体科技有限公司', rows['enterprise']['text'])
        self.assertEqual(len(set(rows['delivery']['evidence_ids'])), 3)
        self.assertEqual({str(s['pdf_page']):s['quote'] for s in dims['sources']}, FILING['excerpts'])
        self.assertTrue(all(s['quote'] in text for s in dims['sources']))

    def test_untrusted_model_cannot_author_extra_claims_or_duplicate_approval(self):
        good = dict(id='d1',entity=True,product=True,event=True,conflict=False)
        for verdicts in ([], [good,good], [dict(good,product=False)], [dict(good,conflict=True)],
                         [dict(good,event='true')], [dict(good,id='wrong')], [dict(good,event=1)],
                         [dict(good,reason='本地年产能达到500万片。')]):
            with self.subTest(verdicts=verdicts):
                dims, review = records(excerpt_fixture(), lambda *_:dict(verdicts=verdicts))
                self.assertEqual(review['accepted'], 0)
                self.assertFalse(dims['sources'])
                self.assertTrue(all(r['status']=='unknown' for r in dims['rows']))
                self.assertNotIn('500万',str(dims))

    def test_denial_wrong_entity_product_or_lost_identity_cannot_be_rescued_by_review(self):
        text = excerpt_fixture()
        for invalid in (text.replace('已向客户','预计明年向客户'), text.replace('已向客户','尚未向客户'),
                        text.replace('东尼半导体已','无关厂商已'),text.replace('8英寸导电型','8英寸半绝缘型'),
                        text.replace('湖州东尼','异地东尼'),text.replace('交付8英寸导电型衬底。','交付8英寸导电型衬底。上述表述有误，现更正为尚未交付。')):
            dims, diagnostics = records(invalid)
            self.assertEqual(diagnostics['proposed'],0)
            self.assertFalse(dims['sources'])

    def test_archive_tamper_disallows_entire_link(self):
        data = retrieved(excerpt_fixture())
        diagram = selected(data)
        next(iter(data['sources'].values()))['fulltext'] += '无效后缀'
        self.assertEqual(review_document_links(diagram, data, CTX, approve)[0], {})

    def test_delivery_risk_and_technology_are_separate_from_supply(self):
        for quote, grade, key in [(RISK,'P','risk'),('湖州甲厂的碳化硅衬底正在中试。尚未取得客户最终确认。','C','technology')]:
            data = bundle([quote])
            diagram = graph(data,[PRODUCT])
            node = diagram['chain'][1]['nodes'][0]
            node['development_analysis'] = dict(status='analyzed',grade=grade,evidence_ids=node['evidence_ids'])
            assess_dimensions(diagram,data,CTX,{})
            rows = {r['key']:r for r in node['dimension_assessment']['rows']}
            self.assertTrue(rows[key]['evidence_ids'])
            self.assertEqual(rows['supply']['status'],'unknown')
            self.assertEqual(rows['delivery']['status'],'unknown')

    def test_local_production_does_not_validate_a_different_delivery_clause(self):
        data = bundle(['湖州甲厂的碳化硅衬底已量产。外地客户的碳化硅衬底已交付。'])
        diagram = graph(data,[PRODUCT])
        node = diagram['chain'][1]['nodes'][0]
        node['development_analysis'] = dict(status='analyzed',grade='A',evidence_ids=node['evidence_ids'])
        assess_dimensions(diagram,data,CTX,{})
        rows = {r['key']:r['status'] for r in node['dimension_assessment']['rows']}
        self.assertEqual(rows['technology'],'supported')
        self.assertEqual(rows['delivery'],'unknown')

    def test_batch_timeout_does_not_drop_other_node_reviews(self):
        nodes = [dict(id=str(i),name=PRODUCT,sources=[dict(id=str(i),quote='碳化硅衬底是半导体材料',
                 source_scope='industry_background')]) for i in range(21)]
        barrier = Barrier(3, timeout=5)
        def complete(system, payload, budget):
            requested = json.loads(payload)['nodes']
            barrier.wait()
            if requested[0]['id']=='10':
                raise TimeoutError()
            return dict(nodes=[dict(id=n['id'], grade='P',reason='仅行业资料',action='核查本地情况',
                                    evidence_ids=[n['id']]) for n in requested])
        result = analyze_nodes(dict(CTX,_parallel_assessment=True), {'chain':[{'nodes':nodes}]}, complete)
        self.assertEqual(result['analyzed'],11)
        self.assertTrue(all(n['development_analysis']['grade']=='P' for n in nodes))
        self.assertEqual(nodes[10]['development_analysis']['status'],'incomplete')

    def test_complete_route_checks_all_three_references_and_preserves_original(self):
        node, saved, meta, state_data = exercise_route(excerpt_fixture())
        self.assertEqual(saved['documentReview'],dict(proposed=1,accepted=1))
        self.assertEqual(node['assessment']['judgment']['level'],'unknown')
        checks = {c['evidence_id'] for c in saved['checks']}
        dims = node['dimension_assessment']
        self.assertEqual(len(dims['sources']), 3)
        self.assertTrue({s['id'] for s in dims['sources']} <= checks)
        self.assertEqual([s['pdf_page'] for s in dims['sources']], [4,8,9])
        report = state_data['REPORTSTATE']['p']
        identity = chain_input_identity(state_data, 'p', TOPIC)
        selected_urls = previous_filings(report, identity)
        self.assertEqual(list(selected_urls),[FILING['url']])
        self.assertEqual(previous_filings(report,dict(identity,report='异版')), {})
        with patch('backend.chain_filing_recheck.fetch_public_originals',
                   return_value=[dict(url=FILING['url'],text=excerpt_fixture()+'追加',title=TITLE)]):
            self.assertFalse(recheck_filings(selected_urls,CTX)['evidence'])
        with patch('backend.chain_filing_recheck.fetch_public_originals', return_value=[]):
            refreshed = recheck_filings(selected_urls, CTX)
            self.assertTrue(refreshed['incomplete'])
            self.assertFalse(refreshed['evidence'])
        meta['checks']=None
        self.assertEqual(previous_filings(report,identity),{})
        meta['checks']=[]
        self.assertEqual(previous_filings(report,identity),{})
