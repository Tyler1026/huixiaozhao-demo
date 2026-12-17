"""Withdrawn direct request IDs cannot start another intake after a lost reply."""
import copy
import json
import os
import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from backend.access_control import guard_sync, scoped_sync_view
from backend.auth import AuthError
from backend.industry_demands import create_industry_demand
from backend.sync_route import SyncDependencies
from backend.sync_transaction import PostgresSession, handle_sync_serialized
from tests.test_auth_http import HttpFixture
from tests.test_direct_industry_demands import Handler, PRINCIPAL, request, state


class DirectDemandWithdrawalTests(unittest.TestCase):
    def test_file_http_two_members_withdraw_then_retry_and_explicit_resubmit(self):
        with HttpFixture() as http:
            http.ns['audit_log'] = lambda row: None
            owner, _ = http.register('demand-owner')
            teammate, _ = http.register('demand-colleague')
            admin = http.admin()

            def post(actor, route, body, expected=200):
                status, _, raw = http.request('POST', '/api/' + route, body, cookie=actor)
                self.assertEqual(status, expected, raw)
                return json.loads(raw)

            body = dict(request(), projectKey='project-a')
            created = post(owner, 'industry-demand', body)
            key = created['projectKey']
            self.assertFalse(post(owner, 'industry-demand', body)['created'])
            remove = {'PROJECTS': {'project-a': http.state()['PROJECTS']['project-a']},
                      'DELETED_PROJECTS': [key], 'DEMANDS': []}
            self.assertTrue(post(teammate, 'sync', remove)['ok'])
            saved = http.state()
            self.assertNotIn(key, saved['PROJECTS'])
            self.assertEqual(saved['DEMANDS'], [])
            for actor in (owner, teammate):
                for text in (body['demand']['title'], '另一标题'):
                    replay = dict(body, demand=dict(body['demand'], title=text))
                    result = post(actor, 'industry-demand', replay, 409)
                    self.assertEqual(result['error'], 'demand_withdrawn')
                    self.assertIn('已撤回', result['message'])
            self.assertEqual(http.state()['DEMANDS'], [])
            self.assertTrue(post(admin, 'sync', {'PROJECTS': remove['PROJECTS']})['ok'])
            self.assertEqual(post(owner, 'industry-demand', body, 409)['error'], 'demand_withdrawn')
            fresh = post(owner, 'industry-demand', dict(body, requestId='direct:fresh'))
            self.assertTrue(fresh['created'])
            self.assertNotEqual(fresh['projectKey'], key)
            self.assertEqual(post(owner, 'industry-demand', body, 409)['error'], 'demand_withdrawn')
            self.assertEqual([d['projKey'] for d in http.state()['DEMANDS']], [fresh['projectKey']])

    def test_database_transaction_keeps_only_server_owned_workspace_digest(self):
        data = state()
        body = request()
        key = create_industry_demand(body, data, PRINCIPAL)['projectKey']
        # Exercise the real PostgreSQL session and merge code with an in-memory cursor.
        conn = Mock()
        cursor = conn.cursor.return_value
        cursor.fetchone.return_value = (json.dumps(data),)
        handler = Handler()
        payload = {'PROJECTS': {'p': data['PROJECTS']['p']}, 'DELETED_PROJECTS': [key]}
        handle_sync_serialized(handler, json.dumps(payload).encode(),
            SyncDependencies(True, None, None, 'unused', None, lambda x: x),
            transaction=lambda: PostgresSession(lambda: conn, lambda _: None),
            guard=lambda raw, snapshot: guard_sync(raw, snapshot, PRINCIPAL))
        self.assertTrue(handler.result()['ok'])
        conn.commit.assert_called_once()
        writes = [c.args[1][0] for c in cursor.execute.call_args_list if c.args[0].startswith('UPDATE sync_data')]
        self.assertEqual(len(writes), 1)
        saved = json.loads(writes[0])
        field = 'WITHDRAWN_DIRECT_REQUESTS'
        self.assertEqual(len(saved[field]), 1)
        self.assertRegex(next(iter(saved[field])), r'^[a-f0-9]{64}$')
        self.assertNotIn(body['requestId'], writes[0])
        for value in body['demand'].values():
            self.assertNotIn(value, writes[0])
        for actor in (PRINCIPAL, {'scope': 'admin', 'user': 'operator'}):
            self.assertNotIn(field, scoped_sync_view(saved, actor))
            with self.assertRaises(AuthError) as rejected:
                guard_sync(json.dumps({field: {}}).encode(), saved, actor)
            self.assertEqual(rejected.exception.code, 'protected_field')
        before = copy.deepcopy(saved)
        with self.assertRaises(AuthError) as denied:
            create_industry_demand(body, saved, PRINCIPAL)
        self.assertEqual(denied.exception.code, 'demand_withdrawn')
        self.assertEqual(saved, before)
        other = dict(PRINCIPAL, projKey='q', projectKeys=['q'])
        self.assertTrue(create_industry_demand(dict(body, projectKey='q'), saved, other)['created'])

    @unittest.skipUnless(os.environ.get('HXZ_TEST_DATABASE_URL'), 'isolated PostgreSQL CI fixture only')
    def test_postgres_withdrawal_and_digest_are_committed_together(self):
        import psycopg2
        from psycopg2.extensions import parse_dsn
        url = os.environ['HXZ_TEST_DATABASE_URL']
        parsed = parse_dsn(url)
        self.assertEqual(parsed.get('dbname'), 'report_ci')
        self.assertIn(parsed.get('host'), ('127.0.0.1', 'localhost'))
        self.assertNotIn('service', parsed)
        conn = psycopg2.connect(url, hostaddr='127.0.0.1', connect_timeout=3,
                                options='-c search_path=pg_temp,pg_catalog')
        self.addCleanup(conn.close)
        data = state()
        key = create_industry_demand(request(), data, PRINCIPAL)['projectKey']
        with conn.cursor() as cursor:
            cursor.execute('CREATE TEMP TABLE sync_data '
                           '(id integer PRIMARY KEY, data text NOT NULL, updated_at timestamp)')
            cursor.execute('INSERT INTO sync_data(id,data) VALUES (1,%s)', (json.dumps(data),))
        conn.commit()
        with PostgresSession(lambda: conn, lambda _: None) as session:
            handler = Handler()
            payload = {'PROJECTS': {'p': data['PROJECTS']['p']}, 'DELETED_PROJECTS': [key]}
            handle_sync_serialized(handler, json.dumps(payload).encode(),
                SyncDependencies(True, None, None, 'unused', None, lambda x: x),
                transaction=lambda: nullcontext(session),
                guard=lambda raw, snapshot: guard_sync(raw, snapshot, PRINCIPAL))
            self.assertTrue(handler.result()['ok'])
            self.assertTrue(session.committed)
            session.cursor.execute('SELECT data FROM pg_temp.sync_data WHERE id=1')
            saved = json.loads(session.cursor.fetchone()[0])
            self.assertNotIn(key, saved['PROJECTS'])
            self.assertEqual(saved['DEMANDS'], [])
            with self.assertRaises(AuthError) as denied:
                create_industry_demand(request(), saved, PRINCIPAL)
            self.assertEqual(denied.exception.code, 'demand_withdrawn')
