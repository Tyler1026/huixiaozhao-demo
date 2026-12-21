"""Transactional invitation management; no network or storage at import time."""
import copy
import json
import re
import secrets
import time
import unicodedata

from .auth import AuthError, require_session, _invitation
from .city_workspaces import (get_city_workspace, get_org_workspace, iter_workspaces,
                              next_month_report_at, resolve_city_workspace, _region_text)


def _text(value, name, limit=128, optional=False):
    if not isinstance(value, str):
        if optional and value is None:
            return ''
        raise AuthError(400, 'invalid_input', name + '格式不正确')
    value = value.strip()
    if (not value and not optional) or len(value) > limit or any(unicodedata.category(c).startswith('C') or c in '<>' for c in value):
        raise AuthError(400, 'invalid_input', name + '格式不正确')
    return value


def _load(session):
    try:
        value = json.loads(session.read())
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except Exception:
        raise AuthError(503, 'storage_unavailable', '账户服务暂不可用') from None


def _save(session, state):
    try:
        ok = session.write(json.dumps(state, ensure_ascii=False))
    except Exception:
        ok = False
    if ok is not True:
        raise AuthError(503, 'storage_unavailable', '尚未保存，请重试')


def _creation_binding(state, city, province, org_name, creation_id):
    """Retry the same creation safely. Never infer an invitation from a name."""
    if not province or not re.fullmatch(r'[A-Za-z0-9_-]{8,96}', creation_id):
        raise AuthError(400, 'invalid_input', '新开机构需要省份和有效的开通请求编号')
    # These fields become report queue inputs. Reject a path-like label at
    # signup, before accepting a subscription that could never be scheduled.
    if any(c in '/\\' for c in city + province):
        raise AuthError(400, 'invalid_input', '省份和城市请分别填写，名称中不能包含斜杠')
    for label, record in iter_workspaces(state):
        if record.get('creationId') == creation_id:
            if (label, record['province'], record.get('orgName')) != (city, province, org_name):
                raise AuthError(409, 'creation_conflict', '开通请求已被使用，请刷新后核对机构')
            return record
        if ('orgName' in record and _region_text(label, '市') == _region_text(city, '市')
                and _region_text(record['province'], '省市') == _region_text(province, '省市')
                and unicodedata.normalize('NFKC', record['orgName']).casefold()
                == unicodedata.normalize('NFKC', org_name).casefold()):
            raise AuthError(409, 'institution_exists', '该地区已有同名机构，请在已有机构中核对并获取邀请码')
    return None


def _project(city, key, org_name):
    # Historical "base" reports can contain customer uploads and interviews.
    # Keep the section template only, even when a city package pointer exists.
    sections = [dict(icon=icon, t=title, sub='待补充材料', tag='公开信息', known=[], calls=calls)
                for icon, title, calls in (
                    ('🏭', '主导产业与产业链', ['城市公开信息', '产业链图谱']),
                    ('🏢', '园区与承载条件', ['园区基础资料', '政府官网']),
                    ('🏗️', '链主与存量企业', ['企业名录', '工商信息']),
                    ('📜', '政策、规划与领导关注', ['政府工作报告', '领导发言']))]
    return dict(id=key, workspaceId=key, city=city, org=org_name or city + '招商局', who='负责人',
                topic=city + '产业链招引', stage=1, kb=sections, report=None, clues=[])


