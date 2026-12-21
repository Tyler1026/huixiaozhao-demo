"""Internal adapter for the existing website queue and delivery formats.

No new public API, browser token, account or desktop dependency. Only requests
owned by full-v1 are mutated. Old completed/running requests stay intact.
"""
import base64
import copy
import hashlib
import json
import math
import re
import time
from datetime import datetime, timedelta, timezone

from backend.auth import AuthError
from backend.city_workspaces import iter_workspaces, next_month_report_at
from .full_store import Conflict, WorkspaceConflict
from .user_materials import MaterialsPendingRepair, report_workspace, snapshot

TENANT = 'website-report-queue'
ENGINE = 'full-v1'
TOPICS = (
    ('🏭', '主导产业与产业链', ('02_industry_direction.md', '06_supply_chain_gaps.md')),
    ('🏢', '园区与承载条件', ('01a_economy.md', '01b_population.md', '01c_transport_land.md', '01d_life_support.md')),
    ('🏗️', '链主与存量企业', ('05a_target_enterprises_dir1.md', '05b_target_enterprises_dir2.md', '05c_target_enterprises_dir3.md', '07_matching_score.md')),
    ('📜', '政策、规划与领导关注', ('03_competition.md', '04_policy_trends.md')),
)


def report_id(request_id):
    return hashlib.sha256(('full-v1\0' + TENANT + '\0' + request_id).encode()).hexdigest()


def _execution_policy_view(job):
    """Expose only finite counters and static policy states, never audit inputs."""
    policy = job.get('policy_projection')
    if not isinstance(policy, dict) or policy.get('policy_version') != 'standard-live-v1':
        return None
    version = policy.get('version')
    if type(version) is not int or version < 0:
        return None
    state = job['status'] if job.get('status') in ('completed', 'cancelled') else policy.get('state')
    if state not in {'active', 'pause_requested', 'paused', 'completed', 'cancelled', 'failed'}:
        return None
    causes = {'manual', 'wall_time_exhausted', 'task_work_exhausted', 'stage_work_exhausted',
              'quality_repeated', 'step_attempts_exhausted', 'report_retries_exhausted',
              'timeout', 'worker_crash', 'upstream', 'rate_limit', 'quality', 'configuration',
              'budget_exhausted', 'artifact', 'cancelled'}
    result = {'policy_version': 'standard-live-v1', 'version': version, 'state': state,
              'pause_reason': policy.get('pause_reason') if policy.get('pause_reason') in causes else None,
              'money_hard_limit': False, 'token_hard_limit': False, 'search_hard_limit': False}
    groups = {
        'limits': ('step_max_attempts', 'report_max_retries', 'same_quality_failures',
                   'attempt_deadline_seconds', 'task_work_seconds', 'stage_work_seconds', 'wall_seconds'),
        'usage': ('attempts_total', 'retries', 'work_seconds', 'current_stage_work_seconds',
                  'current_step_attempts', 'quality_failures', 'quality_since_ack'),
        'remaining': ('task_seconds', 'stage_seconds', 'wall_seconds', 'step_attempts', 'retries'),
    }
    for group, keys in groups.items():
        value = policy.get(group)
        result[group] = {key: value[key] for key in keys if isinstance(value, dict)
                         and type(value.get(key)) in (int, float)
                         and math.isfinite(value[key]) and value[key] >= 0}
    return result


def _same_scope(state, request, other):
    """Legacy unbound requests are city-scoped only until a unique binding exists."""
    def scope(row):
        if not isinstance(row.get('city'), str) or not isinstance(row.get('province', ''), str):
            return None
        key = row.get('targetWorkspaceKey') or row.get('projectKey')
        if not key or row.get('engine') != ENGINE:
            try:
                _, binding = report_workspace(state, row)
            except AuthError:
                return None
            key = (binding or {}).get('projectKey')
        return key or (row['city'], row.get('province'))
    left = scope(request)
    return left is not None and left == scope(other)


def _verified_workspace(state, row, store):
    label, binding = report_workspace(state, row)
    read_key = getattr(store, 'report_workspace_key', None)
    if read_key:
        frozen = read_key(TENANT, report_id(row['id']))
        current = binding['projectKey'] if binding else row.get('projectKey')
        # City-only historical jobs can predate input snapshots. A new
        # institution must always have its own original input snapshot.
        if (frozen or current in (state.get('ORG_WORKSPACES') or {})) and frozen != current:
            raise AuthError(409, 'report_workspace_changed', '报告材料所属园区不一致，请核对原申请')
    return label, binding


def _held_request(state, request, rows):
    return any(isinstance(other, dict) and other.get('id') != request.get('id')
               and other.get('engine') == ENGINE and other.get('status') in ('paused', 'pause_requested')
               and _same_scope(state, request, other)
               for other in rows)


def _monthly_request_id(city, project_key, month):
    scope = hashlib.sha256((city + '\0' + project_key).encode()).hexdigest()[:24]
    return 'rrmonthly' + scope + month.replace('-', '')


