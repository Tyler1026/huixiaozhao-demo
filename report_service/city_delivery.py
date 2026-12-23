"""Project a reviewed city edition into the existing report, knowledge and ZIP contracts."""
from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile

from backend.city_report_evidence import MAX_EVIDENCE, ORIGINAL_RETRIEVALS
from backend.city_workspaces import iter_workspaces
from .city_pack_store import PackError, digest, encode, region_key
from .providers import validate_https_url
from .website_queue import TOPICS as KB_TOPICS, _replace_base_topics

EDITION = 'city-pack-v1'
SECTIONS = {'城市基础': 1, '产业基础': 0, '存量企业': 2, '空间载体': 1, '政策规划': 3, '区域竞争': 0}


def verified(data):
    return [fact for fact in data['facts'] if fact['status'] == 'verified']


def _line(fact):
    parts = [fact.get(k) for k in ('period', 'subject', 'predicate', 'value')]
    if fact.get('site') and fact.get('company') and fact['company'] != fact['subject']:
        parts.insert(1, '（披露主体 ' + fact['company'] + '）')
    if (fact.get('location') and fact.get('location_basis') == 'explicit_site'
            and fact['location'] not in fact['subject']):
        parts.insert(2, '在' + fact['location'])
    line = ' '.join(part for part in parts if part)
    if fact.get('industry_scope'):
        line += f"（原文同句列示{fact['industry_scope']}）"
    if fact.get('supplier') and fact.get('buyer'):
        line += f"（供应方 {fact['supplier']}，采购方 {fact['buyer']}）"
    if fact.get('phase') == 'planned':
        line += '（规划事项，实际进度待核）'
    if fact.get('location_basis') == 'name_only' or fact.get('phase') == 'delivery':
        line += '（企业披露，生产地点及持续供货能力需另行核实）'
    return line


def render(info, data, *, brief=False):
    by_id = {doc['id']:doc for doc in data['documents']}
    rows = [f"{info['province']} · {info['city']}城市研究  V{info['version']}",
            '公开资料核验简报' if brief else '公开资料核验报告',
            '仅列审核通过的事实。未采集到资料的环节不能据此判定为缺失或薄弱。']
    sources = {}
    for topic in SECTIONS:
        facts = [f for f in verified(data) if f['topic'] == topic]
        rows.append('\n' + topic)
        if not facts:
            rows.append('尚无通过核验的公开事实，需补查。')
        for fact in facts[:2] if brief else facts:
            labels = []
            for doc_id in dict.fromkeys(ref['doc_id'] for ref in fact['evidence']):
                labels.append(str(sources.setdefault(doc_id, len(sources)+1)))
            rows.append('· ' + _line(fact) + ' [' + '、'.join(labels) + ']')
    rows.append('\n公开来源')
    for doc_id, n in sources.items():
        doc = by_id[doc_id]
        rows.append(f"[{n}] {doc.get('title') or '原文'}  {doc.get('published') or '发布日期待核'}\n{doc['url']}")
    return '\n'.join(rows)


def _evidence(info, data, docs):
    # Keep one complete acquired body per document. Only approved claims leave
    # the admin view. Retrieval must still validate the verbatim text itself.
    valid, pending, disputed = set(), set(), set()
    for fact in data['facts']:
        group = {'verified':valid, 'conflict':disputed, 'pending':pending}[fact['status']]
        for ref in fact['evidence']:
            group.add((ref['doc_id'], ref['start'], ref['end']))
    excluded = disputed | (pending - valid)
    payload = dict(version=EDITION, edition=info['version'], packageId=info['id'],
                   synthetic=False, city=info['city'], province=info['province'],
                   stages={'public_originals': {'evidence':[]}}, facts=verified(data))
    required = {uid for uid, start, end in valid}
    rows = payload['stages']['public_originals']['evidence']
    size = len(encode(payload).encode()) + 128
    omitted = 0
    for doc in sorted(docs, key=lambda doc: doc['id'] not in required):
        row = {k:v for k,v in doc.items() if k not in ('text','hits')}
        row['excerpt'] = doc['text']
        row['excludedRanges'] = sorted([start,end] for uid,start,end in excluded if uid == doc['id'])
        row['conflictRanges'] = sorted([start,end] for uid,start,end in disputed if uid == doc['id'])
        cost = len(encode(row).encode()) + 1
        if size + cost > MAX_EVIDENCE and doc['id'] not in required:
            # Do not split a long original or omit any approved citation.
            # The central archive still holds all public discovery documents.
            omitted += 1
            continue
        rows.append(row)
        size += cost
    payload['omittedBackgroundDocuments'] = omitted
    return encode(payload).encode()


def validate_package(info, data, docs):
    index = {doc['id']:doc for doc in docs}
    for doc in docs:
        if (doc['retrieval'] not in ORIGINAL_RETRIEVALS or digest(doc['text']) != doc['id']
                or not 20 <= len(doc['text']) <= 120000):
            raise PackError('原始资料不可核对')
        validate_https_url(doc['url'])
    facts = verified(data)
    if not facts:
        raise PackError('没有审核通过的事实，未生成可交付版本')
    for fact in facts:
        if fact['topic'] not in SECTIONS or not fact['evidence']:
            raise PackError('核验事实没有原文依据')
        for ref in fact['evidence']:
            doc = index.get(ref['doc_id'])
            if (not doc or not ref.get('quote') or ref['quote'] not in doc['text']
                    or doc['text'][ref['start']:ref['end']] != ref['quote']):
                raise PackError('核验事实和存档原文不一致')
    if len(_evidence(info, data, docs)) > MAX_EVIDENCE:
        raise PackError('原文超过现有研究附件可读取范围，不能截断后发布')


