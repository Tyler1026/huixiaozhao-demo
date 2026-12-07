"""Idle pacing, recovery snapshots and no-op write cost regressions."""
import contextlib
import copy
import json
import os
import unittest
from unittest.mock import Mock, patch

from backend import storage
from backend.sync_transaction import PostgresSession
from report_service.hosted import WorkerPollSchedule
from report_service.website_queue import ENGINE, WebsiteQueue


class RuntimeCostTests(unittest.TestCase):
    def test_idle_discovery_is_bounded_but_active_work_has_no_added_sleep(self):
        now = [1.0]
        schedule = WorkerPollSchedule(clock=lambda: now[0])
        cycles = monthly = 0
        while now[0] < 301:
            if schedule.monthly_due():
                monthly += 1
                schedule.monthly_checked()
            delay = schedule.delay(False)
            self.assertLessEqual(delay, 30)
            now[0] += delay
            cycles += 1
        self.assertLessEqual(cycles, 15)  # previously 150 full-snapshot cycles
        self.assertLessEqual(monthly, 6)
        self.assertEqual(schedule.delay(True), 0)
        self.assertEqual(schedule.delay(False), 2)

    def test_monthly_discovery_is_separate_from_active_part_throughput(self):
        now = [1.0]
        schedule = WorkerPollSchedule(clock=lambda: now[0])
        self.assertTrue(schedule.monthly_due())
        schedule.monthly_checked()
        for _ in range(59):
            now[0] += 1
            self.assertEqual(schedule.delay(True), 0)
            self.assertFalse(schedule.monthly_due())
        now[0] += 1
        self.assertTrue(schedule.monthly_due())

    def test_identical_write_has_no_update_snapshot_or_commit(self):
        connection, snapshot = Mock(), Mock()
        connection.cursor.return_value.fetchone.return_value = ('{"saved":true}',)
        with PostgresSession(lambda: connection, snapshot) as session:
            self.assertTrue(session.write('{"saved":true}'))
            self.assertTrue(session.write_checkpoint('{"saved":true}'))
        snapshot.assert_not_called()
        connection.commit.assert_not_called()
        self.assertFalse(any(call.args[0].startswith('UPDATE') for call in
                             connection.cursor.return_value.execute.call_args_list))

    def test_checkpoint_uses_bounded_snapshot_but_business_write_forces_recovery_point(self):
        connection, full, checkpoint = Mock(), Mock(), Mock()
        connection.cursor.return_value.fetchone.return_value = ('{}',)
        with PostgresSession(lambda: connection, full, checkpoint_snapshot=checkpoint) as session:
            self.assertTrue(session.write_checkpoint('{"progress":1}'))
            self.assertTrue(session.write('{"material":"new"}'))
        checkpoint.assert_called_once()
        full.assert_called_once()
        self.assertEqual(connection.commit.call_count, 2)

    def test_failed_snapshot_refuses_overwrite_and_releases_resources(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = ('{"original":true}',)
        with PostgresSession(lambda: connection, lambda _: False) as session:
            self.assertFalse(session.write('{"replacement":true}'))
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()
        self.assertFalse(any(call.args[0].startswith('UPDATE') for call in
                             connection.cursor.return_value.execute.call_args_list))

    def test_snapshot_does_not_transfer_the_old_payload_back_to_python(self):
        cursor = Mock()
        cursor.rowcount = 1
        self.assertTrue(storage._db_snapshot(cursor))
        cursor.fetchone.assert_not_called()
        sql = cursor.execute.call_args_list[0].args[0]
        self.assertIn('),data FROM sync_data', sql)
        self.assertNotIn('NOT EXISTS', sql)
        cursor.reset_mock()
        self.assertTrue(storage._db_checkpoint_snapshot(cursor))
        self.assertIn('NOT EXISTS', cursor.execute.call_args_list[0].args[0])

    def test_same_progress_does_not_acquire_workspace_write_lock(self):
        row = {'id': 'rroffline', 'city': '离线市', 'province': '离线省',
               'mode': 'standard', 'engine': ENGINE, 'status': 'running'}
        job = {'synthetic': False, 'status': 'running', 'current': {}, 'stages_done': 1,
               'stages_total': 16, 'parts_done': 2, 'parts_total': 80,
               'progress_at': 100, 'failure_code': None}
        WebsiteQueue._apply_progress(row, job, None)
        store, write_session = Mock(), Mock()
        store.get.return_value = job
        queue = WebsiteQueue(store, write_session)
        queue._mirror_request(row)
        write_session.assert_not_called()
        store.get.assert_called_once()

    def test_mirror_scan_uses_only_the_read_session_when_progress_has_not_changed(self):
        row = {'id': 'rroffline', 'city': '离线市', 'province': '离线省',
               'mode': 'standard', 'engine': ENGINE, 'status': 'paused'}
        job = {'synthetic': False, 'status': 'paused', 'current': {}, 'stages_done': 1,
               'stages_total': 16, 'parts_done': 2, 'parts_total': 80,
               'progress_at': 100, 'failure_code': None}
        WebsiteQueue._apply_progress(row, job, None)
        session = Mock()
        session.read.return_value = json.dumps({'REPORT_REQUESTS': [row]})
        @contextlib.contextmanager
        def read():
            yield session
        write = Mock()
        store = Mock()
        store.get.return_value = job
        WebsiteQueue(store, write, read_session=read).mirror()
        session.read.assert_called_once()
        write.assert_not_called()

    def test_policy_version_change_is_a_forced_recovery_point_even_with_same_status(self):
        row = {'id': 'rroffline', 'city': '离线市', 'province': '离线省',
               'mode': 'standard', 'engine': ENGINE, 'status': 'running',
               'executionPolicy': {'version': 1}}
        job = {'synthetic': False, 'status': 'running', 'current': {}, 'stages_done': 1,
               'stages_total': 16, 'parts_done': 2, 'parts_total': 80,
               'progress_at': 100, 'failure_code': None}
        session = Mock()
        session.read.return_value = json.dumps({'REPORT_REQUESTS': [row]})
        @contextlib.contextmanager
        def write():
            yield session
        store = Mock()
        store.get.return_value = job
        with patch('report_service.website_queue._execution_policy_view', return_value={'version': 2}):
            WebsiteQueue(store, write)._mirror_request(row)
        session.write.assert_called_once()
        session.write_checkpoint.assert_not_called()

    def test_status_transition_forces_snapshot_while_plain_progress_is_checkpointed(self):
        original = {'id': 'rroffline', 'city': '离线市', 'province': '离线省',
                    'mode': 'standard', 'engine': ENGINE, 'status': 'running'}
        job = {'synthetic': False, 'status': 'running', 'current': {}, 'stages_done': 1,
               'stages_total': 16, 'parts_done': 2, 'parts_total': 80,
               'progress_at': 100, 'failure_code': None}
        for status, checkpointed in [('running', True), ('paused', False), ('draft_ready', False)]:
            with self.subTest(status=status):
                row = copy.deepcopy(original)
                session = Mock()
                session.read.return_value = json.dumps({'REPORT_REQUESTS': [row]})
                session.write.return_value = session.write_checkpoint.return_value = True
                @contextlib.contextmanager
                def factory():
                    yield session
                store = Mock()
                store.get.return_value = dict(job, status=status)
                WebsiteQueue(store, factory)._mirror_request(row)
                self.assertEqual(session.write_checkpoint.call_count, int(checkpointed))
                self.assertEqual(session.write.call_count, int(not checkpointed))


@unittest.skipUnless(os.environ.get('HXZ_TEST_DATABASE_URL'), 'isolated PostgreSQL CI fixture only')
class RealSnapshotTests(unittest.TestCase):
    def setUp(self):
        import psycopg2
        from urllib.parse import urlsplit
        url = os.environ['HXZ_TEST_DATABASE_URL']
        self.assertIn(urlsplit(url).hostname, ('localhost', '127.0.0.1'))
        self.assertEqual(urlsplit(url).path, '/report_ci')
        self.connect = lambda: psycopg2.connect(url, connect_timeout=3)
        self.original = json.dumps({'PROJECTS': {'offline': {'kb': ['original' * 1000]}},
                                    'files': [{'b64': 'exact-original-bytes'}]})
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('CREATE TABLE IF NOT EXISTS sync_data(id INTEGER PRIMARY KEY,data TEXT NOT NULL,updated_at TIMESTAMP DEFAULT NOW())')
                cursor.execute('CREATE TABLE IF NOT EXISTS sync_history(ts BIGINT PRIMARY KEY,data TEXT NOT NULL,created_at TIMESTAMP DEFAULT NOW())')
                cursor.execute('DELETE FROM sync_history')
                cursor.execute('INSERT INTO sync_data(id,data) VALUES(1,%s) ON CONFLICT(id) DO UPDATE SET data=EXCLUDED.data', (self.original,))

    def test_progress_cadence_and_business_backup_restore_exact_original_payloads(self):
        snapshots = []
        with PostgresSession(self.connect, storage._db_snapshot,
                             checkpoint_snapshot=storage._db_checkpoint_snapshot) as session:
            for stamp in (1000, 1001, 1299, 1300):
                with patch('backend.storage.time.time', return_value=stamp):
                    self.assertTrue(session.write_checkpoint(json.dumps({'progress': stamp, 'padding': 'x' * 100})))
            with patch('backend.storage.time.time', return_value=1301):
                self.assertTrue(session.write('{"business":"edited-material"}'))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT ts,data FROM sync_history ORDER BY ts')
                snapshots = cursor.fetchall()
        self.assertEqual([row[0] for row in snapshots], [1000000, 1300000, 1301000])
        self.assertEqual(snapshots[0][1], self.original)
        self.assertEqual(json.loads(snapshots[-1][1])['progress'], 1300)

    def test_retention_stays_at_thirty_and_every_business_write_is_snapshotted(self):
        with PostgresSession(self.connect, storage._db_snapshot) as session:
            for index in range(35):
                with patch('backend.storage.time.time', return_value=2000 + index):
                    self.assertTrue(session.write(json.dumps({'material': index, 'padding': 'x' * 100})))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*),min(ts),max(ts) FROM sync_history')
                self.assertEqual(cursor.fetchone(), (30, 2005000, 2034000))

    def test_same_millisecond_business_writes_do_not_drop_recovery_points(self):
        with PostgresSession(self.connect, storage._db_snapshot) as session:
            with patch('backend.storage.time.time', return_value=3000):
                for index in range(10):
                    self.assertTrue(session.write(json.dumps({'material': index, 'padding': 'x' * 100})))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*),min(ts),max(ts) FROM sync_history')
                self.assertEqual(cursor.fetchone(), (10, 3000000, 3000009))

    def test_real_snapshot_failure_rolls_back_instead_of_overwriting_original_data(self):
        with PostgresSession(self.connect, storage._db_snapshot) as session:
            session.cursor.execute('ALTER TABLE sync_history RENAME TO cost_history_fault')
            self.assertFalse(session.write('{"replacement":"must not persist"}'))
        with self.connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT data FROM sync_data WHERE id=1')
                self.assertEqual(cursor.fetchone()[0], self.original)
                cursor.execute("SELECT to_regclass('cost_history_fault')")
                self.assertIsNone(cursor.fetchone()[0])


if __name__ == '__main__':
    unittest.main()
