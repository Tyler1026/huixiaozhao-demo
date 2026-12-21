"""Opt-in compact sync views. Stored reports and legacy clients are unchanged."""
import copy
import hashlib
import json
from urllib.parse import quote

from .auth import AuthError

VIEW = 'compact-v1'
MARKER = '_hxzReportFile'
PROGRESS_FIELDS = frozenset(('id', 'city', 'province', 'projectKey', 'targetWorkspaceKey', 'by', 'ts',
    'mode', 'engine', 'engineReportId', 'scheduledMonth', 'autoPublish', 'status',
    'done', 'total', 'filesDone', 'filesTotal', 'partsDone', 'partsTotal', 'step',
    'claimTs', 'doneTs', 'progressTs', 'progressAt', 'activeMs', 'pendingIdleMs',
    'stallMs', 'gapMs', 'gapCount', 'etaMin', 'stageCur', 'stageDone', 'stageTotal',
    'stageName', 'engineStatus', 'failureCode',
    'failReason', 'retryAt', 'stage', 'attempts', 'executionPolicy', 'lastDiagnostic', 'pushed',
    'pushRequested', 'publicationSkipped', 'deliveryError', 'deliveryRetryAt',
    'archived', 'archiveVersion', 'archivedAt', 'archivedBy'))
STATIC_FIELDS = ('id', 'city', 'province', 'projectKey', 'targetWorkspaceKey', 'by', 'ts', 'engine',
                 'engineReportId', 'scheduledMonth', 'autoPublish', 'pushed',
                 'publicationSkipped', 'files', 'archived', 'archiveVersion')


def compact_requested(headers):
    return headers.get('X-HXZ-Sync-View') == VIEW


def _files(files, request_id='', city=''):
    if not isinstance(files, list):
        return files
    output = []
    for item in files:
        if not isinstance(item, dict):
            output.append(copy.deepcopy(item))
            continue
        meta = {key: copy.deepcopy(item[key]) for key in
                ('kind', 'name', 'sha256', 'size', 'downloadUrl', 'reportRequestId') if key in item}
        meta[MARKER] = VIEW
        if request_id:
            meta['reportRequestId'] = request_id
            meta['downloadUrl'] = ('/api/report-file?requestId=' + quote(str(request_id), safe='')
                + '&city=' + quote(str(city), safe='') + '&kind=' + quote(str(item.get('kind', 'full')), safe=''))
        output.append(meta)
    return output


def compact_view(value):
    """Return file descriptors, including repeated project/history references."""
    def visit(node):
        if isinstance(node, list):
            return [visit(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = {key: visit(item) for key, item in node.items()
                  if key not in ('reportFiles', 'REPORT_REQUESTS')}
        for key in ('reportFiles', 'REPORT_REQUESTS'):
            if key in node and not isinstance(node[key], list):
                result[key] = visit(node[key])
        if isinstance(node.get('reportFiles'), list):
            result['reportFiles'] = _files(node['reportFiles'],
                node.get('reportRequestId') or node.get('sourceReportId', ''), node.get('city', ''))
        if isinstance(node.get('REPORT_REQUESTS'), list):
            result['REPORT_REQUESTS'] = []
            for row in node['REPORT_REQUESTS']:
                clean = visit(row)
                if isinstance(row, dict) and isinstance(row.get('files'), list):
                    clean['files'] = _files(row['files'], row.get('id', ''), row.get('city', ''))
                result['REPORT_REQUESTS'].append(clean)
        return result
    return visit(value)


def business_version(compact):
    """Progress/heartbeat changes must not trigger another workspace download."""
    business = {key: item for key, item in compact.items() if key not in
                ('AUTH_SESSIONS', 'syncTs', 'cur', 'view', 'clientUser', 'RAG_AUDIT', 'REPORT_REQUESTS')}
    business['REPORT_REQUESTS'] = [
        {key: row[key] for key in STATIC_FIELDS if key in row}
        for row in compact.get('REPORT_REQUESTS', []) if isinstance(row, dict)]
    raw = json.dumps(business, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def status_view(compact, since=''):
    version = business_version(compact)
    rows = []
    for row in compact.get('REPORT_REQUESTS', []):
        if isinstance(row, dict):
            projected = {key: copy.deepcopy(row[key]) for key in PROGRESS_FIELDS if key in row}
            if 'files' in row:
                projected['files'] = copy.deepcopy(row['files'])
            rows.append(projected)
    return {'ok': True, 'version': version, 'changed': version != since,
            'requests': rows, 'resetGen': compact.get('RESET_GEN')}


def restore_file_payloads(raw, state):
    """Compact descriptors cannot erase authoritative files when clients save."""
    incoming = json.loads(raw)

    def restore_files(items, saved):
        if not isinstance(items, list):
            return
        for index, item in enumerate(items):
            if not isinstance(item, dict) or item.get(MARKER) != VIEW:
                continue
            matches = [old for old in (saved if isinstance(saved, list) else [])
                if isinstance(old, dict) and all(item.get(key) == old.get(key)
                    for key in ('kind', 'name', 'sha256'))]
            if len(matches) != 1:
                raise AuthError(409, 'report_files_changed', '报告文件已更新，请刷新后重试')
            items[index] = copy.deepcopy(matches[0])

    def visit(node, saved):
        if not isinstance(node, dict):
            return
        saved = saved if isinstance(saved, dict) else {}
        if 'reportFiles' in node:
            restore_files(node['reportFiles'], saved.get('reportFiles'))
        if isinstance(node.get('REPORT_REQUESTS'), list):
            previous = {row.get('id'): row for row in saved.get('REPORT_REQUESTS', []) if isinstance(row, dict)}
            for row in node['REPORT_REQUESTS']:
                if isinstance(row, dict):
                    restore_files(row.get('files'), previous.get(row.get('id'), {}).get('files'))
        for key, item in node.items():
            if key in ('reportFiles', 'REPORT_REQUESTS'):
                continue
            if isinstance(item, dict):
                visit(item, saved.get(key))
            elif isinstance(item, list):
                old = saved.get(key)
                for index, child in enumerate(item):
                    visit(child, old[index] if isinstance(old, list) and index < len(old) else None)
    visit(incoming, state)
    return json.dumps(incoming, ensure_ascii=False).encode()
