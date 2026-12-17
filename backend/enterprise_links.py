"""Admin-only enterprise history, derived from the authoritative project records.

An origin is unique to one workspace, demand and clue. A name is never an
address. Only a reviewed resource delivery or an explicit admin claim can
point that origin at a reusable enterprise.
"""
import copy
import hashlib
import json
import time
from collections import Counter, defaultdict

from .auth import AuthError
from .enterprise_sync import _enterprise_id
from .evidence_grounding import _key, _url
from .sync_merge import _clue_tombstoned


_PREFIX = 'ent_link_'
_ACTION = 'docking-action-v1'
_EVENT_FIELDS = ('id', 'kind', 'type', 'ts', 'actor', 'actorRole', 'note', 'status',
                 'outcome', 'evidence', 'from', 'to', 'owner', 'nextStep')
_DERIVED = ('name', 'kind', 'region', 'tags', 'gap', 'note', 'sourceURL')


def _rows(items):
    return [v for v in items if isinstance(v, dict)] if isinstance(items, list) else []


def _dict(value):
    return value if isinstance(value, dict) else {}


def _str(value):
    return value.strip() if isinstance(value, str) else ''


def _stamp(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:32]


def reviewed_clue_id(key, name):
    return 'f_review_' + hashlib.sha256((key + '\0' + _key(name)).encode()).hexdigest()[:20]


def _manual(c):
    return c.get('source') in ('manual_entry', 'manual', '招商干部录入') or c.get('status') == 'manual_entry'


def _product_matches(item, product):
    return any(ref.get('id') == product.get('evidenceId') and ref.get('quote') == product.get('quote')
               and ref.get('urls') == product.get('urls') for ref in _rows(item.get('evidence')))


def _reviewed(key, clue):
    """Recognize pre-migration receipts only with their original, exact evidence."""
    review = _dict(clue.get('review'))
    product = _dict(review.get('product'))
    name = _str(clue.get('name'))
    return (name and not _manual(clue) and clue.get('status') == 'ops_rec'
            and clue.get('id') == reviewed_clue_id(key, name)
            and review.get('scope') == 'human_match_review_pending'
            and _str(review.get('actor')) and _stamp(review.get('at'))
            and _str(_dict(review.get('demand')).get('quote'))
            and _str(product.get('evidenceId')) and name in _str(product.get('quote'))
            and isinstance(product.get('urls'), list) and product['urls']
            and _product_matches(clue, product))


def delivery_result(key, item, clues, tombs, report_id):
    """Replays require the same source, version and product, even for homonyms."""
    name = _str(item.get('name'))
    cid = reviewed_clue_id(key, name)
    if _clue_tombstoned(key, {'id': cid, 'name': name}, tombs):
        return None, 'removed'
    found = [c for c in clues if c.get('id') == cid]
    if len(found) == 1:
        clue = found[0]
        if (_reviewed(key, clue) and clue.get('name') == name
                and clue.get('sourceResourceId') == item.get('resourceId')
                and clue.get('reportRequestId') == report_id
                and _product_matches(item, clue['review']['product'])):
            return cid, None
    if found or any(_key(_str(c.get('name'))) == _key(name) for c in clues):
        return None, 'duplicate'
    return None, None


def _reconcile_funnel(key, project, clues, tombs):
    funnel = _dict(project.get('funnel'))
    if funnel.get('evidence_contract') != 'saved-excerpts-v1':
        return
    delivered, stamps = [], []
    for item in _rows(funnel.get('companies')):
        attempted = bool(item.pop('deliveredClueId', None))
        attempted = bool(item.pop('skipReason', None)) or attempted
        if isinstance(funnel.get('pushedNames'), list):
            attempted = attempted or item.get('name') in funnel['pushedNames']
        name = _str(item.get('name'))
        if not name:
            continue
        # A generic candidate never has authority to refer to a resource id.
        candidate = {'name': name, 'evidence': item.get('evidence')}
        cid, skip = delivery_result(key, candidate, clues, tombs, funnel.get('reportRequestId'))
        if cid:
            item['deliveredClueId'] = cid
            delivered.append(name)
            stamps.append(next(c['review']['at'] for c in clues if c.get('id') == cid))
        elif skip and attempted:
            item['skipReason'] = skip
    if delivered or any(k in funnel for k in ('pushed', 'pushedNames', 'pushedAt')):
        funnel['pushedNames'] = list(dict.fromkeys(delivered))
        funnel['pushed'] = bool(delivered)
        if stamps:
            funnel['pushedAt'] = max(stamps)
        else:
            funnel.pop('pushedAt', None)


