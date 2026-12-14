"""Offline provenance tests using the actual report binder and publisher."""
import copy
import json
import unittest

from backend.kb_context import chat_context, chat_request_context, chat_sources
from backend.kb_edits import save_edit
from backend.sync_merge import _kb_item_fp
from report_service.full_citations import bind_text
from report_service.website_queue import _chunks


FILE = '02_industry_direction.md'
URL = 'https://issuer.example/a?year=2025&item=4'
OTHER = 'https://issuer.example/other'
REF = '目标段(主导产业来源1)'
DEFINITION = '定义段(主导产业来源1：' + URL + ')'


def chunk(text, filename=FILE):
    return _chunks(text, 'rrA', filename)[0]


def fixture(*rows):
    return {'RESET_GEN': 'test', 'PROJECTS': {'p': {
        'reportRequestId': 'rrA', 'baseReportVersion': {'requestId': 'rrA'},
        'kb': [{'t': '主导产业与产业链', 'known': list(rows)}]}}}


def project(state, key='p'):
    context = chat_request_context({'projectKey': key}, state)
    selected = [row for row in context['chunks'] if row['text'].startswith('目标段')]
    return chat_sources(selected, report_corpus=context['published_chunks'])


class PublishedLinkTests(unittest.TestCase):
    def test_chat_stream_and_model_get_the_same_link_from_an_unselected_definition(self):
        from test_kb_chat_context import ChatContextHttpTests, REPLY, events
        ChatContextHttpTests.setUp(self)
        state = self.h.state()
        state['PROJECTS']['a'].update(fixture(chunk(DEFINITION), chunk('ZXREF318 ' + REF))['PROJECTS']['p'])
        self.h.replace(state)
        status, stream = ChatContextHttpTests.request(self, REPLY, 'chat', {
            'topic': '', 'question': 'ZXREF318',
            'chunks': [chunk(DEFINITION.replace(URL, OTHER))]})
        self.assertEqual(status, 200)
        sources = events(stream)[0]['sources']
        self.assertEqual([s['urls'] for s in sources], [[URL]])
        prompt = json.loads(self.h.ns['DS_OPENER'].open.call_args.args[0].data)['input'][-1]['content']
        self.assertIn(URL, prompt)
        self.assertNotIn(OTHER, stream + prompt)
        self.assertNotIn('定义段', stream + prompt)

    def test_real_publisher_expands_only_referenced_labels_without_copying_donor_prose(self):
        bound, _ = bind_text('未入选的段落【来源:1,2】\n目标段【来源:1】',
                             [{'url': URL}, {'url': OTHER}], 'industry', '主导产业')
        first, target = bound.splitlines()
        rows = _chunks(first.ljust(995, '甲') + '\n' + target, 'rrA', FILE)
        self.assertEqual(len(rows), 2)
        # Ensure the selected chunk starts with the question's matching line.
        self.assertEqual(rows[1]['text'], REF)
        state = fixture(*rows)
        before = copy.deepcopy(state)
        sources = project(state)
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['urls'], [URL])
        self.assertEqual(sources[0]['text'], REF)
        self.assertEqual(sources[0]['status'], 'unverified')
        self.assertTrue(sources[0]['traceable'])
        prompt = chat_context(sources)
        self.assertIn(URL, prompt)
        self.assertNotIn(OTHER, prompt)
        self.assertNotIn('未入选的段落', prompt)
        self.assertEqual(state, before)

    def test_only_unambiguous_matching_full_labels_and_exact_urls(self):
        rows = [chunk(DEFINITION), chunk(DEFINITION),
                chunk('目标段(主导产业来源1；上下游关联来源1；主导产业来源10；主导产业来源1)'),
                chunk('目标段 来源[1] 【来源:1】 (来源1) (主导产业来源1亿元) (主导产业来源1·0123456789abcdef)')]
        sources = project(fixture(*rows))
        self.assertEqual([s['urls'] for s in sources], [[URL], []])
        for bad in (OTHER, URL + '&extra=1', 'javascript:alert', 'https://user:pw@issuer.example/a'):
            with self.subTest(bad=bad):
                conflict = chunk(DEFINITION.replace(URL, bad))
                self.assertFalse(project(fixture(*rows, conflict))[0]['traceable'])

    def test_existing_inline_url_and_labels_inside_link_paths(self):
        embedded = OTHER + '/(主导产业来源1)'
        sources = project(fixture(chunk(DEFINITION),
            chunk('目标段(主导产业来源2：' + OTHER + ')后文（主导产业来源1）'),
            chunk('目标段 ' + embedded)))
        self.assertEqual([s['urls'] for s in sources], [[OTHER, URL], [embedded]])

    def test_current_report_project_file_and_original_rows_required(self):
        for change in ({'sourceFile': '03_competition.md', 'cite': '03_competition.md'},
                       {'reportRequestId': 'rrB'}, {'reportRequestId': ''}, {'projectKey': 'other'},
                       {'origin': 'user'}, {'nature': 'fix'}, {'originalId': 'upload'},
                       {'_kbUserEdited': True}, {'correction': {}}, {'pending': True},
                       {'deleted': True}, {'parseFailed': True}):
            with self.subTest(change=change):
                state = fixture(dict(chunk(DEFINITION), **change), chunk(REF))
                self.assertEqual(project(state)[0]['urls'], [])
        state = fixture(chunk(DEFINITION), chunk(REF))
        state['PROJECTS']['p']['baseReportVersion']['requestId'] = 'rrB'
        self.assertEqual(project(state)[0]['urls'], [])
        state = fixture(chunk(DEFINITION))
        state['PROJECTS']['child'] = dict(fixture(chunk(REF))['PROJECTS']['p'], workspaceId='p')
        self.assertEqual(project(state, 'child')[0]['urls'], [])

    def test_edits_tombstones_and_uploads_cannot_define_or_inherit_links(self):
        for index in (0, 1):
            state = fixture(chunk(DEFINITION), chunk(REF))
            original = state['PROJECTS']['p']['kb'][0]['known'][index]
            state['KB_ITEM_TOMBS'] = {'p': {'0': {_kb_item_fp(original): 1}}}
            self.assertFalse(any(s['urls'] for s in project(state)))
            del state['KB_ITEM_TOMBS']
            save_edit({'projectKey': 'p', 'sectionIndex': 0, 'sectionTitle': '主导产业与产业链',
                       'baseReportVersion': {'requestId': 'rrA'}, 'sourceIndex': index,
                       'sourceItem': original, 'editId': None, 'expectedRevision': 0,
                       'resetGen': 'test', 'text': original['text'] + '已修改'},
                      state, {'scope': 'admin', 'user': 'offline'}, now_ms=1)
            self.assertEqual(project(state)[0]['urls'], [])
        state = fixture(chunk(REF))
        state['KB_FILE_CHUNKS'] = {'p': [chunk(DEFINITION)]}
        self.assertEqual(project(state)[0]['urls'], [])
        state = fixture(chunk(DEFINITION))
        state['KB_FILE_CHUNKS'] = {'p': [chunk(REF)]}
        self.assertEqual(project(state)[0]['urls'], [])

    def test_enterprise_call_scope_and_keyless_client_isolation(self):
        filename = '05a_target_enterprises_dir1.md'
        bound, frame = bind_text('定义段【来源:1】\n目标段【来源:1】', [{'url': URL}],
                                 'enterprises_1', '候选池')
        first, second = bound.splitlines()
        rows = [chunk(first, filename), chunk(second, filename),
                chunk('目标段(候选池来源1)', filename),
                chunk(second.replace(frame['scope_sha256'][:16], '0' * 16), filename)]
        self.assertEqual([s['urls'] for s in project(fixture(*rows))], [[URL], [], []])
        context = chat_request_context({'chunks': rows, 'published_chunks': rows}, {})
        self.assertEqual(chat_sources([rows[1]], report_corpus=context.get('published_chunks', ()))[0]['urls'], [])
        self.assertEqual(chat_sources([rows[1]])[0]['urls'], [])
