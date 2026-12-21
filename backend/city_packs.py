"""Admin-only city edition management. Public research inputs never include a workspace."""
from __future__ import annotations

import copy
import json
from functools import lru_cache

from report_service.city_delivery import deliveries, materialize, publish, render, workspaces
from report_service.city_pack_store import CityPackStore, PackError
from .auth import AuthError, require_session
from .auth_routes import check_origin, error_response, require_admin, respond


@lru_cache(maxsize=1)
def _postgres(database_url):
    from report_service.full_postgres import PostgresFullStore
    return CityPackStore(PostgresFullStore(database_url))


def describe(info, history, data=None):
    result = dict(info, deliveries=history.get(info['id'], []))
    if data is not None:
        docs = {doc['id']: doc for doc in data['documents']}
        facts = copy.deepcopy(data['facts'])
        for fact in facts:
            for ref in fact['evidence']:
                doc = docs[ref['doc_id']]
                ref.update(url=doc['url'], title=doc['title'], scope=doc.get('scope'),
                           retrieved_at=doc.get('retrieved_at'), published=doc.get('published'))
        result.update(facts=facts, metrics=data['metrics'], errors=data['errors'],
                      report=render(info, data) if info['status'] == 'ready' else '')
    return result


def handle(handler, raw, session_factory, config, database_url, *, store=None):
    try:
        check_origin(handler.headers)
        if len(raw) > 4096:
            raise PackError('城市包操作参数过长')
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise PackError('城市包操作参数格式不正确') from None
        action = body.get('action') if isinstance(body, dict) else None
        if action not in ('create', 'detail', 'retry', 'publish', 'list'):
            raise PackError('请选择城市包操作')
        if store is None and not database_url:
            raise PackError('请先配置报告任务数据库与研究服务')
        store = store or _postgres(database_url)
        if action in ('detail', 'publish'):
            info, data = store.read(body.get('id'))
        # The HTTP dispatcher checks the operator before entry. Render expensive
        # artifacts outside the sync write lock, then verify the live session
        # and the exact recipient again in the same transaction as publication.
        if action == 'publish':
            artifact = materialize(info, data, store.restore(data['documents']))
        with session_factory() as session:
            state = json.loads(session.read())
            actor = require_session(handler.headers, state, admin_config=config)
            require_admin(actor)
            if action == 'list':
                history = deliveries(state)
                result = dict(packs=[describe(item, history) for item in store.list()], workspaces=workspaces(state))
            else:
                if action == 'create':
                    info = store.create(body.get('province'), body.get('city'))
                elif action == 'retry':
                    info = store.retry(body.get('id'))
                elif action == 'publish':
                    changed = publish(state, body.get('projectKey'), info, data, artifact, store.now(), actor['user'])
                    if changed and not session.write(json.dumps(state, ensure_ascii=False, allow_nan=False)):
                        raise AuthError(503, 'storage_unavailable', '城市包未分发，请重试')
                result = dict(pack=describe(info, deliveries(state), data if action in ('detail','publish') else None))
        return respond(handler, 200, dict(ok=True, **result))
    except AuthError as error:
        return error_response(handler, error)
    except PackError as error:
        return respond(handler, 409, dict(ok=False, error=str(error), message=str(error)))
    except Exception:
        return error_response(handler, AuthError(503, 'storage_unavailable', '暂时无法处理城市包，请刷新后重试'))
