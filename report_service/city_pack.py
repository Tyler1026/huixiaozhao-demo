"""A short, resumable public-research pipeline, independent of the 16-chapter report."""
from __future__ import annotations

import copy
import logging
import os
import threading
import time

from . import city_collect, city_facts, city_gaps, city_usage
from .city_pack_store import CityPackStore, PackError
from .full_contract import canonical_url

logger = logging.getLogger(__name__)
TOPICS = ('城市基础', '产业基础', '存量企业', '空间载体', '政策规划', '区域竞争')
BATCH = 3
MAX_ROUNDS = 2   # original survey and one gap-directed wave


def _verified(facts):
    return [f for f in facts if f['status'] == 'verified']


def _counts(info, data):
    stats = info['stats']
    stats['documents'] = len(data['documents'])
    for label in ('verified', 'pending', 'conflict'):
        stats[label] = sum(f['status'] == label for f in data['facts'])
    stats['gaps'] = [name for name in TOPICS if not any(
        f['topic'] == name for f in _verified(data['facts']))]
    stats['failedQueries'] = len(data['errors'])


def _previous(store, data):
    if data['previous']:
        return store.read(data['previous'])[1]
    return {'documents': [], 'facts': []}


def _schedule(info, data, tasks):
    data.update(tasks=tasks, cursor=0, step='search')
    info.update(status='supplementing' if data['round'] else 'collecting',
                progress=('补查缺口' if data['round'] else '采集公开原文') + f" 0/{len(tasks)}")


def _collect(store, info, data, provider):
    start = data['cursor']
    tasks = data['tasks'][start:start + BATCH]
    routed = 'initialTasks' in data
    if routed:
        # One deadline per tier. Never charge a supplementary model for a
        # completed primary task or mix the Max budget into another tier.
        for i, task in enumerate(tasks):
            if task['tier'] != tasks[0]['tier']:
                tasks = tasks[:i]
                break
    prior = _previous(store, data)
    old = {row['id']:row for row in prior['documents'] + data['documents']}
    cache = {}
    for doc in store.restore(list(old.values())):
        for url in doc.get('urls', []) + [doc['url']]:
            cache[canonical_url(url)] = doc
    if routed:
        for source in (prior, data):
            cache.update({('pdf', key): links for key, links in source.get('pdfIndex', {}).items()})
    result = city_collect.collect(tasks, provider, cache=cache, max_workers=BATCH)
    metrics = result['metrics']
    if routed:
        data.setdefault('pdfIndex', {}).update(metrics.pop('pdfIndex', {}))
    # Attempt counters survive a checkpoint rollback. Committed metrics below
    # describe logical tasks, so retries do not inflate the final hit rate.
    stats = info['stats']
    stats['queries'] += len(tasks)
    stats['failedAttempts'] = stats.get('failedAttempts', 0) + metrics['failed']
    if routed:
        seen = {r['id'] for r in data['metrics'].get('searchReceipts', [])}
        retried = sum(task['id'] in seen for task in tasks)
        stats['retriedQueries'] = stats.get('retriedQueries', 0) + retried
        receipts = metrics.pop('searchReceipts', [])
        data['metrics'].setdefault('searchReceipts', []).extend(receipts)
        if receipts and all(r.get('httpStatus') in (401, 403) for r in receipts):
            # A rejected key cannot be repaired by spending the remaining
            # queries. Retain this checkpoint for explicit retry after repair.
            info.update(status='failed', progress='已保留检查点',
                        error='联网检索授权失败，请核对该档位的密钥和访问权限后重试')
            return
        # Persist successful siblings now. Requeue only a timed-out initial
        # discovery once, never a document timeout or a second paid supplement.
        timed_out = {e['id'] for e in result['errors'] if e['code'] == 'timeout'}
        retry = [dict(t, retry=True) for t in tasks
                 if t['tier'] == 'high' and t['id'] in timed_out and not t.get('retry')]
        if retry:
            data['tasks'].extend(retry)
            retry_ids = {t['id'] for t in retry}
            result['errors'] = [e for e in result['errors'] if e['id'] not in retry_ids]
            for field in ('tasks', 'queries', 'failed'):
                metrics[field] -= len(retry)
    elif data['attempts']:
        stats['retriedQueries'] = stats.get('retriedQueries', 0) + len(tasks)
    for key, n in metrics.items():
        if isinstance(n, (int, float)):
            data['metrics'][key] = data['metrics'].get(key, 0) + n
    if not routed and not result['documents'] and any(
            e['code'] in ('configuration', 'search_failed', 'timeout') for e in result['errors']):
        raise PackError('未能取得原文，请检查检索服务后重试')
    data['errors'].extend(result['errors'])
    # Only new bodies need to be written. Keep the content-addressed references
    # in the checkpoint so an incremental refresh cannot mutate an older version.
    ids = {d['id'] for d in result['documents']}
    matching = store.restore([doc for doc in data['documents'] if doc['id'] in ids])
    retained = [doc for doc in data['documents'] if doc['id'] not in ids]
    data['documents'] = retained + city_collect.merge_documents(matching + result['documents'])
    data['cursor'] += len(tasks)
    info.update(status='supplementing' if data['round'] else 'collecting',
                progress=('补查缺口' if data['round'] else '采集公开原文') +
                         f" {data['cursor']}/{len(data['tasks'])}")
    if data['cursor'] < len(data['tasks']):
        return
    if not routed and not data['documents']:
        raise PackError('未找到可归档的公开原文，请稍后重试')
    present = {doc['id'] for doc in data['documents']}
    if not data['round']:
        # Never promote a pending item, or lose a negative finding because
        # the same original also supports an unrelated verified fact.
        # Body caching is independent of the reviewer version. Never reuse
        # older approvals when the model or the evidence rules change.
        same_profile = prior.get('researchProfile') == data.get('researchProfile')
        safe = (present if same_profile else set()) - {ref['doc_id'] for f in prior['facts'] if f['status'] == 'conflict'
                          for ref in f['evidence']}
        # Re-evaluate the entire group when one of several supporting
        # documents has changed, disappeared or is disputed.
        groups = [{r['doc_id'] for r in f['evidence']} for f in _verified(prior['facts'])]
        before = None
        while before != safe:
            before = safe.copy()
            for group in groups:
                if group - safe:
                    safe.difference_update(group)
        processed = {uid for group in groups if group <= safe for uid in group}
        data['processed'] = sorted(processed)
        data['facts'] = [f for f in prior['facts'] if f['evidence']
                         and all(e['doc_id'] in processed for e in f['evidence'])]
        info['stats']['priorVerified'] = len(_verified(prior['facts']))
        info['stats']['reused'] = len(data['processed'])
    pending = [doc['id'] for doc in data['documents'] if doc['id'] not in data['processed']]
    data.update(step='extract', queue=pending, total=len(pending))
    info.update(status='extracting', progress=f'提取城市和产业事实，剩余 {len(pending)} 份原文')


