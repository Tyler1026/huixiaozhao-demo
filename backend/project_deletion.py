"""Remove only project-owned records after authorized project tombstones merge."""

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
