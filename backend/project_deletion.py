"""Remove only project-owned records after authorized project tombstones merge."""
import hashlib
import json


WITHDRAWN_DIRECT_REQUESTS = 'WITHDRAWN_DIRECT_REQUESTS'


def direct_request_digest(workspace, request_id):
    """Keep a receipt for the operation, without retaining its text or contacts."""
    identity = json.dumps([workspace, request_id], separators=(',', ':'))
    return hashlib.sha256(identity.encode()).hexdigest()


def remember_direct_withdrawals(state, incoming):
    """Read the locked server snapshot before either project or receipt is removed."""
    incoming.pop(WITHDRAWN_DIRECT_REQUESTS, None)
    deleted = incoming.get('DELETED_PROJECTS')
    if not deleted:
        return
    from .industry_demands import CONTRACT
    projects = state.get('PROJECTS') or {}
    for key in deleted:
        project = projects.get(key)
        if (not isinstance(project, dict) or project.get('demandContract') != CONTRACT
                or project.get('demandOrigin') != 'direct'):
            continue
        workspace = project.get('workspaceId')
        request_id = project.get('directRequestId')
        if isinstance(workspace, str) and workspace and isinstance(request_id, str) and request_id:
            digest = direct_request_digest(workspace, request_id)
            state.setdefault(WITHDRAWN_DIRECT_REQUESTS, {})[digest] = True


def apply_project_tombs(state, tombs):
    if not tombs:
        return
    # City workspace protection and member scope validation run before merging.
    from .access_control import PROJECT_MAP_FIELDS, COMPOSITE_MAP_FIELDS
    for field in PROJECT_MAP_FIELDS | {'KB_CHAT'}:
        values = state.get(field)
        if isinstance(values, dict):
            for key in tombs:
                values.pop(key, None)
    for field in COMPOSITE_MAP_FIELDS:
        values = state.get(field)
        if isinstance(values, dict):
            for key in list(values):
                if isinstance(key, str) and key.split('::', 1)[0] in tombs:
                    values.pop(key)
    if isinstance(state.get('DEMANDS'), list):
        state['DEMANDS'] = [row for row in state['DEMANDS'] if not isinstance(row, dict)
                            or not any(isinstance(row.get(field), str) and row[field] in tombs
                                       for field in ('id', 'projKey', 'projectKey'))]
