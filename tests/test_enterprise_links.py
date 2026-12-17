"""End-to-end state transitions for the admin enterprise view (no remote calls)."""
import copy
import json
import unittest

from backend.access_control import guard_sync, scoped_sync_view
from backend.auth import AuthError
from backend.docking_actions import apply_docking_action
from backend.evidence_grounding import resource_review_preview, review_and_push
from backend.industry_demands import create_industry_demand
from backend.sync_route import SyncDependencies, handle_sync
from tests.test_direct_industry_demands import Handler, PRINCIPAL, request, state
from tests.test_docking_actions import ADMIN, action, workflow
from tests.test_resource_match_review import resource_fixture
from tests.test_funnel_match_review import fixture


def manual(cid='same-clue', **extra):
    return dict({'id': cid, 'name': '甲公司', 'kind': '滤器', 'region': '江阴',
                 'source': 'manual_entry', 'status': 'manual_entry', 'tone': 'slate',
                 'sourceURL': 'https://company.example/about', 'reason': '业务适配待核'}, **extra)


class EnterpriseLinksTests(unittest.TestCase):
    def setUp(self):
        self.data = state()
        self.key = create_industry_demand(request(), self.data, PRINCIPAL)['projectKey']

    def sync(self, delta, actor=PRINCIPAL):
        raw = guard_sync(json.dumps(delta).encode(), self.data, actor)
        def save(contents):
            self.data = json.loads(contents)
            return True
        deps = SyncDependencies(True, lambda: json.dumps(self.data), save, 'unused', lambda: None, lambda v: v)
        handler = Handler()
        handle_sync(handler, raw, deps)
        self.assertTrue(handler.result()['ok'], handler.result())

    def insert(self, *clues):
        self.sync({'PROJECTS': {self.key: {'clues': list(clues)}}})

    def test_manual_follow_verify_stage_and_replay(self):
        self.insert(manual(), manual('two'))
        before = copy.deepcopy(self.data['OPS_ENT'])
        self.assertEqual(len(before), 2)
        self.assertNotEqual(before[0]['id'], before[1]['id'])
        self.assertEqual(before[0]['tags'], ['客户录入', '滤器', '江阴'])
        self.assertTrue(before[0]['linkedOnly'])
        self.assertEqual((before[0]['gap'], before[0]['note']), ('', ''))
        self.assertEqual(before[0]['demandLinks'][0]['events'][0]['note'], '业务适配待核')
        self.assertEqual(before[0]['demandLinks'][0]['linkedBy'], 'client')
        self.assertEqual(before[0]['matches'], [])
        self.assertFalse(before[0]['demandLinks'][0]['pushed'])
        self.assertEqual(before[0]['demandLinks'][0]['sourceURL'], 'https://company.example/about')
        result = apply_docking_action(action(self.key), self.data, PRINCIPAL)
        self.assertNotIn('enterpriseUpdates', result)
        self.assertNotIn('OPS_ENT', scoped_sync_view(self.data, PRINCIPAL))
        follow = action(self.key, 'call-client', 'save_log', clueId='same-clue', record={'type': 'call', 'note': '待回访'})
        for _ in range(2):
            apply_docking_action(follow, self.data, PRINCIPAL)
        apply_docking_action(workflow(self.key, status='processing', owner='运营', nextStep='确认产品', note='受理'), self.data, ADMIN)
        review = workflow(self.key, 'review_verification', 'review-one', status='completed', outcome='further_contact',
                          note='建议约谈', evidence='产品目录')
        review['clueId'] = 'same-clue'
        apply_docking_action(review, self.data, ADMIN)
        result = apply_docking_action(workflow(self.key, 'advance_stage', 'new-stage', target=5, note='跟进'), self.data, ADMIN)
        self.assertEqual(result['enterpriseUpdates'], self.data['OPS_ENT'])
        one, two = [row['demandLinks'][0] for row in result['enterpriseUpdates']]
        self.assertEqual((one['stage'], one['owner'], one['contactCount']), (5, '运营', 1))
        self.assertEqual(one['verificationOutcome'], 'further_contact')
        self.assertEqual(one['verificationReply'], '建议约谈')
        self.assertEqual({v['kind'] for v in one['events']}, {'manual_entry', 'verification_request', 'contact_log',
                                                           'review_demand', 'review_verification', 'advance_stage'})
        self.assertFalse(any('files' in event for event in one['events']))
        self.assertEqual((two['stage'], two['verificationStatus'], two['contactCount']), (5, 'pending', 0))
        self.assertNotIn('待回访', json.dumps(two, ensure_ascii=False))
        self.assertEqual(self.data['OPS_ENT'][0]['investment_intent'], 'unknown')
        self.sync({'OPS_ENT': before}, ADMIN)
        self.assertEqual(self.data['OPS_ENT'], result['enterpriseUpdates'])

    def test_admin_projection_backfills_old_records_without_mutating_source(self):
        self.data['PROJECTS'][self.key]['clues'] = [manual(sourceURL='javascript:alert(1)')]
        before = copy.deepcopy(self.data)
        projected = scoped_sync_view(self.data, ADMIN)
        self.assertEqual(self.data, before)
        self.assertEqual(projected['OPS_ENT'][0]['sourceURL'], '')
        self.sync({'PROJECTS': {self.key: {'clues': [manual(sourceURL='javascript:alert(1)')]}}})
        self.assertEqual(projected['OPS_ENT'], self.data['OPS_ENT'])
        foreign = {'scope': 'project', 'user': 'other', 'projectKeys': ['q'], 'projKey': 'q'}
        self.assertNotIn(self.key, scoped_sync_view(self.data, foreign)['PROJECTS'])
        self.assertNotIn('OPS_ENT', scoped_sync_view(self.data, foreign))

    def test_same_clue_id_under_sibling_demand_never_inherits_review(self):
        key2 = create_industry_demand(dict(request(), requestId='a-second-request'), self.data, PRINCIPAL)['projectKey']
        self.sync({'PROJECTS': {self.key: {'clues': [manual()]}, key2: {'clues': [manual()]}}})
        apply_docking_action(action(self.key), self.data, PRINCIPAL)
        one, two = self.data['OPS_ENT']
        self.assertNotEqual(one['id'], two['id'])
        self.assertEqual(one['demandLinks'][0]['verificationStatus'], 'requested')
        self.assertEqual(two['demandLinks'][0]['verificationStatus'], 'pending')

    def test_claim_and_delete_keep_resource_metadata_and_clear_retired_link(self):
        self.insert(manual())
        row = self.data['OPS_ENT'][0]
        self.sync({'OPS_ENT': [dict(row, linkedOnly=False, tags=['人工标签'], note='运营笔记')]}, ADMIN)
        edited = self.data['OPS_ENT'][0]
        self.assertTrue(edited['linkedOnly'])
        self.assertNotEqual(edited['entityRevision'], row['entityRevision'])
        self.sync({'OPS_ENT': [row], 'PROJECTS': {self.key: {'clues': [manual()]}}}, ADMIN)
        self.insert(manual(region='昆山', reason='客户新资料'))
        edited = self.data['OPS_ENT'][0]
        self.assertEqual((edited['tags'], edited['note'], edited['region']), (['人工标签'], '运营笔记', '昆山'))
        patch = dict(edited, linkedOnly=False, promoteConfirmed=True)
        patch.pop('demandLinks')
        self.sync({'OPS_ENT': [patch]}, ADMIN)
        self.assertFalse(self.data['OPS_ENT'][0]['linkedOnly'])
        with self.assertRaises(AuthError):
            self.insert(manual(name='另一家企业'))
        self.sync({'PROJECTS': {'p': {}}, 'DELETED_PROJECTS': [self.key]}, ADMIN)
        self.assertEqual(self.data['OPS_ENT'][0]['demandLinks'], [])
        self.assertEqual(self.data['OPS_ENT'][0]['tags'], ['人工标签'])

    def test_claim_same_name_requires_specific_current_target_and_retains_its_fields(self):
        self.data['OPS_ENT'] = [{'id': 'a', 'name': '甲公司', 'tags': ['原档案']},
                                {'id': 'b', 'name': '乙公司'}]
        self.insert(manual(), manual('another'))
        first, second = self.data['OPS_ENT'][-2:]
        def claim(row, target):
            self.sync({'OPS_ENT': [dict(row, linkedOnly=False, promoteConfirmed=True, promoteTargetId=target)]}, ADMIN)
        for rid in ('missing', second['id'], 'b'):
            with self.assertRaises(AuthError):
                claim(first, rid)
        claim(first, 'a')
        self.assertEqual(len(self.data['OPS_ENT']), 3)
        target = next(e for e in self.data['OPS_ENT'] if e['id'] == 'a')
        self.assertEqual(target['tags'], ['原档案'])
        self.assertEqual(target['demandLinks'][0]['clueId'], 'same-clue')
        with self.assertRaises(AuthError):
            claim(second, 'a')
        apply_docking_action(action(self.key), self.data, PRINCIPAL)
        self.assertEqual(target['demandLinks'][0]['verificationStatus'], 'requested')
        self.sync({'DELETED_OPS_ENT': ['a']}, ADMIN)
        self.assertFalse(any(e['id'] in ('a', first['id']) for e in self.data['OPS_ENT']))

    def test_tombstones_prevent_recreation_and_stale_clients(self):
        self.insert(manual(), manual('another'))
        stale = copy.deepcopy(self.data)
        rid = stale['OPS_ENT'][0]['id']
        self.sync({'DELETED_OPS_ENT': [rid]}, ADMIN)
        self.sync({'PROJECTS': {'p': {}}, 'DELETED_CLUES': [self.key+'::another']})
        self.sync(stale, ADMIN)
        self.assertEqual(self.data['OPS_ENT'], [])

    def test_client_cannot_issue_reviews_or_bind_resources(self):
        self.data['OPS_ENT'] = [{'id': 'an-id', 'name': '甲公司'}]
        for bad in (manual(sourceResourceId='an-id'), manual(review={'actor': 'admin'}),
                    manual('f_review_1234', sourceResourceId='an-id')):
            with self.assertRaises(AuthError):
                self.insert(bad)
        self.insert(manual(manualEntry={'actor': 'ops', 'at': 1}))
        self.assertEqual(self.data['OPS_ENT'][1]['demandLinks'][0]['linkedBy'], 'client')
        self.assertNotIn('demandLinks', self.data['OPS_ENT'][0])
        with self.assertRaises(AuthError):
            self.sync({'OPS_ENT': self.data['OPS_ENT']})

    def test_funnel_skip_and_retry_reports_only_actual_deliveries(self):
        self.data, body, _ = fixture()
        project = self.data['PROJECTS']['p']
        candidate = project['funnel']['companies'][0]
        project['clues'] = [manual()]
        skipped = review_and_push(body, self.data, 'admin')
        self.assertEqual(skipped['skipReasons'], {'甲公司': 'duplicate'})
        self.assertEqual(candidate['skipReason'], 'duplicate')
        self.assertFalse(project['funnel']['pushed'])
        self.assertNotIn('OPS_ENT', self.data)
        project['clues'] = []
        candidate.update(kind='核电换热器', region='并无此地')
        added = review_and_push(body, self.data, 'admin')
        cid = candidate['deliveredClueId']
        self.assertEqual(added['deliveredClueIds'], {'甲公司': cid})
        self.assertNotIn('skipReason', candidate)
        self.assertEqual(review_and_push(body, self.data, 'admin')['deliveredClueIds'], {'甲公司': cid})
        self.assertEqual(len(self.data['OPS_ENT']), 1)
        profile = self.data['OPS_ENT'][0]
        self.assertEqual((profile['source'], profile['kind'], profile['region']), ('ai_funnel', '核电换热器', ''))
        self.assertTrue(profile['demandLinks'][0]['pushed'])
        self.assertTrue(profile['linkedOnly'])
        with self.assertRaises(AuthError):
            resource_review_preview(dict(body, resourceIds=[profile['id']]), self.data)
        candidate.pop('deliveredClueId')
        self.assertEqual(scoped_sync_view(self.data, ADMIN)['PROJECTS']['p']['funnel']['companies'][0]['deliveredClueId'], cid)
        self.data['DELETED_CLUES'] = ['p::' + cid]
        self.assertEqual(review_and_push(body, self.data, 'admin')['skipReasons'], {'甲公司': 'removed'})
        self.assertEqual(candidate['skipReason'], 'removed')
        self.assertNotIn('deliveredClueId', candidate)
        self.assertEqual(self.data['OPS_ENT'], [])

    def test_resource_receipts_preserve_unrelated_history_and_reject_hijacking(self):
        self.data, body, _ = resource_fixture()
        row = self.data['OPS_ENT'][0]
        historical = {'projKey': 'historic', 'city': '其他区', 'pushed': True, 'matchBasis': '往期资料'}
        row['matches'] += [copy.deepcopy(historical), {'projKey': 'p', 'city': '闵行区', 'matchBasis': '原依据'}]
        self.data['OPS_ENT'].append({'id': 'other', 'name': '甲公司'})
        review_and_push(body, self.data, 'admin')
        self.assertEqual(row['matches'][-1]['matchBasis'], '原依据')
        self.assertIn(historical, row['matches'])
        saved = copy.deepcopy(self.data['PROJECTS']['p']['clues'][0])
        changed = dict(saved, sourceResourceId='other')
        self.sync({'PROJECTS': {'p': {'clues': [changed]}}}, ADMIN)
        self.assertEqual(self.data['PROJECTS']['p']['clues'][0], saved)
        self.assertNotIn('demandLinks', self.data['OPS_ENT'][-1])
        self.assertIn(historical, self.data['OPS_ENT'][0]['matches'])
        self.assertEqual(self.data['OPS_ENT'][0]['matches'][-1]['matchBasis'], '原依据')
        self.sync({'PROJECTS': {'p': {}}, 'DELETED_CLUES': ['p::'+saved['id']]}, ADMIN)
        self.assertIn(historical, self.data['OPS_ENT'][0]['matches'])
        self.assertFalse(any(m.get('pushed') and m.get('projKey') == 'p' for m in self.data['OPS_ENT'][0]['matches']))
        self.sync({'PROJECTS': {'p': {'clues': [saved]}}}, ADMIN)
        self.assertEqual(self.data['PROJECTS']['p']['clues'], [])


if __name__ == '__main__':
    unittest.main()