def manage_invite(body, session, *, headers=None, token=None, admin_config=None, now=None):
    if not isinstance(body, dict):
        raise AuthError(400, 'invalid_input', '请求格式不正确')
    state = _load(session)
    actor = require_session(headers or {}, state, token=token, admin_config=admin_config, now=now)
    if actor.get('scope') != 'admin':
        raise AuthError(403, 'admin_required', '请使用管理端账号登录')
    invitations = state.setdefault('INVITE_CODES', {})
    projects = state.setdefault('PROJECTS', {})
    if not isinstance(invitations, dict) or not isinstance(projects, dict):
        raise AuthError(503, 'storage_unavailable', '邀请码数据暂不可用')
    action = body.get('action')
    result = {}
    if action == 'create':
        # Newly named institutions opt in. Preserve the historical city API default.
        monthly_enabled = body.get('monthlyEnabled', 'orgName' not in body)
        if type(monthly_enabled) is not bool:
            raise AuthError(400, 'invalid_input', '月度更新选项格式不正确')
        city = _text(body.get('city'), '城市', 128)
        province = _text(body.get('province'), '省份', 128, optional=True)
        email = _text(body.get('distributedEmail'), '分发邮箱', 254, optional=True)
        if email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
            raise AuthError(400, 'invalid_email', '请填写有效邮箱')
        now_seconds = time.time() if now is None else now
        org_name = ''
        if 'orgName' in body or 'creationId' in body:
            if 'projectKey' in body:
                raise AuthError(400, 'invalid_input', '新开机构不能同时指定已有工作区')
            org_name = _text(body.get('orgName'), '机构名称')
            creation_id = _text(body.get('creationId'), '开通请求编号', 96)
            canonical = _creation_binding(state, city, province, org_name, creation_id)
        else:
            key = _text(body['projectKey'], '工作区', 256) if 'projectKey' in body else None
            city, canonical = resolve_city_workspace(state, city, province, project_key=key)
        if canonical is not None:
            current_code = canonical['inviteCode']
            current_invite = invitations.get(current_code)
            if (not isinstance(current_invite, dict) or current_invite.get('city') != city
                    or current_invite.get('projKey') != canonical['projectKey']):
                raise AuthError(503, 'city_workspace_unavailable', '城市工作区配置暂不可用')
            try:
                _invitation({'inviteCode': current_code}, state, now_seconds)
            except AuthError as error:
                if error.code != 'invalid_invite':
                    raise
                if org_name:
                    # A late retry must not undo a deliberate revocation.
                    raise AuthError(409, 'invite_revoked', '机构已开通，请在已有机构中重新获取邀请码')
            else:
                return dict(ok=True, reused=True,
                            invite=dict(copy.deepcopy(invitations[current_code]), code=current_code),
                            project=copy.deepcopy(projects[canonical['projectKey']]),
                            cityWorkspace=copy.deepcopy(canonical))
        while True:
            code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(10))
            if code not in invitations:
                break
        if canonical is None:
            key = 'p' + secrets.token_hex(12)
            while key in projects:
                key = 'p' + secrets.token_hex(12)
            project = _project(city, key, org_name)
            if province:
                project['province'] = province
            projects[key] = project
            canonical = dict(projectKey=key, inviteCode=code, ownerUser=None,
                             province=province, createdAt=int(now_seconds * 1000),
                             monthlyEnabled=monthly_enabled,
                             nextReportAt=next_month_report_at(now_seconds) if monthly_enabled else 0)
            if org_name:
                canonical.update(city=city, orgName=org_name, creationId=creation_id)
                state.setdefault('ORG_WORKSPACES', {})[key] = canonical
            else:
                state.setdefault('CITY_WORKSPACES', {})[city] = canonical
            result['reused'] = False
        else:
            key = canonical['projectKey']
            project = projects[key]
            canonical['inviteCode'] = code
            result['reused'] = True
        invite = dict(city=city, projKey=key, role='member', createdBy=actor['user'],
                      createdAt=int(now_seconds * 1000),
                      revoked=False, usedBy=[], distributed=bool(email), distributedEmail=email)
        invitations[code] = invite
        result['project'] = copy.deepcopy(project)
        result['cityWorkspace'] = copy.deepcopy(canonical)
    else:
        code = _text(body.get('code'), '邀请码', 128).upper()
        invite = invitations.get(code)
        if not isinstance(invite, dict):
            raise AuthError(404, 'invite_not_found', '邀请码不存在')
        if action == 'revoke':
            invite['revoked'] = True
        elif action == 'distribution':
            if type(body.get('distributed')) is not bool:
                raise AuthError(400, 'invalid_input', '分发状态格式不正确')
            email = _text(body.get('distributedEmail'), '分发邮箱', 254, optional=True)
            if body['distributed'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
                raise AuthError(400, 'invalid_email', '请填写有效邮箱')
            invite['distributed'] = body['distributed']
            invite['distributedEmail'] = email if body['distributed'] else ''
        else:
            raise AuthError(400, 'invalid_action', '不支持的操作')
    _save(session, state)
    result.update(ok=True, invite=dict(copy.deepcopy(invite), code=code))
    return result


def manage_monthly_report(body, session, *, headers=None, token=None, admin_config=None, now=None):
    """Change only an existing canonical workspace's future monthly schedule.

    Called inside the same serialized transaction used by invitations and the
    monthly scheduler. Repeating the desired state never moves its due date.
    Existing report requests remain untouched, including pending/running jobs.
    """
    if not isinstance(body, dict) or body.get('action') != 'set_monthly':
        raise AuthError(400, 'invalid_action', '不支持的月度更新操作')
    state = _load(session)
    actor = require_session(headers or {}, state, token=token, admin_config=admin_config, now=now)
    if actor.get('scope') != 'admin':
        raise AuthError(403, 'admin_required', '请使用管理端账号登录')
    city = _text(body.get('city'), '城市', 128)
    key = _text(body.get('projectKey'), '工作区', 256)
    enabled = body.get('monthlyEnabled')
    expected_enabled = body.get('expectedMonthlyEnabled')
    expected_next = body.get('expectedNextReportAt')
    if (type(enabled) is not bool or type(expected_enabled) is not bool
            or type(expected_next) is not int or expected_next < 0):
        raise AuthError(400, 'invalid_input', '月度更新选项或原计划格式不正确')
    canonical = get_org_workspace(state, key) or get_city_workspace(state, city)
    if canonical is None or canonical['projectKey'] != key or canonical.get('city', city) != city:
        raise AuthError(404, 'city_workspace_not_found', '未找到对应地区主工作区，请刷新后重试')
    if canonical['monthlyEnabled'] == enabled:
        return dict(ok=True, changed=False, city=city, projectKey=key,
                    cityWorkspace=copy.deepcopy(canonical))
    if (canonical['monthlyEnabled'] != expected_enabled
            or canonical['nextReportAt'] != expected_next):
        raise AuthError(409, 'monthly_schedule_changed', '月度更新计划已变化，请刷新后重新操作')
    if enabled and not canonical['province'].strip():
        raise AuthError(409, 'monthly_province_required', '该地区缺少省级地区，暂不能启用月度更新')
    canonical['monthlyEnabled'] = enabled
    canonical['nextReportAt'] = next_month_report_at(time.time() if now is None else now) if enabled else 0
    _save(session, state)
    return dict(ok=True, changed=True, city=city, projectKey=key,
                cityWorkspace=copy.deepcopy(canonical))


def remove_member(body, session, *, headers=None, token=None, admin_config=None, now=None):
    if not isinstance(body, dict) or body.get('action') != 'remove':
        raise AuthError(400, 'invalid_action', '不支持的成员操作')
    state = _load(session)
    actor = require_session(headers or {}, state, token=token, admin_config=admin_config, now=now)
    key = _text(body.get('projKey'), '工作区', 256)
    user = _text(body.get('user'), '账号', 128).casefold()
    if user == actor['user'].strip().casefold():
        raise AuthError(400, 'cannot_remove_self', '不能在此移除自己')
    if actor.get('scope') != 'admin':
        if key != actor.get('projKey') or key not in actor.get('projectKeys', []):
            raise AuthError(403, 'workspace_forbidden', '无权管理此工作区')
        if actor.get('role') != 'owner':
            raise AuthError(403, 'owner_required', '仅工作区管理员可以移除成员')
    matches = [(field, k, v) for field in ('USER_PROFILES', 'CITY_ACCOUNTS')
               for k, v in (state.get(field) or {}).items()
               if isinstance(k, str) and k.strip().casefold() == user and isinstance(v, dict)]
    if len(matches) != 1:
        raise AuthError(404, 'member_not_found', '未找到该成员')
    field, account_key, profile = matches[0]
    memberships = profile.get('memberships')
    if memberships is None:
        memberships = ({profile['projKey']: dict(role=profile.get('role', 'member'),
                                                joinedAt=profile.get('ts', 0), city=profile.get('city'))}
                       if profile.get('projKey') else {})
    if not isinstance(memberships, dict) or key not in memberships:
        raise AuthError(404, 'member_not_found', '未找到该工作区成员')
    memberships = copy.deepcopy(memberships)
    removed = dict(memberships[key]) if isinstance(memberships[key], dict) else {}
    removed.update(active=False, removedAt=int((time.time() if now is None else now) * 1000))
    memberships[key] = removed
    profile['memberships'] = memberships
    state[field][account_key] = profile
    _save(session, state)
    return {'ok': True}
