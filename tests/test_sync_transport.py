import base64
import copy
import json
import unittest

from backend.auth import AuthError
from backend.sync_transport import compact_view, business_version, status_view, restore_file_payloads


def sample():
    artifact = {'kind': 'full', 'name': 'original.docx', 'sha256': 'offline-sha',
                'b64': base64.b64encode(b'original artifact' * 10000).decode()}
    return {'PROJECTS': {'team': {'city': 'city', 'reportRequestId': 'rroffline',
            'reportFiles': [copy.deepcopy(artifact)], 'kb': [{'known': ['saved original']}]}},
            'REPORT_REQUESTS': [{'id': 'rroffline', 'city': 'city', 'engine': 'full-v1',
                'status': 'running', 'done': 1, 'files': [copy.deepcopy(artifact)],
                'reportText': 'SAVED_REPORT_BODY_MARKER'}], 'RESET_GEN': 'fixture'}


class SyncTransportTests(unittest.TestCase):
    def test_compact_files_remain_downloadable_without_mutating_original(self):
        state = sample()
        original = copy.deepcopy(state)
        compact = compact_view(state)
        self.assertEqual(state, original)
        self.assertNotIn('b64', json.dumps(compact))
        self.assertIn('/api/report-file?requestId=rroffline', compact['PROJECTS']['team']['reportFiles'][0]['downloadUrl'])
        self.assertLess(len(json.dumps(compact)), len(json.dumps(state)) // 100)

    def test_progress_is_small_and_never_contains_body_knowledge_or_files(self):
        state = sample()
        state['REPORT_REQUESTS'][0].update(engineStatus='retry_wait', gapMs=100, pendingIdleMs=20)
        projected = status_view(compact_view(state))
        text = json.dumps(projected)
        self.assertNotIn('SAVED_REPORT_BODY_MARKER', text)
        self.assertNotIn('saved original', text)
        self.assertNotIn('b64', text)
        self.assertNotIn('PROJECTS', projected)
        self.assertEqual(projected['requests'][0]['done'], 1)
        self.assertEqual(projected['requests'][0]['engineStatus'], 'retry_wait')
        self.assertEqual(projected['requests'][0]['gapMs'], 100)
        self.assertEqual(projected['requests'][0]['pendingIdleMs'], 20)

    def test_progress_heartbeat_does_not_invalidate_business_but_edits_do(self):
        state = compact_view(sample())
        version = business_version(state)
        state['REPORT_REQUESTS'][0].update(done=2, step='next', status='paused', activeMs=100, failureCode='configuration')
        state.update(syncTs=100, cur='other', RAG_AUDIT=[{'ts': 1}])
        self.assertEqual(business_version(state), version)
        self.assertFalse(status_view(state, version)['changed'])
        state['PROJECTS']['team']['kb'][0]['known'].append('new verified material')
        self.assertNotEqual(business_version(state), version)

    def test_failure_diagnostic_reaches_incremental_poll_without_full_workspace_reload(self):
        state = compact_view(sample())
        version = business_version(state)
        diagnostic = {'code': 'upstream', 'stage': 'chain', 'part': '补链强链方向', 'http_status': 502}
        state['REPORT_REQUESTS'][0]['lastDiagnostic'] = diagnostic
        progress = status_view(state, version)
        self.assertFalse(progress['changed'])
        self.assertEqual(progress['requests'][0]['lastDiagnostic'], diagnostic)
        progress['requests'][0]['lastDiagnostic']['http_status'] = 503
        self.assertEqual(diagnostic['http_status'], 502)

    def test_new_jobs_publication_and_reset_invalidate_business(self):
        for change in ('new_job', 'published', 'reset', 'artifact'):
            with self.subTest(change=change):
                state = compact_view(sample())
                before = business_version(state)
                if change == 'new_job':
                    state['REPORT_REQUESTS'].append({'id': 'rrnew', 'status': 'pending'})
                elif change == 'published':
                    state['REPORT_REQUESTS'][0]['pushed'] = True
                elif change == 'artifact':
                    state['REPORT_REQUESTS'][0]['files'][0]['sha256'] = 'new-revision'
                else:
                    state['RESET_GEN'] = 'new-generation'
                self.assertNotEqual(before, business_version(state))

    def test_saving_compact_snapshot_restores_exact_original_bytes_and_metadata(self):
        saved = sample()
        incoming = compact_view(saved)
        incoming['PROJECTS']['team']['note'] = 'new note'
        restored = json.loads(restore_file_payloads(json.dumps(incoming).encode(), saved))
        self.assertEqual(restored['PROJECTS']['team']['reportFiles'], saved['PROJECTS']['team']['reportFiles'])
        self.assertEqual(restored['REPORT_REQUESTS'][0]['files'], saved['REPORT_REQUESTS'][0]['files'])
        self.assertEqual(restored['PROJECTS']['team']['note'], 'new note')

    def test_stale_or_forged_descriptors_cannot_erase_or_substitute_files(self):
        saved = sample()
        incoming = compact_view(saved)
        incoming['PROJECTS']['team']['reportFiles'][0]['sha256'] = 'wrong'
        with self.assertRaises(AuthError) as error:
            restore_file_payloads(json.dumps(incoming).encode(), saved)
        self.assertEqual(error.exception.status, 409)
        self.assertIn('b64', saved['PROJECTS']['team']['reportFiles'][0])

    def test_nested_legacy_and_historical_references_are_compacted_and_roundtrip(self):
        saved = {'huixiaozhao_kb_v1': sample(), 'REPORT_HISTORY': {'team': [sample()['PROJECTS']['team']]}}
        projected = compact_view(saved)
        self.assertNotIn('b64', json.dumps(projected))
        self.assertEqual(json.loads(restore_file_payloads(json.dumps(projected).encode(), saved)), saved)


if __name__ == '__main__':
    unittest.main()