def _automatic_publication(request):
    """Only the server's deterministic monthly request format may auto-push."""
    month, key = request.get('scheduledMonth'), request.get('projectKey')
    return (request.get('autoPublish') is True and not request.get('requiresPackReview')
            and isinstance(key, str) and bool(key)
            and isinstance(month, str) and re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month)
            and request.get('id') == _monthly_request_id(request['city'], key, month))


def _request_version(request):
    # Claim time is server-owned. Browser clocks cannot make a report forever
    # newer than future monthly reports. Old unclaimed fixtures use their ts.
    stamp = request.get('claimTs', request.get('ts', 0))
    if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
        stamp = 0
    return int(stamp), request['id']


def _replace_base_topics(existing, replacement):
    """Refresh the four report sections without discarding customer material."""
    if not isinstance(existing, list):
        raise ValueError('invalid workspace knowledge')
    generated_topics = {topic['t']: topic for topic in replacement}
    pending = dict(generated_topics)
    output = []
    for original in existing:
        if not isinstance(original, dict) or original.get('t') not in generated_topics:
            output.append(copy.deepcopy(original))
            continue
        generated = pending.pop(original['t'], None)
        known = original.get('known', [])
        if not isinstance(known, list):
            raise ValueError('invalid workspace knowledge')
        topic = copy.deepcopy(original)
        retained = [copy.deepcopy(item) for item in known
                    if not isinstance(item, dict) or item.get('nature') != 'base']
        # Historical uploads were attached only to a generated base record.
        # Preserve their own text/provenance when that base record is replaced.
        for item in known:
            if not isinstance(item, dict) or item.get('nature') != 'base':
                continue
            for annotation in item.get('annotations') or []:
                if not isinstance(annotation, dict) or not isinstance(annotation.get('text'), str):
                    continue
                value = copy.deepcopy(annotation)
                value.update(origin=value.get('origin') or 'admin',
                             nature=value.get('nature') if value.get('nature') != 'base' else 'support')
                value['nature'] = value.get('nature') or 'support'
                value['previousBaseText'] = item.get('text', '')
                if value not in retained:
                    retained.append(value)
        topic['known'] = (copy.deepcopy(generated['known']) if generated else []) + retained
        if generated:
            for field in ('icon', 'sub', 'tag', 'calls'):
                topic.setdefault(field, copy.deepcopy(generated[field]))
        output.append(topic)
    output.extend(copy.deepcopy(topic) for topic in replacement if topic['t'] in pending)
    return output


def valid_request(r):
    return (isinstance(r, dict) and isinstance(r.get('id'), str)
            and bool(re.fullmatch(r'rr[A-Za-z0-9_-]{1,64}', r['id']))
            and r.get('mode', 'standard') in ('standard', 'deep')
            and all(isinstance(r.get(k), str) and 0 < len(r[k].strip()) <= 128
                    and not any(ord(c) < 32 or c in '/\\' for c in r[k])
                    for k in ('city', 'province')))


def website_reads_queue(headers):
    """Select the website view, not a credential or an authorization grant.

    Fetch metadata also keeps already-open website tabs compatible. Legacy
    scripts have neither the explicit view header nor browser fetch metadata.
    Engine-owned writes remain fenced regardless of this read-view selector.
    """
    return (headers.get('X-HXZ-Report-Client') == 'website'
            or (headers.get('Sec-Fetch-Site') in ('same-origin', 'same-site')
                and headers.get('Sec-Fetch-Dest') == 'empty'
                and headers.get('Sec-Fetch-Mode') in ('cors', 'same-origin')))


def server_owned_request(request):
    """Reserve unclaimed legacy requests before worker ingestion can race a claim."""
    return (isinstance(request, dict)
            and (request.get('engine') in (ENGINE, 'city-pack-v1')
                 or (request.get('engine') is None and request.get('status') == 'pending'
                     and valid_request(request))))


def legacy_sync_view(state):
    """Keep legacy records and other business fields, hide native worker jobs."""
    if not isinstance(state, dict):
        return state
    value = dict(state)
    rows = value.get('REPORT_REQUESTS')
    if isinstance(rows, list):
        value['REPORT_REQUESTS'] = [r for r in rows if not server_owned_request(r)]
    nested = value.get('huixiaozhao_kb_v1')
    if isinstance(nested, dict):
        value['huixiaozhao_kb_v1'] = legacy_sync_view(nested)
    return value


