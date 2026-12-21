"""Offline reader regressions using the publisher's actual evidence.json layout."""
import base64
import hashlib
import io
import json
import unittest
import zipfile
from unittest.mock import Mock, patch

from backend.chain_dimensions import _candidates
from backend.city_profile import profile_sources
from backend.city_report_evidence import load_city_document, load_city_package, package_research
from backend.topic_report_route import serve_topic_report
from backend.topic_reports import TopicReportError
from report_service.city_delivery import _evidence
from test_city_report_evidence import document as legacy_document, fixture
from test_topic_report_pipeline import Handler


GOOD = '随州市专汽产业建设专用车供应链数据库，汇聚产品质量与企业信用信息，为企业提供供应链协同服务。'
OTHER = '随州市晴朗天气持续较长，记录的日照时段主要在午间，天气变化情况仅作气象资料备查。'
DISPUTED = '随州市专用车供应链数据平台的企业披露资料显示，计划在年底实现全部产品的批量交付。'
INFO = dict(city='随州市', province='湖北省', id='a' * 32, version=2)


def edition(text=GOOD, verified=GOOD, disputed=None):
    key = hashlib.sha256(text.encode()).hexdigest()
    doc = dict(id=key, text=text, url='https://www.suizhou.gov.cn/example',
               title='随州市产业原文', retrieval='openai_discovery_original')
    def fact(quote, status):
        start = text.index(quote)
        ref = dict(doc_id=key, start=start, end=start + len(quote), quote=quote)
        return dict(status=status, evidence=[ref], value='仅为事实表述，禁止充当原文')
    facts = [fact(verified, 'verified')]
    if disputed:
        facts.append(fact(disputed, 'conflict'))
    return json.loads(_evidence(INFO, dict(facts=facts), [doc]))


def bound(document):
    context, state = fixture()
    topic = context['topic']
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        archive.writestr('evidence.json', json.dumps(document, ensure_ascii=False))
    raw = payload.getvalue()
    project = state['PROJECTS']['p']
    project.update(workspaceId='p', topic=topic, province='湖北省',
                   kb=[{'t':'企业', 'known':[{'text':'专用车供应链企业私有记录'}]}])
    project['baseReportVersion'].update(cityPackId=INFO['id'], cityPackVersion=2)
    project['reportFiles'][0].update(b64=base64.b64encode(raw).decode(),
                                     sha256=hashlib.sha256(raw).hexdigest())
    state['REPORTSTATE'] = {'p':dict(phaseByTopic={topic:1},
        pendingByTopic={topic:[dict(text='私有确认', status='confirmed')]})}
    return context, state


def generate(document, mode, research):
    context, state = bound(document)
    body = dict(context, mode=mode, stream=True)
    if mode == 'full':
        body['confirmations'] = state['REPORTSTATE']['p']['pendingByTopic'][context['topic']]
    handler, audits = Handler(state), []
    def complete(system, prompt, tokens):
        request = json.loads(prompt)
        return dict(basis=[request['evidence'][0]['id']], chain=[], priorities=[], companies=[], questions=[])
    with patch('backend.topic_report_route.require_session', return_value={'user':'local-test'}), \
         patch('backend.topic_report_route.scoped_sync_view', side_effect=lambda s,p:s):
        serve_topic_report(handler, body, read_state=lambda:state, complete=complete,
                           audit=audits.append, research=research, package_loader=load_city_package)
    return audits[-1]