def _complete(provider, system, prompt, receipt=None):
    messages = [{'role':'system', 'content':system}, {'role':'user', 'content':prompt}]
    answer = provider._chat(messages, max_tokens=getattr(provider, 'max_fact_tokens', 6000), json_mode=True)
    if receipt is not None and isinstance(answer, dict):
        receipt.update(city_usage.openai(answer))
    return provider._extract_text(answer)


def advance(store, info, data, provider):
    """One durable unit of work. Never hold a SQL or sync lock during retrieval."""
    province, city = info['province'], info['city']
    step = data['step']
    if provider is None or (step != 'plan' and 'initialTasks' in data and (
            not getattr(provider, 'tiered', False) or
            data.get('researchProfile') != getattr(provider, 'research_profile', None))):
        info.update(status='failed', progress='已保留检查点', error='请检查城市包模型配置并恢复原检索模式后重试')
        return

    def complete(system, prompt):
        stats = info['stats']
        stats['modelCalls'] = stats.get('modelCalls', 0) + 1
        counter = 'reviewCalls' if step == 'review' else 'extractionCalls'
        stats[counter] = stats.get(counter, 0) + 1
        if 'initialTasks' not in data:
            return _complete(provider, system, prompt)
        receipt = dict(stage=step, tier='gpt', model=provider.model_name, effort='high', round=data['round'])
        started = time.monotonic()
        try:
            answer = _complete(provider, system, prompt, receipt)
            receipt['completed'] = True
            return answer
        finally:
            receipt['elapsedMs'] = round((time.monotonic() - started) * 1000)
            data['metrics'].setdefault('modelReceipts', []).append(receipt)

    if step == 'plan':
        data.update(round=0, processed=[], researchProfile=getattr(provider, 'research_profile', None))
        if data['researchProfile']:
            data['metrics']['researchProfile'] = data['researchProfile']
        data.pop('initialTasks', None)
        for field in ('coverage', 'initialCoverage', 'supplements'):
            data['metrics'].pop(field, None)
        initial = city_collect.plan(province, city)
        if getattr(provider, 'tiered', False):
            initial = [dict(t, number=i, tier='high') for i, t in enumerate(initial, 1)]
            data['initialTasks'] = list(initial)
        _schedule(info, data, initial)
    elif step == 'search':
        _collect(store, info, data, provider)
    elif step in ('extract', 'review') and data['queue']:
        ids = data['queue'][:BATCH]
        docs = store.restore([row for row in data['documents'] if row['id'] in ids])
        if step == 'extract':
            data['candidates'] = city_facts.extract(docs, province, city, complete)
            data['step'] = 'review'
            info.update(status='reviewing', progress=f"校验本批 {len(data['candidates'])} 条候选事实及原文")
        else:
            fresh = city_facts.review(data['candidates'], docs, province, city, complete) if data['candidates'] else []
            data['facts'] = city_facts.merge_facts(data['facts'] + fresh)
            del data['candidates']
            data['processed'].extend(ids)
            del data['queue'][:BATCH]
            data['step'] = 'extract'
            info.update(status='extracting', progress=f"已复核 {data['total']-len(data['queue'])}/{data['total']} 份原文")
    elif step == 'extract':
        documents = store.restore(data['documents'])
        data['facts'] = city_facts.cross_check(data['facts'], documents)
        tasks = []
        if 'initialTasks' in data:
            initial = data['initialTasks']
            coverage = city_gaps.assess(initial, documents, data['facts'], data['errors'])
            data['metrics']['coverage'] = coverage
            if data['round'] + 1 < MAX_ROUNDS:
                tasks = city_gaps.supplement(initial, coverage)
                data['metrics'].update(initialCoverage=coverage, supplements=tasks)
        elif data['round'] + 1 < MAX_ROUNDS:
            tasks = city_facts.supplement(data['facts'], province, city)
        if tasks:
            data['round'] += 1
            _schedule(info, data, tasks[:6])
        else:
            from .city_delivery import validate_package
            validate_package(info, data, documents)
            data['step'] = 'done'
            info.update(status='ready', progress='待管理员查看并分发')
    else:
        raise PackError('无法识别的任务状态')
    _counts(info, data)
    if info['status'] == 'ready':
        prior = info['stats'].get('priorVerified', 0)
        if prior > info['stats']['verified']:
            info['progress'] += f'。上版有 {prior} 条核验事实，本版覆盖减少，请核对后再分发'
        if info['stats']['gaps']:
            info['progress'] += '，尚缺' + '、'.join(info['stats']['gaps'])
        if data['errors']:
            info['progress'] += f"（{len(data['errors'])} 项采集未完成）"