def fence_updates(raw, state):
    """Server-owned progress cannot be overwritten by old consumers/snapshots.

The browser still submits pending requests and cancels saved requests. All
other sync fields continue through the existing merge policy unchanged.
"""
    incoming = json.loads(raw)
    if not isinstance(incoming, dict) or 'REPORT_REQUESTS' not in incoming:
        return raw
    old = {r.get('id'): r for r in state.get('REPORT_REQUESTS', []) if isinstance(r, dict)}
    rows = []
    for r in incoming.get('REPORT_REQUESTS') or []:
        if not isinstance(r, dict):
            continue
        saved = old.get(r.get('id'))
        if saved and server_owned_request(saved):
            # A legacy claimant must see failure, not a successful no-op.
            # Stale website snapshots and explicit cancellation still work.
            if (r.get('status') == 'running'
                    and (saved.get('status') == 'pending'
                         or ('claimTs' in r and r.get('claimTs') != saved.get('claimTs')))):
                from backend.sync_transaction import SyncWriteConflict
                raise SyncWriteConflict('server-owned report cannot be claimed through sync')
            value = copy.deepcopy(saved)
            value['engine'] = saved.get('engine') or ENGINE
            if r.get('status') == 'cancelled' and saved.get('status') in ('pending', 'running', 'paused', 'pause_requested', 'failed'):
                value.update(status='cancelled', cancelledTs=int(time.time() * 1000))
            rows.append(value)
        elif not saved:
            if not valid_request(r) or r.get('status') != 'pending':
                raise ValueError('new report must be a valid pending request')
            # The access guard inserts the member's authorized projectKey.
            # Never accept client targetWorkspaceKey, progress or autoPublish.
            value = {k: r[k] for k in ('id', 'city', 'province', 'mode', 'by', 'ts') if k in r}
            if 'projectKey' in r and (state.get('PROJECTS') or state.get('CITY_WORKSPACES')
                                      or state.get('ORG_WORKSPACES')):
                value['projectKey'] = r['projectKey']
            _, binding = report_workspace(state, value)
            value.update(status='pending', engine=ENGINE,
                         targetWorkspaceKey=binding['projectKey'] if binding and not binding.get('standalone') else None)
            if binding:
                value['projectKey'] = binding['projectKey']
            if _held_request(state, value, old.values()):
                raise ValueError('workspace report is paused; process the retained request first')
            rows.append(value)
        else:
            rows.append(r)
    incoming['REPORT_REQUESTS'] = rows
    return json.dumps(incoming, ensure_ascii=False).encode()


def _chunks(text, request_id, filename):
    """Keep source URLs and prose together; never fabricate knowledge items."""
    chunks, current = [], []
    size = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        if size + len(line) > 1000 and current:
            chunks.append('\n'.join(current)); current, size = [], 0
        current.append(line); size += len(line) + 1
    if current:
        chunks.append('\n'.join(current))
    return [{'text': value, 'nature': 'base', 'origin': 'report',
             'reportRequestId': request_id, 'sourceFile': filename,
             'cite': filename, 'ts': int(time.time() * 1000)} for value in chunks]