class CityPackReaders(unittest.TestCase):
    def test_version_binding_resists_downgrade_and_substitution(self):
        doc = edition()
        for change in (dict(edition=1), dict(edition='2'), dict(packageId='other'),
                       dict(province='江西省'), dict(version='legacy')):
            with self.subTest(change=change), self.assertRaises(TopicReportError):
                load_city_document(*bound(dict(doc, **change)))
        context, state = bound(doc)
        state['PROJECTS']['p']['baseReportVersion'] = dict(requestId='r1')
        with self.assertRaises(TopicReportError):
            load_city_document(context, state)

    def test_invalid_inner_provenance_never_requests_live_research(self):
        for change in (dict(excerpt=GOOD+'篡改'), dict(id='0'*64), dict(retrieval='snippet'),
                       dict(url='http://127.0.0.1'), dict(excludedRanges=[[0, 5000]]), None):
            doc = edition()
            if change:
                doc['stages']['public_originals']['evidence'][0].update(change)
            else:
                doc['facts'][0]['evidence'][0]['quote'] = '不在原文中'
            research = Mock()
            with self.subTest(change=change):
                audit = generate(doc, 'draft', research)
                self.assertEqual(audit['error_code'], 'city_package_invalid')
                research.assert_not_called()

    def test_preferred_quote_keeps_qualifications_before_per_document_limit(self):
        crowded = ['随州市专用车供应链数据平台补链工作第%d期发布了专用车供应链数据平台年度信息公示。' % k
                   for k in range(6)]
        doc = edition('\n\n'.join(crowded + [GOOD]), '专用车供应链数据库')
        context, state = bound(doc)
        for mode in ('draft', 'chain'):
            findings = load_city_package(dict(context, _researchMode=mode), state)
            self.assertEqual(len(findings['evidence']), 4)
            self.assertEqual(findings['evidence'][0]['quote'], GOOD)
            self.assertTrue(findings['evidence'][0]['city_fact_match'])

    def test_conflicting_ranges_do_not_enter_reports_profiles_or_cross_paragraph_links(self):
        text = GOOD+'\n\n'+DISPUTED
        context, state = bound(edition(text, GOOD, '全部产品的批量交付'))
        findings = load_city_package(context, state)
        self.assertEqual([row['quote'] for row in findings['evidence']], [GOOD])
        self.assertEqual([row['quote'] for row in profile_sources(context, state)], [GOOD])
        source = findings['evidence'][0]
        self.assertEqual(findings['sources'][source['source_id']]['fulltext'], text)
        node = dict(id='n', name='专用车', sources=[{'id':source['id']}])
        link = dict(identity_quote=GOOD, product_quote=GOOD, delivery_quote=DISPUTED)
        with patch('backend.chain_dimensions.document_links', return_value=[link]) as links, \
             patch('backend.chain_dimensions._node_source_supports', return_value=True):
            self.assertEqual(_candidates([node], {source['id']:source}, findings, context), ([], {}))
            links.assert_called_once()

    def test_only_valid_new_edition_allows_empty_chain_for_public_lookup(self):
        context, state = bound(edition(OTHER, OTHER))
        with self.assertRaises(TopicReportError):
            load_city_package(context, state)
        findings = load_city_package(dict(context, _researchMode='chain'), state)
        self.assertEqual(findings['evidence'], [])
        self.assertFalse(findings['public_research']['direction_matched'])
        with self.assertRaises(TopicReportError):
            package_research(legacy_document(), '随州', '半导体芯片', 'r1', mode='chain')

    def test_supplement_uses_only_city_and_direction_and_fails_closed(self):
        for mode in ('draft', 'full'):
            research = Mock(return_value={'evidence':[]})
            audit = generate(edition(OTHER, OTHER), mode, research)
            self.assertEqual(audit['error_code'], 'city_topic_evidence_missing')
            args, kwargs = research.call_args
            self.assertEqual(args, ('随州', '专用车供应链数据平台补链'))
            self.assertEqual(set(kwargs), {'mode', 'deadline_seconds', 'progress'})
            self.assertEqual(kwargs['mode'], mode)
            self.assertEqual(kwargs['deadline_seconds'], 60)

    def test_matching_edition_works_offline_and_public_lookup_requires_originals(self):
        research = Mock()
        self.assertEqual(generate(edition(), 'draft', research)['outcome'], 'completed')
        research.assert_not_called()
        live = package_research(legacy_document(), '随州', '专用车供应链数据平台补链', 'live')
        research.return_value = live
        audit = generate(edition(OTHER, OTHER), 'draft', research)
        self.assertEqual(audit['outcome'], 'completed')
        self.assertEqual(audit['public_research']['status'], 'public_supplement')
        live['evidence'][0]['retrieval'] = 'snippet'
        self.assertEqual(generate(edition(OTHER, OTHER), 'draft', research)['error_code'],
                         'evidence_validation_failed')

    def test_alternate_url_cannot_restore_excluded_original_during_supplement(self):
        from backend.topic_chain_route import serve_topic_chain
        from test_topic_chain_route import Handler as ChainHandler
        doc = edition(OTHER+'\n\n'+DISPUTED, OTHER, '全部产品的批量交付')
        context, state = bound(doc)
        topic = context['topic']
        alternate = legacy_document()
        rows = alternate['stages']['06_supply_chain_gaps.md']['evidence']
        rows[0].update(url='https://www.suizhou.gov.cn/alternate', excerpt=OTHER+'\n\n'+DISPUTED)
        live = package_research(alternate, '随州', topic, 'live')
        self.assertEqual([r['quote'] for r in live['evidence']], [DISPUTED])
        research = Mock(return_value=live)
        self.assertEqual(generate(doc, 'draft', research)['error_code'], 'city_topic_evidence_missing')
        state['REPORTSTATE'] = {'p':dict(topic=topic, aiReportByTopic={topic:'当前方向报告'})}
        handler, audits = ChainHandler(state), []
        research.reset_mock()
        with patch('backend.topic_chain_route.require_session', return_value=handler._principal):
            serve_topic_chain(handler, dict(context, purpose='chain_map', mode='chain', stream=True),
                              complete=lambda *a:{}, audit=audits.append,
                              package_loader=load_city_package, research=research)
        research.assert_called_once()
        self.assertNotIn('basis', research.call_args.kwargs)
        self.assertEqual(audits[-1]['outcome'], 'incomplete')
        self.assertEqual(handler.writes, 0)
