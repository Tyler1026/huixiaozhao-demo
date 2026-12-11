import copy
import io
import json
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from backend.auth import AuthError
from backend.report_archive import change_archive, handle_archive
from backend.sync_transport import business_version, compact_view, status_view
from report_service.website_queue import WebsiteQueue, fence_updates, website_report_for_admin


class ReportArchiveTests(unittest.TestCase):
    def setUp(self):
        self.admin = {'scope': 'admin', 'user': '验收管理员'}
        self.rows = [dict(id='rrold1', engine='full-v1', city='湖州市', province='浙江省',
                         ts=1796900000000, status='draft_ready'),
                     dict(id='rrold2', engine='full-v1', city='苏州', province='江苏',
                          ts=1796100000000, status='cancelled'),
                     dict(id='rrkeep', engine='full-v1', city='湖州市', province='浙江省',
                          ts=1796910000000, status='done', files=[{'b64': 'original'}]),
                     dict(id='rrpublished', engine='full-v1', city='苏州', province='江苏',
                          ts=1795000000000, status='done', pushed=True, chunks=186)]
        self.state = {'REPORT_REQUESTS': self.rows, 'PROJECTS': {'p': {'kb': ['original knowledge']}},
                      'CITY_WORKSPACES': {'湖州': {'monthlyReportEnabled': True}}}
        self.store = Mock()
        self.store.policy_status.side_effect = [{'status': 'draft_ready'}, {'status': 'cancelled'}]

    def body(self, rows=None, archived=True):
        return {'archived': archived, 'items': [
            {**{k: r[k] for k in ('id', 'city', 'province', 'ts', 'status')}, 'version': r.get('archiveVersion', 0)}
            for r in (self.rows[:2] if rows is None else rows)]}

    def test_exact_selection_keeps_completed_reports_knowledge_schedules_and_original_rows(self):
        original = copy.deepcopy(self.state)
        receipt = change_archive(self.body(), self.state, self.admin, self.store, now=10)
        self.assertTrue(receipt['ok'])
        self.assertEqual(self.rows[2:], original['REPORT_REQUESTS'][2:])
        self.assertEqual(self.state['PROJECTS'], original['PROJECTS'])
        self.assertEqual(self.state['CITY_WORKSPACES'], original['CITY_WORKSPACES'])
        self.assertEqual(len(self.rows), 4)
        self.assertTrue(all(r['archived'] and r['archiveVersion'] == 1 for r in self.rows[:2]))
        self.assertEqual(self.rows[0]['archiveHistory'][0]['by'], self.admin['user'])

    def test_retry_is_idempotent_restore_is_available_and_stale_archive_cannot_reapply(self):
        first = self.body()
        change_archive(first, self.state, self.admin, self.store)
        change_archive(first, self.state, self.admin, self.store)
        self.assertEqual(len(self.rows[0]['archiveHistory']), 1)
        restore = self.body(archived=False)
        change_archive(restore, self.state, self.admin, self.store)
        change_archive(restore, self.state, self.admin, self.store)
        self.assertFalse(self.rows[0]['archived'])
        self.assertEqual(self.rows[0]['archiveVersion'], 2)
        with self.assertRaises(AuthError):
            change_archive(first, self.state, self.admin, self.store)

    def test_batch_precondition_failure_never_partially_mutates(self):
        for field, value in [('id', 'rrmissing'), ('city', '随州'), ('province', '湖北'),
                             ('ts', 0), ('status', 'done'), ('version', 4)]:
            with self.subTest(field=field):
                self.setUp()
                body = self.body(); body['items'][1][field] = value
                original = copy.deepcopy(self.state)
                with self.assertRaises(AuthError):
                    change_archive(body, self.state, self.admin, self.store)
                self.assertEqual(self.state, original)

    def test_complete_published_running_pending_and_publication_in_progress_are_protected(self):
        for extra in [dict(status='done'), dict(pushed=True), dict(pushRequested=True),
                      dict(status='running'), dict(status='pending'), dict(files=[{'kind': 'full'}])]:
            with self.subTest(extra=extra):
                row = {**self.rows[0], **extra}
                with self.assertRaises(AuthError):
                    change_archive(self.body([row]), {'REPORT_REQUESTS': [row]}, self.admin, self.store)
                self.assertNotIn('archived', row)

    def test_stale_website_draft_cannot_hide_resumed_native_job(self):
        self.store.policy_status.side_effect = None
        self.store.policy_status.return_value = {'status': 'queued'}
        with self.assertRaises(AuthError):
            change_archive(self.body([self.rows[0]]), self.state, self.admin, self.store)
        self.assertNotIn('archived', self.rows[0])

    def test_member_and_ambiguous_or_duplicate_selections_are_rejected(self):
        with self.assertRaises(AuthError):
            change_archive(self.body(), self.state, {'scope': 'user', 'user': 'client'}, self.store)
        for body in [dict(archived='true', items=[]), self.body([self.rows[0], self.rows[0]])]:
            with self.assertRaises(AuthError):
                change_archive(body, self.state, self.admin, self.store)
        self.rows.append(copy.deepcopy(self.rows[0]))
        with self.assertRaises(AuthError):
            change_archive(self.body([self.rows[0]]), self.state, self.admin, self.store)

    def test_polling_preserves_archive_and_old_sync_cannot_erase_it(self):
        stale = copy.deepcopy(self.state)
        before = business_version(compact_view(self.state))
        change_archive(self.body(), self.state, self.admin, self.store)
        poll = status_view(compact_view(self.state), before)
        self.assertTrue(poll['changed'])
        self.assertTrue(poll['requests'][0]['archived'])
        fenced = json.loads(fence_updates(json.dumps(stale).encode(), self.state))
        self.assertEqual(fenced['REPORT_REQUESTS'][0], self.rows[0])
        with self.assertRaises(AuthError):
            website_report_for_admin(self.state, self.rows[0]['id'])
        q = WebsiteQueue(self.store, Mock())
        q._mirror_request(self.rows[0])
        self.store.get.assert_not_called()

    def test_http_reauth_commit_failure_and_cross_site_denial(self):
        saved = json.dumps(self.state)
        h = Mock(); h.headers = {'Host': 'example.test'}; h.wfile = io.BytesIO()
        session = Mock(); session.read.return_value = saved; session.write.return_value = False
        @contextmanager
        def factory(): yield session
        with patch('backend.report_archive.require_session', return_value=self.admin) as auth:
            handle_archive(h, json.dumps(self.body()).encode(), factory, {}, self.store)
            auth.assert_called_once()
        self.assertEqual(h.send_response.call_args.args[0], 503)
        h.headers['Sec-Fetch-Site'] = 'cross-site'
        with patch('backend.report_archive.require_session') as auth:
            handle_archive(h, b'{}', factory, {}, self.store)
            auth.assert_not_called()
        self.assertEqual(h.send_response.call_args.args[0], 403)


if __name__ == '__main__': unittest.main()