def _balanced_chunks(groups, limit=60):
    """Bound a topic without dropping every chunk of its later source files.

    Allocate available slots evenly, redistribute short files' unused slots,
    sample whole original chunks across each file, then interleave source order.
    Selection depends only on position/count, never generated timestamps/text.
    """
    nonempty = [group for group in groups if group]
    if limit < len(nonempty):
        raise ValueError('knowledge cap cannot cover every source file')
    quotas = [0] * len(nonempty)
    remaining = min(limit, sum(len(group) for group in nonempty))
    while remaining:
        for i, group in enumerate(nonempty):
            if not remaining:
                break
            if quotas[i] < len(group):
                quotas[i] += 1
                remaining -= 1
    sampled = []
    for group, quota in zip(nonempty, quotas):
        indices = ([0] if quota == 1 else
                   [i * (len(group) - 1) // (quota - 1) for i in range(quota)])
        sampled.append([group[i] for i in indices])
    return [group[i] for i in range(max(quotas, default=0))
            for group in sampled if i < len(group)]


def request_publication(handler, raw, session_factory):
    """Same push-request contract, serialized with engine publication writes."""
    def reply(status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        handler.send_response(status)
        handler.send_header('Content-Type', 'application/json; charset=utf-8')
        handler.send_header('Content-Length', str(len(data)))
        handler.cors(); handler.end_headers(); handler.wfile.write(data)
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        return reply(400, {'ok': False, 'error': '推送请求格式错误'})
    try:
        if not isinstance(body, dict):
            return reply(400, {'ok': False, 'error': '推送请求必须是对象'})
        city, reqid = body.get('city'), body.get('requestId')
        if (not isinstance(city, str) or not city.strip()
                or ('requestId' in body and (not isinstance(reqid, str) or not reqid.strip()))):
            return reply(400, {'ok': False, 'error': '报告申请参数无效'})
        city = city.strip()
        reqid = reqid.strip() if reqid is not None else None
        with session_factory() as session:
            state = json.loads(session.read())
            if not isinstance(state, dict) or not isinstance(state.get('REPORT_REQUESTS', []), list):
                raise ValueError('invalid report storage')
            rows = [r for r in state.get('REPORT_REQUESTS') or [] if isinstance(r, dict)]
            found = [r for r in rows if r.get('id') == reqid] if reqid else [
                r for r in rows if r.get('city') == city and r.get('status') == 'done']
            if not found or any(r.get('city') != city for r in found):
                return reply(404, {'ok': False, 'error': '未找到对应的报告申请'})
            if len(found) != 1:
                return reply(409, {'ok': False, 'error': '报告申请不唯一，请刷新页面后重试'})
            target = found[0]
            if target.get('status') != 'done':
                return reply(409, {'ok': False, 'error': '该报告申请尚未完成，不能推送'})
            if target.get('engine') != ENGINE and not target.get('pushed'):
                return reply(409, {'ok': False, 'code': 'legacy-report-requires-regeneration',
                                   'error': '历史报告缺少独立发布所需的研究材料，请重新生成后推送'})
            if target.get('engine') == ENGINE and not target.get('pushed'):
                try:
                    if not reqid:
                        report_workspace(state, {'city': city, 'province': target.get('province')})
                    _, binding = report_workspace(state, target)
                    if ('projectKey' in body and body['projectKey'] !=
                            (binding or target).get('projectKey')):
                        return reply(409, {'ok': False, 'error': '报告所属园区不一致，请核对原申请'})
                except AuthError as error:
                    return reply(error.status, {'ok': False, 'code': error.code, 'error': error.message})
            if target.get('publicationSkipped'):
                return reply(200, {'ok': True, 'id': target['id'], 'city': city,
                                   'alreadyRequested': True, 'pushed': False,
                                   'publicationSkipped': target['publicationSkipped']})
            if target.get('pushRequested') or target.get('pushed'):
                return reply(200, {'ok': True, 'id': target['id'], 'city': city,
                                   'alreadyRequested': True, 'pushed': bool(target.get('pushed'))})
            target.update(pushRequested=True, pushed=False, pushRequestedTs=int(time.time() * 1000))
            if not session.write(json.dumps(state, ensure_ascii=False)):
                raise OSError('storage unavailable')
            return reply(200, {'ok': True, 'id': target['id'], 'city': city, 'pushed': False})
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        return reply(503, {'ok': False, 'error': '保存推送请求失败，请重试'})


def website_report_for_admin(state, request_id):
    matches = [row for row in state.get('REPORT_REQUESTS') or []
               if valid_request(row) and row['id'] == request_id]
    if len(matches) != 1 or matches[0].get('engine') != ENGINE:
        raise AuthError(404, 'report_not_found', '未找到对应的独立报告任务')
    if matches[0].get('archived'):
        raise AuthError(409, 'report_archived', '请先从已归档任务中恢复，再操作报告')
    return matches[0]


def continue_website_report(state, store, request_id, version, actor, *, extra_attempt=False, unverified=False):
    """Continue one website-owned report through the versioned engine policy."""
    row = website_report_for_admin(state, request_id)
    if row.get('status') not in ('paused', 'running'):
        raise AuthError(409, 'report_state_changed', '任务状态已变化，请刷新报告任务')
    _verified_workspace(state, row, store)
    grant = {}
    if extra_attempt:
        policy = row.get('executionPolicy') or {}
        reason = policy.get('pause_reason')
        remaining = policy.get('remaining') or {}
        exhausted_step = reason == 'step_attempts_exhausted' or remaining.get('step_attempts') == 0
        exhausted_retries = reason == 'report_retries_exhausted' or remaining.get('retries') == 0
        if (row['status'] != 'paused' or policy.get('version') != version
                or reason not in ('step_attempts_exhausted', 'report_retries_exhausted', 'quality_repeated')
                or not (exhausted_step or exhausted_retries)):
            raise AuthError(409, 'report_state_changed', '当前任务没有待补充的步骤次数，请刷新页面')
        if exhausted_step:
            grant['extra_attempts'] = 1
        if exhausted_retries:
            grant['extra_retries'] = 1

    # Reuse the receipt if a network retry arrives with the same policy version.
    actor_key = hashlib.sha256(actor.encode()).hexdigest()[:24]
    try:
        if unverified:
            result = store.continue_unverified(
                TENANT, report_id(request_id), expected_version=version,
                idempotency_key=f'ops-unverified:{actor_key}:{version}',
                actor=actor, reason='管理员确认将未通过核验的小节列为待核实并继续')
        else:
            result = store.continue_report(
                TENANT, report_id(request_id), expected_version=version,
                idempotency_key=f'ops-continue:{actor_key}:{version}:{int(extra_attempt)}',
                actor=actor, reason='管理员确认补一次启动机会' if extra_attempt else '管理员在报告任务中点击继续生成',
                grant=grant)
    except Conflict as error:
        if str(error).startswith('finite additional allowance required:'):
            raise AuthError(409, 'report_allowance_required',
                            '任务已达到执行上限，需要部署人员核对并补充可用额度') from None
        raise AuthError(409, 'report_state_changed', '任务状态已变化，请刷新报告任务') from None
    return {'ok': True, 'id': request_id, 'status': result['status']}


class WebsiteQueue:
    def __init__(self, store, session, *, read_session=None):
        self.store, self.session = store, session
        self.read_session = read_session or session

    def _held_engine_request(self, state, request):
        # The website mirror may lag a control transaction. Never let a new
        # request bypass a retained pause in the authoritative engine.
        rows = state.get('REPORT_REQUESTS') or []
        if _held_request(state, request, rows):
            return True
        read_status = getattr(self.store, 'policy_status', None)
        if read_status is None:
            return False
        for other in rows:
            if (not isinstance(other, dict) or other.get('id') == request.get('id')
                    or other.get('engine') != ENGINE or not valid_request(other)
                    or not _same_scope(state, request, other)):
                continue
            status = read_status(TENANT, report_id(other['id']))
            if status and status.get('status') in ('paused', 'pause_requested'):
                return True
        return False

    def _save(self, session, state, *, checkpoint=False):
        write = getattr(session, 'write_checkpoint', session.write) if checkpoint else session.write
        if not write(json.dumps(state, ensure_ascii=False)):
            raise OSError('website storage unavailable')

    def record_worker_result(self, result):
        """Retain only static diagnostics and bounded counts for this native job."""
        codes = {'configuration', 'quality', 'upstream', 'rate_limit', 'timeout',
                 'worker_crash', 'artifact', 'step_attempts_exhausted',
                 'report_retries_exhausted', 'quality_repeated'}
        if not isinstance(result, dict) or type(result.get('code')) is not str or result['code'] not in codes:
            return False
        raw = result.get('diagnostics')
        raw = raw if isinstance(raw, dict) else {}
        diagnostic = {'code': result['code'], 'at': int(time.time() * 1000)}
        if type(raw.get('phase')) is str and raw['phase'] in {'provider', 'output', 'context', 'stage_validation', 'bundle_validation'}:
            diagnostic['phase'] = raw['phase']
        from .full_contract import get_stage, STAGES
        stage_ids = {stage['id'] for stage in STAGES}
        if type(raw.get('stage')) is str and raw['stage'] in stage_ids:
            diagnostic['stage'] = raw['stage']
            parts = set(get_stage(raw['stage'])['parts']) | set(get_stage(raw['stage'], mode='deep')['parts'])
            if type(raw.get('part')) is str and raw['part'] in parts:
                diagnostic['part'] = raw['part']
        allowed_issues = {'citation_reference', 'no_usable_search_evidence', 'other_provider',
                          'line_floor', 'repeated_lines', 'url_policy', 'evidence_floor',
                          'evidence_structure', 'directions', 'company_floor', 'company_grounding',
                          'check_floor', 'check_grounding', 'scores', 'other_contract',
                          'json_parse', 'output_token_limit', 'incomplete_output',
                          'prior_context_bound', 'context', 'output_bound', 'output_serialization'}
        # Policy validators already emit these fixed, content-free codes. Do
        # not silently discard the reason while mirroring a failed policy step.
        from .full_policy import POLICY_DIAGNOSTICS
        allowed_issues.update(POLICY_DIAGNOSTICS)
        diagnostic['issues'] = [issue for issue in raw.get('issues', [])
                                if type(issue) is str and issue in allowed_issues][:8] if isinstance(raw.get('issues'), list) else []
        from .full_citations import CITATION_DIAGNOSTICS
        for name in ('citation_reason', 'citation_initial_reason'):
            if type(raw.get(name)) is str and raw[name] in CITATION_DIAGNOSTICS:
                diagnostic[name] = raw[name]
        for name in ('http_status', 'elapsed_ms', 'line_count', 'min_lines', 'evidence_count',
                     'min_evidence_urls', 'query_count', 'successful_queries', 'failed_queries'):
            maximum = 599 if name == 'http_status' else 7_200_000 if name == 'elapsed_ms' else 10_000
            minimum = 100 if name == 'http_status' else 0
            if type(raw.get(name)) is int and minimum <= raw[name] <= maximum:
                diagnostic[name] = raw[name]
        if type(raw.get('operation')) is str and raw['operation'] in {'search', 'chat'}:
            diagnostic['operation'] = raw['operation']
        with self.session() as session:
            state = json.loads(session.read())
            target = next((row for row in state.get('REPORT_REQUESTS', [])
                           if isinstance(row, dict) and row.get('engine') == ENGINE
                           and valid_request(row) and report_id(row['id']) == result.get('id')), None)
            if target is None:
                return False
            target['lastDiagnostic'] = diagnostic
            self._save(session, state)
        return True

    def schedule_monthly(self, now=None):
        """Schedule at most one current-month report per canonical workspace.

        The website row lock covers due checks, active-job checks, insertion and
        advancing the calendar. Missed months are never replayed as a backlog.
        A blocked/failed job remains active until explicitly cancelled or done.
        """
        now = time.time() if now is None else now
        next_at = next_month_report_at(now)
        current = datetime.fromtimestamp(now, timezone(timedelta(hours=8)))
        # An overdue previous month must not make this month's report run
        # before its own release time on the first day at 09:00 Beijing time.
        if now < current.replace(day=1, hour=9, minute=0, second=0, microsecond=0).timestamp():
            return 0
        month = current.strftime('%Y-%m')
        created = 0
        with self.session() as session:
            state = json.loads(session.read())
            rows = state.setdefault('REPORT_REQUESTS', [])
            if not isinstance(rows, list):
                raise ValueError('invalid report queue')
            changed = False
            for city, binding in iter_workspaces(state, skip_invalid=True):
                if (not binding or binding['monthlyEnabled'] is not True
                        or binding['nextReportAt'] > now * 1000):
                    continue
                request = {'id': _monthly_request_id(city, binding['projectKey'], month),
                           'city': city, 'province': binding['province'], 'mode': 'standard',
                           'status': 'pending', 'engine': ENGINE, 'ts': int(now * 1000),
                           'projectKey': binding['projectKey'], 'scheduledMonth': month,
                           'autoPublish': True, 'by': '每月自动更新'}
                version = state['PROJECTS'][binding['projectKey']].get('baseReportVersion')
                if isinstance(version, dict) and version.get('cityPackId'):
                    request['requiresPackReview'] = True
                if not valid_request(request):
                    continue
                if any(isinstance(row, dict) and row.get('status') not in ('done', 'cancelled', 'draft_ready')
                       and _same_scope(state, request, row) for row in rows):
                    continue
                if not any(isinstance(row, dict) and row.get('id') == request['id'] for row in rows):
                    rows.append(request)
                    created += 1
                binding['nextReportAt'] = next_at
                changed = True
            if changed:
                self._save(session, state)
        return created

    def ingest(self, *, schedule_monthly=True):
        """Idempotent queue handoff, never import unfinished legacy artifacts."""
        if schedule_monthly:
            self.schedule_monthly()
        with self.session() as session:
            state = json.loads(session.read())
            changed = False
            for r in state.get('REPORT_REQUESTS') or []:
                if not valid_request(r) or r.get('archived'):
                    continue
                if r.get('engine') == ENGINE and r.get('status') == 'cancelled':
                    self.store.cancel(TENANT, report_id(r['id']))
                elif r.get('status') == 'pending' and r.get('engine') in (None, ENGINE):
                    waiting = ('本园区已有暂停报告，请先处理原任务'
                               if r.get('projectKey') or r.get('targetWorkspaceKey')
                               else '同城已有暂停报告，请先处理原任务')
                    if self._held_engine_request(state, r):
                        if r.get('step') != waiting:
                            r['step'] = waiting
                            changed = True
                        continue
                    try:
                        materials = snapshot(state, r)
                        options = {'input_context': materials} if materials is not None else {}
                        job = self.store.create(TENANT, r['province'], r['city'], r['id'],
                                                synthetic=False, mode=r.get('mode', 'standard'), **options)
                    except (AuthError, WorkspaceConflict):
                        # Leave old ambiguous rows intact for operator review.
                        # One such row must not prevent unrelated handoffs.
                        waiting = '报告归属园区待核对，请联系管理员'
                        if r.get('step') != waiting:
                            r['step'] = waiting
                            changed = True
                        continue
                    except MaterialsPendingRepair:
                        # Repair commits under the same state lock. Waiting here
                        # prevents a permanent snapshot of legacy short excerpts.
                        waiting = '正在补全历史上传材料，完成后开始报告'
                        if r.get('step') != waiting:
                            r['step'] = waiting
                            changed = True
                        continue
                    except Conflict:
                        if not self._held_engine_request(state, r):
                            raise
                        if r.get('step') != waiting:
                            r['step'] = waiting
                            changed = True
                        continue
                    if materials:
                        # Preserve pre-registry standalone project semantics.
                        if not r.get('projectKey') or r.get('targetWorkspaceKey'):
                            r['targetWorkspaceKey'] = materials['projectKey']
                        r['projectKey'] = materials['projectKey']
                    r.update(engine=ENGINE, engineReportId=job['id'], status='running',
                             total=job['stages_total'], done=job['stages_done'],
                             step='正在准备报告输入')
                    r['claimTs'] = r.get('claimTs') or int(time.time() * 1000)
                    changed = True
            if changed:
                self._save(session, state)

    def mirror(self, *, continue_on_error=False):
        # Heavy artifact reads happen outside the website row lock.
        with self.read_session() as session:
            rows = copy.deepcopy(json.loads(session.read()).get('REPORT_REQUESTS') or [])
        for r in rows:
            try:
                self._mirror_request(r)
            except Exception:
                if not continue_on_error:
                    raise
                # One undeliverable report must not stop research/other delivery.
                with self.session() as session:
                    state = json.loads(session.read())
                    target = next((x for x in state.get('REPORT_REQUESTS') or []
                                   if x.get('id') == r.get('id') and x.get('engine') == ENGINE), None)
                    if target and not target.get('archived') and target.get('status') != 'cancelled':
                        target.update(deliveryError='delivery_retry', deliveryRetryAt=time.time() + 120)
                        self._save(session, state)

    def _mirror_request(self, r):
        if r.get('archived') or r.get('engine') != ENGINE or not valid_request(r):
            return
        rid = report_id(r['id'])
        if r.get('status') == 'cancelled':
            # Completion may have won in the engine before a stale website
            # cancellation arrived. Do not permanently hide that delivery.
            # A successful native cancel can never take this branch.
            read_status = getattr(self.store, 'policy_status', None)
            native = read_status(TENANT, rid) if read_status else None
            if not native or native.get('status') != 'completed':
                return
        if r.get('deliveryRetryAt', 0) > time.time():
            return
        wants_publication = r.get('pushRequested') or _automatic_publication(r)
        if (r.get('status') == 'done' and r.get('files')
                and (not wants_publication or r.get('pushed') or r.get('publicationSkipped'))):
            return
        job = self.store.get(TENANT, rid)
        if not job or job['synthetic']:
            return
        files = None
        if job['status'] == 'completed':
            deliveries = [('full.docx', 'full', '_招商报告.docx'),
                          ('compact.docx', 'short', '_招商报告_精简版.docx')]
            if any(e['name'] == 'research.zip' for e in job['manifest']['files']):
                deliveries.append(('research.zip', 'research', '_完整研究附件.zip'))
            files = [{'kind': website_kind, 'name': r['city'] + suffix,
                      'b64': base64.b64encode(self.store.artifact(TENANT, rid, name)).decode(),
                      'sha256': next(e['sha256'] for e in job['manifest']['files'] if e['name'] == name)}
                     for name, website_kind, suffix in deliveries]
        # The engine often returns the same paused/idle progress. Avoid taking
        # the global workspace write lock when no mirror fields would change.
        projected = copy.deepcopy(r)
        self._apply_progress(projected, job, files)
        if files is None and projected == r:
            return
        with self.session() as session:
            state = json.loads(session.read())
            target = next((x for x in state.get('REPORT_REQUESTS') or []
                           if x.get('id') == r['id'] and x.get('engine') == ENGINE), None)
            if not target or target.get('archived') or (target.get('status') == 'cancelled' and job['status'] != 'completed'):
                return
            if files:
                _verified_workspace(state, target, self.store)
            before = copy.deepcopy(target)
            self._apply_progress(target, job, files)
            if target != before:
                checkpoint = (files is None and before.get('status') == target.get('status')
                    and (before.get('executionPolicy') or {}).get('version') ==
                        (target.get('executionPolicy') or {}).get('version'))
                self._save(session, state, checkpoint=checkpoint)
        if files and wants_publication and not r.get('pushed') and not r.get('publicationSkipped'):
            self.publish(r, job)

    @staticmethod
    def _apply_progress(target, job, files):
        current = job['current'] or {}
        target.update(done=job['stages_done'], total=job['stages_total'],
                      filesDone=job['stages_done'], filesTotal=job['stages_total'],
                      partsDone=job['parts_done'], partsTotal=job['parts_total'],
                      engineStatus=job['status'], progressAt=job['progress_at'],
                      failureCode=job['failure_code'], retryAt=current.get('next_at'),
                      stage=current.get('stage'), attempts=current.get('attempts', 0))
        policy_view = _execution_policy_view(job)
        if policy_view is not None:
            target['executionPolicy'] = policy_view
        target['step'] = ('研究中断，已保存成果，将自动接续' if job['status'] == 'retry_wait'
                          else current.get('part') or '报告交付校验')
        if job['status'] in ('paused', 'pause_requested'):
            target['retryAt'] = None
            target['step'] = ('已暂停，成果和累计用量已保留，等待管理员明确继续'
                              if job['status'] == 'paused' else '正在暂停，当前步骤正在收尾')
        if job['progress_at'] is not None:
            target['progressTs'] = int(job['progress_at'] * 1000)
        target.pop('deliveryError', None)
        target.pop('deliveryRetryAt', None)
        if files:
            target.update(status='done', files=files)
            if not target.get('doneTs'):
                target['doneTs'] = int(time.time() * 1000)
        elif job['status'] in ('failed', 'cancelled', 'paused', 'pause_requested', 'draft_ready'):
            target['status'] = job['status']
        else:
            target['status'] = 'running'

    def publish(self, request, job):
        """Idempotent, atomic RAG + compact report + receipt publication."""
        if (job['synthetic'] or job['status'] != 'completed' or job['id'] != report_id(request['id'])
                or job['city'] != request['city'] or job['province'] != request['province']):
            raise ValueError('only this completed live report may be published')
        rid, reqid = job['id'], request['id']
        topics = []
        for icon, title, names in TOPICS:
            source_chunks = []
            for name in names:
                text = self.store.artifact(TENANT, rid, name).decode('utf-8')
                if 'SYNTHETIC TEST' in text:
                    raise ValueError('synthetic publication refused')
                source_chunks.append(_chunks(text, reqid, name))
            topics.append({'icon': icon, 't': title, 'sub': '报告来源', 'tag': '报告基础包',
                           'known': _balanced_chunks(source_chunks), 'calls': []})
        total = sum(len(t['known']) for t in topics)
        if total < 40:
            raise ValueError('incomplete knowledge package')
        compact = self.store.artifact(TENANT, rid, '09_compact_report.md').decode('utf-8')
        evidence = json.loads(self.store.artifact(TENANT, rid, 'evidence.json'))
        checks = evidence['stages']['06b_fact_check.md'].get('checks', [])
        score = round(100 * sum(c.get('verdict') in ('一致', '✅一致') for c in checks) / len(checks)) if checks else None
        verdict_counts = {'consistent': 0, 'inconsistent': 0, 'pending': 0, 'unclassified': 0}
        for check in checks:
            verdict = check.get('verdict')
            bucket = ('consistent' if verdict in ('一致', '✅一致') else
                      'inconsistent' if verdict in ('不一致', '❌不一致') else
                      'pending' if verdict in ('待核实', '⚠️待核实', '不可用', '待校核') else 'unclassified')
            verdict_counts[bucket] += 1
        # Free-form verdicts are not automatically reinterpreted as agreement.
        # Preserve the old numeric field, but prevent displaying it as quality.
        score_status = ('unavailable' if not checks else
                        'unclassified' if verdict_counts['unclassified'] else 'classified')
        published_at = int(time.time() * 1000)
        with self.session() as session:
            state = json.loads(session.read())
            target = next((r for r in state.get('REPORT_REQUESTS') or []
                           if r.get('id') == reqid and r.get('engine') == ENGINE), None)
            if (not target or target.get('status') != 'done'
                    or not (target.get('pushRequested') or _automatic_publication(target))):
                return False
            receipts = state.setdefault('REPORT_PUBLICATIONS', {})
            if reqid in receipts:
                return True
            projects = state.setdefault('PROJECTS', {})
            label, binding = _verified_workspace(state, target, self.store)
            key = binding['projectKey'] if binding else 'report_' + reqid
            if _automatic_publication(target) and (not binding or target['projectKey'] != key):
                raise ValueError('monthly report workspace changed')
            version_order = _request_version(target)
            version = {'requestId': reqid, 'requestedAt': version_order[0],
                       'publishedAt': published_at, 'scheduledMonth': target.get('scheduledMonth')}
            if binding:
                project = projects[key]
                previous = project.get('baseReportVersion')
                previous_id = project.get('reportRequestId')
                if isinstance(previous, dict):
                    stamp = previous.get('requestedAt')
                    if type(stamp) not in (int, float) or not math.isfinite(stamp):
                        raise ValueError('invalid previous report version')
                    previous_order = int(stamp), str(previous.get('requestId', ''))
                else:
                    previous_request = next((r for r in state.get('REPORT_REQUESTS') or []
                                             if isinstance(r, dict) and r.get('id') == previous_id), None)
                    previous_order = _request_version(previous_request) if previous_request else None
                if previous_order is not None and version_order < previous_order:
                    target.update(pushed=False, pushRequested=False,
                                  publicationSkipped='newer-report-already-published')
                    receipts[reqid] = {'engineReportId': rid, 'projectKey': key,
                                      'publishedAt': None, 'recordedAt': published_at,
                                      'status': 'superseded', 'version': version,
                                      'manifest': job['manifest']}
                    self._save(session, state)
                    return True
                topic = label + '产业链招引'
                project['kb'] = _replace_base_topics(project.get('kb', []), topics)
                project.update(reportRequestId=reqid, reportFiles=target['files'],
                               baseReportTopic=topic, baseReportVersion=version)
            else:
                if key in projects:
                    raise ValueError('project publication conflict')
                topic = request['city'] + '产业链招引'
                projects[key] = {'id': key, 'city': request['city'], 'province': request['province'],
                                 'org': '', 'who': '', 'topic': topic,
                                 'stage': 1, 'kb': topics, 'clues': [], 'report': None,
                                 'reportRequestId': reqid, 'reportFiles': target['files']}
            # The city-indexed pointer predates separate institutions. Private
            # reports for a named institution live exclusively under its root.
            if key not in (state.get('ORG_WORKSPACES') or {}) and not (binding or {}).get('standalone'):
                bases = state.setdefault('CITY_BASE_PACKAGES', {})
                bases[label] = key
                bases[request['city']] = key
            # The browser deliberately reads by exact topic to avoid showing a
            # different direction's report. Publish the saved compact verbatim
            # under this project's topic as well as the legacy text field.
            report = state.setdefault('REPORTSTATE', {}).setdefault(key, {})
            if not isinstance(report, dict):
                raise ValueError('invalid workspace report')
            report.update({
                'text': compact, 'topic': topic, 'ts': published_at, 'phase': 2,
                'score': score, 'scoreBasis': '核验一致项比例',
                'scoreStatus': score_status, 'checkVerdictCounts': verdict_counts,
                'sourceReportId': reqid})
            for field, value in (('aiReportByTopic', compact), ('phaseByTopic', 2), ('tsByTopic', published_at)):
                if not isinstance(report.setdefault(field, {}), dict):
                    raise ValueError('invalid workspace report topic map')
                report[field][topic] = value
            if binding:
                report['baseReportVersion'] = version
            target.update(pushed=True, pushRequested=False, projectKey=key, chunks=total)
            receipts[reqid] = {'engineReportId': rid, 'projectKey': key,
                              'publishedAt': published_at, 'manifest': job['manifest']}
            if binding:
                receipts[reqid].update(status='published', version=version)
            self._save(session, state)
            return True