def guard_clue_links(incoming, state, principal):
    """Generic sync may edit manual facts, never issue a delivery or move one."""
    claimed = {(link.get('projectKey'), link.get('clueId')) for row in _rows(state.get('OPS_ENT'))
               if not row.get('linkedOnly') for link in _rows(row.get('demandLinks'))
               if link.get('source') == 'manual_entry'}
    tombs = set(state.get('DELETED_CLUES') or [])
    for key, project in _dict(incoming.get('PROJECTS')).items():
        if not isinstance(project, dict):
            continue
        saved = _dict(_dict(state.get('PROJECTS')).get(key))
        old = {c.get('id'): c for c in _rows(saved.get('clues')) if isinstance(c.get('id'), str)}
        # Preserve server-issued candidates across stale whole-project saves.
        if _dict(saved.get('funnel')).get('evidence_contract') == 'saved-excerpts-v1':
            project.pop('funnel', None)
        elif isinstance(project.get('funnel'), dict):
            funnel = project['funnel']
            for field in ('pushed', 'pushedAt', 'pushedNames'):
                funnel.pop(field, None)
            for item in _rows(funnel.get('companies')):
                item.pop('deliveredClueId', None)
                item.pop('skipReason', None)
        if tombs and isinstance(project.get('clues'), list):
            project['clues'] = [c for c in project['clues'] if not _clue_tombstoned(key, c, tombs)]
        for clue in _rows(project.get('clues')):
            cid = _str(clue.get('id'))
            previous = old.get(cid, {})
            if previous and (_reviewed(key, previous)
                             or (_manual(previous) and principal.get('scope') == 'admin')):
                clue.clear()
                clue.update(copy.deepcopy(previous))
                continue
            if (clue.get('sourceResourceId') or clue.get('review') or cid.startswith('f_review_')):
                if not previous or any(clue.get(k) != previous.get(k) for k in ('sourceResourceId', 'review')):
                    raise AuthError(403, 'server_owned_delivery', '企业推送及资源关联必须通过管理端核对保存')
                # Old unverified records remain unverified.
                clue.clear()
                clue.update(copy.deepcopy(previous))
                continue
            clue.pop('manualEntry', None)
            if _manual(previous):
                if ((key, cid) in claimed and 'name' in clue
                        and _str(clue['name']) != _str(previous.get('name'))):
                    raise AuthError(409, 'enterprise_identity_changed', '这家企业已认领，变更企业名称请另建线索')
                for field in ('status', 'source', 'manualEntry'):
                    if field in previous:
                        clue[field] = copy.deepcopy(previous[field])
                    else:
                        clue.pop(field, None)
            elif _manual(clue) and not previous and cid:
                clue['manualEntry'] = {'actor': principal.get('user', ''), 'at': time.time_ns() // 1000000}


def _link(key, project, clue, source, logs):
    cid = clue['id']
    pushed = source != 'manual_entry'
    receipt = _dict(clue.get('review' if pushed else 'manualEntry'))
    request = _dict(clue.get('verificationRequest'))
    if request.get('contract') != _ACTION:
        request = {}
    intake = _dict(project.get('intake'))
    if intake.get('contract') != _ACTION:
        intake = {}
    events = []
    for event in logs:
        if event.get('contract') != _ACTION:
            continue
        if event.get('kind') in ('verification_request', 'review_verification', 'contact_log'):
            if event.get('clueId') != cid:
                continue
        elif event.get('kind') not in ('review_demand', 'advance_stage', 'supplement_demand'):
            continue
        events.append({k: event[k] for k in _EVENT_FIELDS if k in event})
    linked_at, actor = _stamp(receipt.get('at')), _str(receipt.get('actor'))
    if linked_at:
        events.append({'id': 'origin_' + _hash([key, cid]), 'kind': 'delivery' if pushed else 'manual_entry',
                       'ts': linked_at, 'actor': actor, 'note': _str(clue.get('reason'))})
    events.sort(key=lambda e: _stamp(e.get('ts')), reverse=True)
    stage = project.get('stage', 4)
    stage = stage if isinstance(stage, int) and not isinstance(stage, bool) else 4
    custom = project.get('customStages')
    stage_name = '已提交需求' if project.get('demandOrigin') == 'direct' else '资源匹配'
    if stage >= 5:
        stage_name = '招商对接'
    if isinstance(custom, list) and 6 <= stage <= len(custom) + 5:
        stage_name = _str(custom[stage - 6]) or stage_name
    urls = _dict(receipt.get('product')).get('urls')
    url = _url(urls[0] if pushed and urls else clue.get('sourceURL'))
    if url and (any(char.isspace() for char in url) or '\\' in url):
        url = ''
    return {'projectKey': key, 'workspaceId': project.get('workspaceId') or project.get('parentProjectKey') or key,
            'city': _str(project.get('city')), 'demandTitle': _str(project.get('demandTitle')) or _str(project.get('topic')),
            'clueId': cid, 'clueName': _str(clue.get('name')), 'source': source, 'pushed': pushed,
            'sourceURL': url,
            'linkedAt': linked_at, 'linkedBy': actor, 'stage': stage, 'stageName': stage_name,
            'intakeStatus': intake.get('status', 'submitted'), 'owner': intake.get('owner', ''),
            'nextStep': intake.get('nextStep', ''), 'verificationStatus': request.get('status', 'pending'),
            'verificationOutcome': request.get('outcome', ''), 'verificationReply': request.get('reply', ''),
            'contactCount': sum(e['kind'] == 'contact_log' for e in events),
            'lastActivityAt': _stamp(events[0].get('ts')) if events else 0, 'events': events}


def _profile(rid, clue, link, previous):
    row = previous or {'id': rid, 'linkedOnly': True, 'source': link['source'], 'status': 'manual',
                       'signal': '', 'hasMoveSignal': False, 'investment_intent': 'unknown', 'matches': []}
    if not row.get('linkedOnly'):
        return row
    kind, region = _str(clue.get('kind')), _str(clue.get('region'))
    label = '客户录入' if link['source'] == 'manual_entry' else 'AI 候选推送'
    tags = list(dict.fromkeys(filter(None, (label, kind, region))))
    values = {'name': link['clueName'], 'kind': kind, 'region': region,
              # Keep project context and the customer's reason on the event.
              # Neither is a reusable product attribute of this enterprise.
              'note': '', 'gap': '',
              'sourceURL': link['sourceURL'], 'tags': tags}
    for k, value in values.items():
        if k not in row.get('editedFields', []):
            row[k] = value
    return row


def _revision(row):
    # Operational receipts change independently of an admin's editable fields.
    return _hash({k: v for k, v in row.items() if k not in ('entityRevision', 'matches', 'demandLinks', 'status')})


def _set_links(row, links, deleted_projects):
    # A legacy scan contains operator-entered matchBasis, scores and sometimes
    # delivery history that predates reviewed clue IDs. Only retract deliveries
    # previously owned by this projection or an explicitly deleted project.
    matches = []
    previous = {(l.get('projectKey'), l.get('clueId')) for l in _rows(row.get('demandLinks')) if l.get('pushed')}
    active = {(l['projectKey'], l['clueId']) for l in links if l['pushed']}
    removed = False
    for match in _rows(row.get('matches')):
        identity = (_str(match.get('projKey')), _str(match.get('clueId')))
        if identity[0] in deleted_projects or (identity in previous and identity not in active):
            removed = True
            continue
        if not row.get('linkedOnly') or identity in active:
            matches.append(match)
    for link in links:
        if not link['pushed']:
            continue
        match = next((m for m in matches if m.get('projKey') == link['projectKey']
                      and (not m.get('city') or m.get('city') == link['city'])
                      and (not m.get('clueId') or m.get('clueId') == link['clueId'])), None)
        if match is None:
            match = {}
            matches.append(match)
        match.update(projKey=link['projectKey'], city=link['city'], pushed=True,
                     clueId=link['clueId'], stage=link['stage'], contactCount=link['contactCount'],
                     verificationStatus=link['verificationStatus'], verificationOutcome=link['verificationOutcome'])
        match.setdefault('evidenceStatus', 'pending')
    if not links and 'demandLinks' not in row and not removed:
        return
    row['matches'] = matches
    if any(m.get('pushed') for m in matches):
        row['status'] = 'pushed'
    elif row.get('status') == 'pushed':
        row['status'] = 'scanned' if matches else 'manual'
    if links or 'demandLinks' in row:
        row['demandLinks'] = sorted(links, key=lambda l: l['lastActivityAt'], reverse=True)
        row['entityRevision'] = _revision(row)


def refresh_enterprise_links(state):
    """Idempotent both on an admin read projection and inside a write lock."""
    from .docking_actions import _submitted_demand
    deleted = set(state.get('DELETED_OPS_ENT') or [])
    tombs = set(state.get('DELETED_CLUES') or [])
    gone = set(state.get('DELETED_PROJECTS') or [])
    rows = [r for r in _rows(state.get('OPS_ENT')) if _enterprise_id(r.get('id')) not in deleted]
    counts = Counter(_enterprise_id(r.get('id')) for r in rows)
    by_id = {_enterprise_id(r.get('id')): r for r in rows if counts[_enterprise_id(r.get('id'))] == 1}
    claims = {origin: rid for rid, row in by_id.items() if rid and not row.get('linkedOnly')
              for origin in _dict(row.get('claimedOrigins'))}
    links = defaultdict(list)
    for key, project in _dict(state.get('PROJECTS')).items():
        if key in gone or not isinstance(project, dict):
            continue
        clues = _rows(project.get('clues'))
        _reconcile_funnel(key, project, clues, tombs)
        if project.get('isDemand') and not _submitted_demand(project, key, state):
            continue
        ids = Counter(_str(c.get('id')) for c in clues)
        logs = _rows(_dict(state.get('DOCK_LOGS')).get(key))
        for clue in clues:
            cid = _str(clue.get('id'))
            if (not cid or cid != clue['id'] or ids[cid] != 1 or not _str(clue.get('name'))
                    or _clue_tombstoned(key, clue, tombs)):
                continue
            if _manual(clue) and _submitted_demand(project, key, state):
                source = 'manual_entry'
            elif _reviewed(key, clue):
                source = 'resource' if clue.get('sourceResourceId') else 'ai_funnel'
            else:
                continue
            link = _link(key, project, clue, source, logs)
            origin = _PREFIX + _hash([link['workspaceId'], key, cid])
            if source == 'resource':
                rid = _enterprise_id(clue['sourceResourceId'])
                if not rid or rid not in by_id or by_id[rid].get('linkedOnly'):
                    continue
                if _str(by_id[rid].get('name')) != link['clueName']:
                    continue
            else:
                if origin in deleted:
                    continue
                rid = claims.get(origin, origin)
                if rid != origin and _str(by_id[rid].get('name')) != link['clueName']:
                    # A customer's later rename cannot reassign a claimed resource.
                    rid = origin
                if rid == origin:
                    profile = _profile(rid, clue, link, by_id.get(rid))
                    if rid not in by_id:
                        by_id[rid] = profile
                        rows.append(profile)
            links[rid].append(link)
    for rid, row in by_id.items():
        if rid:
            _set_links(row, links[rid], gone)
    if rows or 'OPS_ENT' in state:
        state['OPS_ENT'] = [r for r in rows if not r.get('linkedOnly') or r.get('demandLinks')]


_CONTROLLED = {'id', 'demandLinks', 'claimedOrigins', 'linkedOnly', 'promotedBy', 'promotedAt',
               'editedFields', 'entityRevision', 'promoteConfirmed', 'promoteTargetId'}


def _edit(row, patch):
    changed = set(row.get('editedFields') or [])
    for field, value in patch.items():
        if field in _CONTROLLED or field == 'matches':
            continue
        if row.get('linkedOnly') and field in ('name', 'source', 'status', 'signal', 'investment_intent', 'hasMoveSignal'):
            continue
        if field == 'source' and (row.get('promotedBy') or value in ('manual_entry', 'ai_funnel')):
            continue
        if row.get('demandLinks') and field == 'name' and _str(value) != _str(row.get('name')):
            raise AuthError(409, 'enterprise_identity_changed', '已关联的企业不能改为其他主体，请单独建档')
        if row.get('linkedOnly') and field in _DERIVED and value != row.get(field):
            changed.add(field)
        row[field] = value
    if changed:
        row['editedFields'] = sorted(changed)
    if not row.get('linkedOnly') and 'matches' in patch and patch['matches'] != row.get('matches'):
        kept = [m for m in _rows(row.get('matches')) if m.get('pushed')]
        scans = [m for m in _rows(patch['matches']) if not m.get('pushed')
                 and not any(m.get('projKey') == old.get('projKey') and m.get('city') == old.get('city') for old in kept)]
        row['matches'] = scans + kept
    if row.get('status') == 'pushed' and not row.get('demandLinks') and not any(
            m.get('pushed') for m in _rows(row.get('matches'))):
        row['status'] = 'manual'


def prepare_enterprise_edits(incoming, state, actor):
    """Accept a single profile delta or the existing full-library sync format."""
    patches = incoming.get('OPS_ENT')
    if not patches or not isinstance(patches, list) or len(_rows(patches)) != len(patches):
        return  # Sync route owns validation and empty payload protection.
    projected = dict(state, OPS_ENT=copy.deepcopy(state.get('OPS_ENT', [])))
    projected['PROJECTS'] = {key: dict(p, funnel=copy.deepcopy(p.get('funnel')))
                             for key, p in _dict(state.get('PROJECTS')).items() if isinstance(p, dict)}
    refresh_enterprise_links(projected)
    rows = projected['OPS_ENT']
    index = {_enterprise_id(r.get('id')): r for r in rows}
    counts = Counter(_enterprise_id(r.get('id')) for r in rows)
    deleted = set(state.get('DELETED_OPS_ENT') or [])
    if isinstance(incoming.get('DELETED_OPS_ENT'), list):
        deleted.update(x for x in incoming['DELETED_OPS_ENT'] if isinstance(x, str))
    promoting = any(r.get('promoteConfirmed') is True for r in patches)
    if promoting and len(patches) != 1:
        raise AuthError(409, 'enterprise_changed', '请一次只认领一家企业')
    seen, merged = set(), []
    for patch in patches:
        rid = _enterprise_id(patch.get('id'))
        row = index.get(rid) if rid else None
        if rid and (rid in seen or counts[rid] > 1):
            raise AuthError(409, 'enterprise_changed', '企业编号不唯一，请刷新后核对')
        seen.add(rid)
        if promoting:
            if (not row or rid in deleted or row.get('linkedOnly') is not True
                    or patch.get('linkedOnly') is not False or len(row.get('demandLinks', [])) != 1
                    or row.get('entityRevision') != patch.get('entityRevision')):
                raise AuthError(409, 'enterprise_changed', '待认领记录已变化，请刷新后核对')
            now = time.time_ns() // 1000000
            if 'promoteTargetId' in patch:
                target_id = _enterprise_id(patch['promoteTargetId'])
                target = index.get(target_id)
                link = row['demandLinks'][0]
                if (not target_id or not target or counts[target_id] != 1 or target_id in deleted
                        or target.get('linkedOnly') or _str(target.get('name')) != link['clueName']
                        or any(l['projectKey'] == link['projectKey'] for l in target.get('demandLinks', []))):
                    raise AuthError(409, 'enterprise_target_changed', '请核对同名正式档案及其已有需求关联')
                target.setdefault('claimedOrigins', {})[rid] = {'actor': actor, 'at': now}
                continue
            row.update(linkedOnly=False, promotedBy=actor, promotedAt=now)
        elif row and row.get('entityRevision') and row['entityRevision'] != patch.get('entityRevision'):
            # Never overwrite managed fields from a stale whole-library save.
            # A deliberate edit (one row with a revision) needs a conflict.
            if len(patches) == 1 and patch.get('entityRevision') and set(incoming) <= {'OPS_ENT', 'RESET_GEN'}:
                raise AuthError(409, 'enterprise_changed', '企业资料已更新，请刷新后再保存')
        elif row is None and rid and rid.startswith(_PREFIX):
            continue  # A vanished internal profile cannot be reimported.
        else:
            if row is None:
                row = {'id': patch['id']} if 'id' in patch else {}
            _edit(row, patch)
        merged.append(row)
    # A CSV replacement may omit ordinary rows. Never lose a managed profile
    # without an explicit tombstone. A single-row patch preserves all others.
    for row in rows:
        rid = _enterprise_id(row.get('id'))
        if rid not in seen and (len(patches) == 1 or 'entityRevision' in row or row.get('claimedOrigins')):
            merged.append(row)
    if len(patches) == 1:
        # Single-record writes should not reorder the rest of the table.
        order = {_enterprise_id(r.get('id')): i for i, r in enumerate(rows)}
        merged.sort(key=lambda r: order.get(_enterprise_id(r.get('id')), len(rows)))
    incoming['OPS_ENT'] = merged