def run_once(store, provider):
    job = store.claim()
    if not job:
        return False
    token, info, original = job
    original['metrics'].setdefault('queueMs', max(0, store.now() - info['createdAt']))
    data = copy.deepcopy(original)
    stop = threading.Event()

    def renew():
        while not stop.wait(40):
            try:
                store.renew(info['id'], token)
            except Exception:
                logger.warning('city pack heartbeat unavailable')
                return

    threading.Thread(target=renew, daemon=True).start()
    started = time.monotonic()
    delay = 0
    try:
        advance(store, info, data, provider)
        data['attempts'] = 0
        if info['status'] != 'failed':
            info['error'] = ''
    except Exception as error:
        logger.warning('city pack step failed %s %s', original['step'], type(error).__name__)
        # Keep usage even when rolling extraction back to its last checkpoint.
        for key in ('modelReceipts', 'searchReceipts'):
            if key in data['metrics']:
                original['metrics'][key] = data['metrics'][key]
        data = original
        data['attempts'] += 1
        if data['attempts'] >= 3 or (data['step'] == 'extract' and not data['queue']):
            info.update(status='failed', progress='已保留检查点',
                        error=str(error) if isinstance(error, PackError) else '当前步骤未完成，请核查服务后重试')
            # A completed survey without enough evidence needs new retrieval,
            # not endless attempts to publish exactly the same thin package.
            if ((data['step'] == 'extract' and not data['queue'])
                    or (data['step'] == 'search' and not data['documents'])):
                data['restartOnRetry'] = True
        else:
            delay = 10 * data['attempts']
            info['progress'] = f'当前步骤将在 {delay} 秒后重试'
    finally:
        stop.set()
    timings = data['metrics'].setdefault('stageMs', {})
    stage = original['step']
    elapsed = round((time.monotonic() - started) * 1000)
    timings[stage] = timings.get(stage, 0) + elapsed
    if original.get('round'):
        supplement = data['metrics'].setdefault('supplementStageMs', {})
        supplement[stage] = supplement.get(stage, 0) + elapsed
    if 'initialTasks' in data:
        data['metrics']['cost'] = city_usage.totals(data['metrics'])
    store.save(token, info, data, delay)
    return True


def start_worker(store, env):
    """Separate polling keeps legacy reports and monthly schedules responsive."""
    from .city_model import city_provider
    parent = os.getppid()

    def poll():
        packs = None
        while os.getppid() == parent:
            try:
                if packs is None:
                    packs = CityPackStore(store)
                    try:
                        live = city_provider(env)
                    except ValueError:
                        # Surface invalid configuration on the affected pack,
                        # without disabling other report jobs on the same host.
                        live = None
                if (live is None or live.enabled) and run_once(packs, live):
                    continue
            except Exception as error:
                packs = None
                logger.warning('city pack worker unavailable %s', type(error).__name__)
            time.sleep(5)

    threading.Thread(target=poll, name='city-pack-worker', daemon=True).start()