def _word(text):
    from docx import Document
    from .word_export import set_page_margins, add_styled_paragraph, add_heading_styled
    doc, buf = Document(), io.BytesIO()
    set_page_margins(doc)
    for i, raw in enumerate(text.splitlines()):
        line = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', raw)
        if i == 0 or line in SECTIONS or line == '公开来源':
            add_heading_styled(doc, line, 1 if i == 0 else 2)
        elif line:
            add_styled_paragraph(doc, line, 11 if line.startswith('https://') else 12)
    doc.save(buf)
    return buf.getvalue()


def materialize(info, data, docs):
    if info['status'] != 'ready':
        raise PackError('请先完成城市包研究与审核')
    validate_package(info, data, docs)
    full, brief = render(info, data), render(info, data, brief=True)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr('evidence.json', _evidence(info, data, docs))
        bundle.writestr('city_report.txt', full)
    files = []
    for kind, name, content in [('full', '城市研究报告.docx', _word(full)),
                                ('short', '城市研究简报.docx', _word(brief)),
                                ('research', '城市研究附件.zip', archive.getvalue())]:
        files.append(dict(kind=kind, name=f"{info['city']}_V{info['version']}_{name}",
                          sha256=hashlib.sha256(content).hexdigest(),
                          b64=base64.b64encode(content).decode('ascii')))
    return files, brief


def workspaces(state):
    return [dict(key=row['projectKey'], city=city, province=row['province'],
                 orgName=row.get('orgName') or state['PROJECTS'][row['projectKey']].get('org') or city)
            for city, row in iter_workspaces(state, skip_invalid=True)]


def deliveries(state):
    result = {}
    for row in state.get('REPORT_REQUESTS') or []:
        if row.get('engine') == EDITION and row.get('pushed'):
            result.setdefault(row['cityPackId'], []).append(dict(key=row['projectKey'], ts=row['doneTs']))
    return result


def publish(state, key, info, data, artifact, stamp, actor):
    target = next((w for w in workspaces(state) if w['key'] == key), None)
    if (not target or region_key(target['province'], target['city']) != region_key(info['province'], info['city'])
            or info['status'] != 'ready'):
        raise PackError('请明确选择同省市的目标机构和已完成的城市包')
    project = state['PROJECTS'][key]
    requests = state.setdefault('REPORT_REQUESTS', [])
    reqid = 'rrpack' + digest(info['id'] + '/' + key)[:32]
    current = project.get('baseReportVersion')
    if not isinstance(current, dict):
        current = {}
    if current.get('requestId') == reqid:
        return False
    if (current.get('cityPackVersion', 0) >= info['version']
            or any(r.get('id') == reqid for r in requests)):
        raise PackError('该机构已使用更新的研究版本，请重新核对')
    if project.get('province') and region_key(project['province'], project['city']) != region_key(
            info['province'], info['city']):
        raise PackError('工作区登记省份不一致，无法分发')
    if not project.get('province'):
        project['province'] = target['province']
    # Do not let an in-flight automatic monthly update silently replace
    # this reviewed edition. Its files remain available for manual release.
    for request in requests:
        if (request.get('projectKey') == key and request.get('autoPublish') and not request.get('pushed')
                and request.get('status') not in ('cancelled','failed')):
            request['requiresPackReview'] = True
    files, text = artifact
    version = dict(requestId=reqid, requestedAt=stamp, publishedAt=stamp,
                   cityPackId=info['id'], cityPackVersion=info['version'])
    topics = [dict(icon=icon, t=name, sub='城市包公开资料', tag='已核验', known=[], calls=[])
              for icon, name, _ in KB_TOPICS]
    originals = {doc['id']:doc for doc in data['documents']}
    for fact in verified(data):
        urls = list(dict.fromkeys(originals[e['doc_id']]['url'] for e in fact['evidence']))
        topics[SECTIONS[fact['topic']]]['known'].append(dict(
            text=fact['topic']+' · '+_line(fact), urls=urls, url=urls[0],
            nature='base', origin='report', reportRequestId=reqid, ts=stamp,
            sourceFile='city_report.txt', cite='city_report.txt', factId=fact['id']))
    topic = target['city'] + '产业链招引'
    # Retain all direction-specific reports, per-park uploads and corrections.
    report = state.setdefault('REPORTSTATE', {}).setdefault(key, {})
    project.update(kb=_replace_base_topics(project.get('kb', []), topics),
                   reportRequestId=reqid, reportFiles=files, baseReportTopic=topic, baseReportVersion=version)
    report.update(topic=topic, text=text, phase=2, ts=stamp, score=None, scoreStatus='unavailable',
                  scoreBasis='逐条核验公开事实', checkVerdictCounts={}, sourceReportId=reqid, baseReportVersion=version)
    for field, value in (('aiReportByTopic', text), ('tsByTopic', stamp), ('phaseByTopic', 2)):
        report.setdefault(field, {})[topic] = value
    requests.append(dict(id=reqid, engine=EDITION, cityPackId=info['id'], projectKey=key,
                         targetWorkspaceKey=key, city=target['city'], province=target['province'],
                         status='done', pushed=True, files=files, ts=stamp, doneTs=stamp,
                         chunks=len(verified(data)), by=actor))
    return True
