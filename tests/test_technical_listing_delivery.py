"""Anonymous calls stay separate throughout the delivery and handoff contracts."""
import json
import unittest

from backend.auth import AuthError
from backend.chain_identity import chain_input_identity, identity_json
from backend.city_report_evidence import package_research
from backend.industry_demands import create_industry_demand
from backend.topic_reports import build_report
from report_service.city_delivery import _evidence
from report_service.city_facts import review
from tests.test_city_facts import document, model, proposal
from tests.test_industry_demands import PRINCIPAL
from tests.test_technical_listings import DETAIL, TASK, TITLE, TOPIC, URL, original

INFO = dict(city='常州市', province='江苏省', version=1, id='example')
CONTEXT = dict(city=INFO['city'], topic=TOPIC)
STAT = '2024年，常州市薄膜涂布设备行业工业总产值为121.2亿元。'
BACKGROUND = '常州市薄膜涂布设备试验场完成设备调试，试点开展薄膜材料生产工艺检验，对关键技术进行测试。'


def delivery(status, *, partial=False):
    doc = document(STAT + '常州市持续建设薄膜涂布设备产业园，推进产业提质增效，试点打造设备产业公共技术服务中心，完善配套研发设施。',
                   url='https://www.changzhou.gov.cn/industry', title='常州市统计公报')
    claim = proposal(doc, STAT, topic='产业基础', subject=INFO['city'], location=INFO['city'],
                     predicate='薄膜涂布设备行业工业总产值', value='121.2亿元', period='2024年')
    facts = review([claim], [doc], INFO['province'], INFO['city'], model)
    docs = [doc]
    if status:
        # Preserve the same old exclusion for pending and conflicting calls.
        text = DETAIL.replace('2025-06-30', '2099-06-30')
        if partial:
            text = text.replace('产品可能应用于新能源汽车。', '\n\n' + BACKGROUND + '\n\n')
        row = original(text)
        row['text'] = row.pop('excerpt')
        del row['excludedRanges'], row['conflictRanges']
        docs.append(row)
        blocked = [text[:text.index(BACKGROUND)], TASK] if partial else [text]
        for quote in blocked:
            start = text.index(quote)
            facts.append(dict(status=status, evidence=[dict(doc_id=row['id'], start=start,
                                                            end=start + len(quote), quote=quote)]))
    return json.loads(_evidence(INFO, dict(facts=facts), docs))


def generate(status, phase):
    research = package_research(delivery(status), INFO['city'], TOPIC, 'r',
                                mode='draft' if phase == 1 else 'full')
    prompts = []

    def complete(*args):
        prompts.append(args)
        return dict(basis=[research['evidence'][0]['id']])

    report = build_report(CONTEXT, research, phase, complete)
    return research, report, prompts


class TechnicalListingDeliveryTests(unittest.TestCase):
    def test_only_in_full_report_and_never_in_prompts_or_cited_evidence(self):
        for phase in (1, 2):
            baseline, expected, expected_prompts = generate(None, phase)
            research, result, prompts = generate('pending', phase)
            self.assertEqual(research['evidence'], baseline['evidence'])
            self.assertEqual(research['sources'], baseline['sources'])
            self.assertEqual(result['sources'], expected['sources'])
            self.assertEqual(result['analysis']['priorities'], expected['analysis']['priorities'])
            self.assertEqual(result['analysis']['direction_generation'], expected['analysis']['direction_generation'])
            self.assertTrue(prompts)
            self.assertEqual(prompts, expected_prompts)
            self.assertNotIn(TASK, str(prompts))
            if phase == 1:
                self.assertFalse(result['analysis'].get('technical_listings'))
                self.assertEqual(result['text'], expected['text'])
                continue
            item, = result['analysis']['technical_listings']
            self.assertEqual(item['task'], TASK)
            self.assertEqual(item['status'], 'pending_verification')
            main, tail = result['text'].split('## 待核实技术线索')
            calls, refs = tail.split('## 参考文献')
            for value in (TASK, TITLE, URL, '2099-06-30', '常州市'):
                self.assertIn(value, calls)
            self.assertNotIn(TASK, main + refs)
            self.assertNotIn(URL, main + refs)
            self.assertNotRegex(result['text'], r'甲乙|¥20万')

    def test_public_background_remains_citable_but_adjacent_blocked_task_is_never_prompted(self):
        package = delivery('pending', partial=True)
        for phase, mode in enumerate(('draft', 'full'), 1):
            research = package_research(package, INFO['city'], TOPIC, 'r', mode=mode)
            quotes = [row['quote'] for row in research['evidence'] if row['url'] == URL]
            self.assertEqual(quotes, [BACKGROUND])
            prompts = []
            plan = dict(basis=[row['id'] for row in research['evidence']])
            result = build_report(CONTEXT, research, phase, lambda *args: prompts.append(args) or plan)
            self.assertIn(BACKGROUND, str(prompts))
            self.assertNotIn(TASK, str(prompts))
            self.assertNotIn('甲乙', str(prompts))
            self.assertEqual(TASK in result['text'], phase == 2)

    def test_conflict_is_excluded_even_from_pending_calls(self):
        research, result, _ = generate('conflict', 2)
        self.assertFalse(research.get('technical_listings'))
        self.assertFalse(result['analysis'].get('technical_listings'))
        self.assertNotIn('## 待核实技术线索', result['text'])
        self.assertNotIn(TASK, result['text'])

    def test_submitting_call_as_reviewed_suggestion_fails_without_writes(self):
        _, result, _ = generate('pending', 2)
        item, = result['analysis']['technical_listings']
        saved = dict(topic=TOPIC, reportText=result['text'], sources=result['sources'],
                     analysis=result['analysis'])
        state = dict(PROJECTS={'p': dict(CONTEXT, id='p', workspaceId='p', kb=[])},
                     REPORTSTATE={'p': dict(topic=TOPIC, phase=2, text=result['text'],
                                            phaseByTopic={TOPIC: 2}, aiReportByTopic={TOPIC: result['text']},
                                            researchByTopic={TOPIC: saved})}, DEMANDS=[])
        forged = dict(focus=item['title'], scope='project', reason=item['task'],
                      action='请联系', comparison='待核实', evidence_ids=[item['id']])
        body = dict(projectKey='p', topic=TOPIC, priority=forged,
                    sourceIdentity=identity_json(chain_input_identity(state, 'p', TOPIC)),
                    reportMetadataIdentity=identity_json(saved),
                    demand=dict(title=item['title'], description=item['task']))
        with self.assertRaises(AuthError) as raised:
            create_industry_demand(body, state, PRINCIPAL)
        self.assertEqual(raised.exception.code, 'priority_not_found')
        self.assertFalse(state['DEMANDS'])
        self.assertEqual(list(state['PROJECTS']), ['p'])
