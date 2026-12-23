"""Deterministic checks for factual premises inside otherwise free prose.

The unit of support is one clause of one cited excerpt. These checks are
deliberately narrower than editorial review. They run even on approved text.
"""
from __future__ import annotations

import re
import unicodedata

from report_service.full_synthesis import _claim_regions, _claim_years, _metric_groups


def _dense(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value or ''))


# Never pool a number from one sentence with the entity, time or metric of another.
_SPLIT = re.compile(r'[。;!?]|(?<!\d),|,(?!\d)|但是|然而|但(?=其|该|已|[甲乙丙丁]|[^,。]{0,15}公司)')
_VALUE = re.compile(r'(?<![\d.])\d+(?:,\d{3})*(?:\.\d+)?(?:亿|万)?(?:美元|元|吨|亩|平方米|片|套|条|台|家|个|座|件|英寸|%|GW[hH]?|MW[hH]?)')
_METRIC = re.compile(r'固定资产投资|固投|总投资|合同(?:总价|金额)|实投|投资额|产值|年产量?|产能|产量|采购量|交付量|需求量|销售额|营收|营业收入')
_PLAN = re.compile(r'拟(?:建|投|签|于|在|达|开|提供)|计划|规划|预计|力争|有望|将(?:于|在|实现|建成|投|签)|目标|设计(?:规模|产能)|全部建成后|建成后|约定|承诺|意向书|将要|将于|即将|筹备|争取|预期')
_DENIED = re.compile(r'尚未|并未|并非|没有|未能|未曾|未予|未签|未投|未建|未开|未达|未交|未提交|未填报|尚无|不具备|无法|未披露|不生产|未生产|不负责|未确认|不代表|未获|未量产|未供货|未入驻|未批准|未通过|未取得|未提供|未给出|不再|撤回|取消|终止')
_BOUNDARY = re.compile(r'而非|不代表|不等于|不意味着|不构成|不据此|不足以|无法(?:确认|证明|认定|判断)|'
                       r'不能(?:由|将|把|认定|视为|确认|断言|证明|判断|说明)|不得(?:由|认定|推断)|'
                       r'尚无.{0,6}证据|未见.{0,6}(?:证据|材料)|能否|是否|有无|若经|如经')
_ACTUAL = re.compile(r'已(?:经)?|实际|现有|目前|当前|正式|完成|实现|转入|正在|成功|获批|获准|通过|取得')
_ACTOR = re.compile(r'[甲乙丙丁](?:方|公司|企业|集团|厂|项目)|[A-Z](?:公司|企业|集团|厂|项目)')
_LEGAL_NAME = re.compile(r'[\u3400-\u9fffA-Za-z0-9·()]{2,45}?(?:有限公司|有限责任公司|研究院|大学)')
# Match both a factual statement and a presupposition, e.g. "请对接已签约的企业".
_EVENTS = {
    'signing': r'签约|签(?:订|署).{0,10}(?:协议|合同)',
    'production': r'投产|投运|投用',
    'mass_production': r'批量生产|规模化生产|量产|批产',
    'local_production': r'(?:已(?:经)?|正在|目前|开始|正式|实现)(?:自行|自主|稳定)?生产(?!线|基地|条件|能力)',
    'capacity': r'(?:具备|拥有|形成|具有).{0,12}(?:生产|供应|制造|配套)能力',
    'stable_supply': r'(?:已|能|可|实现|保持|具备).{0,6}稳定(?:供应|供货|交付)',
    'procurement': r'(?:已(?:经)?|完成|正式|实际)(?:完成|签订)?采购(?!合同|需求|意向|条件|计划|安排|量|方)',
    'construction': r'建成|建设完成|完成.{0,12}建设',
    'settlement': r'入驻|落地运营',
    'submission': r'提交|填报|报送',
    'delivery': r'交付|供货',
    'qualification': r'(?:获批|获准|取得|通过|完成).{0,8}(?:准入|审批|验收|认证|客户验证)',
    'service': r'开放.{0,8}服务|服务.{0,5}开放',
    'orders': r'(?:签获|取得|获得|接到|确认|达成|已有).{0,12}(?:订单|采购需求|采购意向|采购合同)',
    'eligibility': r'(?:达到|满足|符合|超过).{0,12}(?:门槛|准入条件|申报条件)|可(?:直接)?(?:申领|享受|获批)',
    'intent': r'(?:表达|具有|有|明确|确认).{0,15}投资的?意向',
    'factory': r'可(?:立即|随时)?交付.{0,8}厂房|厂房.{0,12}可(?:立即|随时)?交付',
    'location': r'(?:厂址|生产基地|生产线|工厂|产线|基地)(?:地址)?(?:位于|在|设在|坐落于|落户)',
    'responsibility': r'负责.{0,24}(?:供应|生产|制造|研发|采购|销售)',
}
_EVENTS = {key: re.compile(value) for key, value in _EVENTS.items()}
_MILESTONES = {'signing', 'production', 'mass_production', 'construction',
               'settlement', 'submission', 'delivery', 'service',
               'local_production', 'procurement', 'qualification'}
_NOT_OCCURRED = re.compile(
    r'具备.{0,12}条件|(?:投产|投运|建成|签约|量产|交付|提交)(?:条件|目标|计划|意向|时间表|安排|可能|后将)|'
    r'拟|尚待|有待|待核|筹建|预计|准备|要求|应当|请.{0,28}(?:提交|填报|报送)|应于|须在|前完成|前提交|'
    r'尚不明确|能否|如果|若|一旦|可望|预定')
_FACILITY = re.compile(r'([\u3400-\u9fffA-Za-z0-9]{2,25}?)(?:工厂|产线|生产线|生产基地)')
_GENERIC = {'该', '本', '其', '当地', '本地', '上述', '企业', '项目', '项目公司', '该项目', '该企业',
            '该公司', '公司', '相关', '原有', '现有', '已有', '同类', '生产', '该市', '全市', '原材料'}


# Describing the contents of a dossier is different from denying a milestone.
# A closed list keeps modifiers like “已量产的企业” out of the exception.
_RECORD = r'(?:证据|证明|材料|资料|记录|文件|凭证|报告|数据)'
_ITEM = (r'(?:(?:企业|客户|产品|车企|试点|项目|测试)?'
         r'(?:产品|样件|样品|送样|测试|验证|认证|定点|场景|签约|投产|量产|批量生产|交付|供货|采购需求|订单|'
         r'供应主体|供应能力|牌号|生产阶段|认证阶段|供需缺口|供应缺口))')
_ITEMS = rf'{_ITEM}(?:[、和或及]{_ITEM})*'
_MISSING = re.compile(r'(?P<source>(?:本轮|本次|当前|现有|公开)?(?:证据|材料|资料|报告|原文))?'
                      r'(?:(?:暂|尚)?未(?:提供|给出|披露)|没有提供)')
_MISSING_LIST = re.compile(rf'(?:(?P<product>[\u3400-\u9fffA-Za-z]{{0,20}})供应商[、和或及])?'
                           rf'{_ITEMS}(?:的?(?P<record>{_RECORD}))?')
_FILE_LIST = (r'(?:园区|项目|建设|企业|客户|产品|工艺|技术|规划|工程|环评|准入|入驻|备案|认证|验证){1,3}'
              r'(?:批复|清单|文件|记录|材料|证明|报告|资料)')
_COLLECTION = rf'取得(?:{_ITEMS}的?{_RECORD}|{_FILE_LIST}(?:[、或及和]{_FILE_LIST})*)'
_CONDITION = re.compile(rf'(?P<pending>待|若|需|须)?{_COLLECTION}(?:之|以)?后')


def missing_records(clause, city):
    match = _MISSING.match(clause)
    if not match:
        return False
    body = clause[match.end():]
    for location in (city, re.sub(r'[省市区县]$', '', city or ''), '本地', '当地', '本市', '该市'):
        if location and body.startswith(location):
            body = body[len(location):].removeprefix('本地')
            break
    items = _MISSING_LIST.fullmatch(re.sub(r'^(?:该?(?:企业|公司|项目))?已[有经]?', '', body))
    if not items or not (match['source'] or items['record']):
        return False
    product = items['product'] or ''
    return not (_ACTUAL.search(product) or _DENIED.search(product)
                or re.search(r'但|却|仍|且|并|尚|确认|实现|属于|存在|具备', product)
                or any(pattern.search(product) for pattern in _EVENTS.values()))


def _without_record_condition(clause, following):
    # Only remove the collection step. A later instruction may itself assume
    # a customer, order or production stage that still needs original evidence.
    match = _CONDITION.match(clause)
    if match:
        tail = clause[match.end():]
        if (not tail and match['pending']) or (tail or following).startswith(('再', '方可', '才能')):
            return tail
    return clause


def unconfirmed_list(clause):
    # Scope ends at punctuation or a change of predicate. Do not remove just
    # the word '已', and never use an uncertainty statement as event evidence.
    match = re.fullmatch(r'(?:但|仍|尚)?(?:不能|无法|不足以)据此(?:确认|认定|证明|断言)'
                         r'([\u3400-\u9fffA-Za-z、]{2,70})', clause)
    return bool(match and not re.search(
        r'但|却|仍|另|而|实际|目前|现已|已经确认|经核实|经查|确实|同时|并|且|因|根据|后|所以|因此|'
        r'不|否认|没有|未|已知|对接|拜访|请|的企业|的公司|的项目|[甲乙丙丁]方', match[1]))


def _events(clause, *, evidence=False):
    if unconfirmed_list(clause):
        return set()
    result = set()
    for key, expression in _EVENTS.items():
        for index, match in enumerate(expression.finditer(clause)):
            # Additional checks can flag an embedded claim, but must never
            # promote a later mention in the excerpt into supporting evidence.
            if evidence and index:
                break
            # In “确认是否有…采购需求” the query is inside the event
            # pattern itself. Only excuse a question about named items.
            if (key == 'orders' and match[0].startswith('确认是否')
                    and re.fullmatch(rf'确认是否有(?:明确)?{_ITEMS}', clause[match.start():])):
                continue
            prefix = clause[:match.start()]
            if _BOUNDARY.search(re.split(r'但|却|并且|同时', prefix)[-1]):
                continue
            if (re.search(r'核实|核查|核对|查明|了解|询问|待核', prefix)
                    and not re.search(r'已|正式|完成|实现|成功|现有', clause[:match.end()])):
                continue
            # A request for records does not excuse a second, asserted milestone.
            if key in _MILESTONES:
                if (re.match(r'(?:时间|日期|数量|规模|进度|条件|情况|记录|计划)', clause[match.end():])
                        and not re.search(r'已|完成|实现|正式', prefix)):
                    continue
                if not _ACTUAL.search(clause[:match.end()]) and not re.search(
                        r'(?:投产|建成|投运|签约|提交|交付|量产)(?:了|并|的企业|的项目|$)', clause):
                    if evidence or not clause[match.end():].startswith(('企业', '项目')):
                        continue
            result.add(key)
            break
    if result & {'factory', 'stable_supply'}:
        result.discard('delivery')
    return result


def _metric(prefix):
    matches = list(_METRIC.finditer(prefix))
    if matches:
        key = matches[-1].group()
        return {'固投': '固定资产投资', '营收': '营业收入', '年产量': '产量'}.get(key, key)
    return next((key for key, _ in _metric_groups(prefix)), '')


def _amounts(clause):
    amounts = []
    start = 0
    for match in _VALUE.finditer(clause):
        prefix = clause[start:match.start()]
        amounts.append((match.group().replace(',', ''), _metric(prefix)))
        start = match.end()
    return amounts


def _anchors(claim, city):
    """Names, local scope and explicit time must remain on the same predicate."""
    anchors = set(_ACTOR.findall(claim))
    anchors.update(year + '年' for year in _claim_years(claim))
    anchors.update(_claim_regions(claim))
    short = re.sub(r'[省市区县]$', '', city or '')
    if short and (short in claim or re.search(r'本地|当地|本市|本区', claim)):
        anchors.add(short)
    for name in _LEGAL_NAME.findall(claim):
        anchors.add(re.sub(r'^(?:请|建议|先|再|联系|对接|据|向|与|由|原文披露)+', '', name))
    # Keep explicit short names on requests like “对接东港已投产企业”.
    subject = re.search(r'(?:^|对接|联系|拜访|核查|核实)([\u3400-\u9fffA-Za-z]{2,16}?)(?=已(?:经)?(?:正式)?(?:投产|量产|签约|提交|交付|生产|入驻))', claim)
    if subject:
        name = re.sub(r'^(?:建议|请|先|再|向|联系|对接|拜访|核查|核实|该|据|原文显示|公告显示)+', '', subject[1])
        if len(name) >= 2 and name not in _GENERIC and not name.endswith(('项目', '产线', '工厂', '生产线', '公司', '企业', '基地', '园区')):
            anchors.add(name)
    # A shorthand such as “成都项目” can refer to a city in a longer legal name.
    project = re.match(r'^(?:据|该)?([\u3400-\u9fff]{2,4})项目', claim)
    if project and project[1] not in {'本地', '当地', '该市', '该区', '上述', '相关', '该企业'}:
        anchors.add(project[1])
    # Distinguish named facilities from a neighbouring factory in the same city.
    for name in _FACILITY.findall(claim):
        name = re.split(r'的|已|请联系|请对接|该项目|核实|位于|项目|公司|企业|完成', name)[-1]
        if len(name) >= 2 and name not in _GENERIC and not re.search(r'\d|建设|投产|具备|量产|建成', name):
            anchors.add(name)
    count = re.search(r'(?:全市|全省|全国|本地)?([\u3400-\u9fff]{2,18}企业)(?:合计|共计|共有|共|达|有|为)?\d+家', claim)
    if count:
        anchors.add(count[1])
    return anchors


def _evidence_clauses(sources):
    for source in sources:
        quote = _dense(source.get('quote'))
        for sentence in re.split(r'[。;!?]', quote):
            for clause in _SPLIT.split(sentence):
                if clause:
                    # Only “双方” can inherit the pair explicitly named in this sentence.
                    if clause.startswith('双方'):
                        parties = set(_ACTOR.findall(sentence))
                        if len(parties) == 2:
                            clause = ''.join(sorted(parties)) + clause
                    yield clause, source


def _supports(claim, events, amounts, anchors, excerpt, source):
    if not all(anchor in excerpt for anchor in anchors):
        return False
    if (_DENIED.search(excerpt) or _BOUNDARY.search(excerpt) or unconfirmed_list(excerpt)
            or re.search(_COLLECTION, excerpt)):
        return False
    if _PLAN.search(excerpt) and not _PLAN.search(claim):
        return False
    if re.search(r'本地|本市|本区|当地', claim) and source.get('source_scope') == 'industry_background':
        return False
    if re.search(r'备案|规划|计划|拟建', excerpt) and re.search(r'实际|实投|已完成|已实现', claim):
        return False
    if re.search(r'全市|全省|全国|合计', excerpt) and re.search(r'该项目|单个项目|单一项目|本园区', claim):
        return False
    if amounts and any(term in claim and term not in excerpt for term in ('全市', '全省', '全国', '备案')):
        return False
    # A planned project can be identified as such without asserting completion.
    if events & _MILESTONES and (not _PLAN.search(claim) or re.search(r'已(?:经)?(?:正式|全部|全面)?(?:投产|量产|签约|提交|交付|建成)', claim)):
        if _NOT_OCCURRED.search(excerpt) or not (events & _MILESTONES) <= _events(excerpt, evidence=True):
            return False
    if any(not _EVENTS[key].search(excerpt) for key in events):
        return False
    if 'intent' in events and re.search(r'曾经|曾表达|此前|当时', excerpt) and not re.search(r'曾|此前|当时', claim):
        return False
    if 'responsibility' in events and not all(verb in excerpt for verb in re.findall(r'研发|生产|制造|供应|采购|销售', claim)):
        return False
    if 'mass_production' in events and re.search(r'小批量|试生产|试制', excerpt) and '小批量' not in claim:
        return False
    if 'signing' in events and '采购合同' in claim and '采购合同' not in excerpt:
        return False
    if 'factory' in events and '洁净' in claim and '洁净' not in excerpt:
        return False
    if 'qualification' in events and any(word not in excerpt for word in
            re.findall(r'准入|审批|验收|认证|客户验证', claim)):
        return False
    if amounts:
        original = _amounts(excerpt)
        if any(pair not in original for pair in amounts):
            return False
        # A capacity in a quoted project name says nothing about achieved output.
        if re.search(r'年产|产量|产能', claim) and not _PLAN.search(claim):
            if re.search(r'年产.{0,38}项目', excerpt) and not re.search(r'(?:实现|达到|实际)年产|实际产量', excerpt):
                return False
    return True


def premise_error(text, sources, *, city=''):
    """Return a diagnostic for an unsupported high-risk premise, else ''."""
    if not isinstance(text, str):
        return 'invalid_premise'
    evidence = None
    clauses = _SPLIT.split(_dense(text))
    for index, claim in enumerate(clauses):
        if not claim or missing_records(claim, city):
            continue
        following = clauses[index + 1] if index + 1 < len(clauses) else ''
        claim = _without_record_condition(claim, following)
        events = _events(claim)
        amounts = _amounts(claim)
        if not events and not amounts:
            continue
        if amounts and not events and _BOUNDARY.search(claim[:_VALUE.search(claim).start()]):
            continue
        if evidence is None:
            evidence = list(_evidence_clauses(sources))
        if _DENIED.search(claim):
            if any(claim == excerpt for excerpt, _ in evidence):
                continue
            if not amounts and re.search(r'未披露|尚未明确|未确认|未见|未能确认|无法|并非|不能', claim) and not _ACTUAL.search(claim):
                continue
            return 'unsupported_negation'
        if 'intent' in events and not re.search(r'曾|此前|当时', claim) and any(
                re.search(r'撤回|取消|终止|放弃', excerpt) and '意向' in excerpt for excerpt, _ in evidence):
            return 'withdrawn_intent'
        anchors = _anchors(claim, city)
        if not any(_supports(claim, events, amounts, anchors, excerpt, source) for excerpt, source in evidence):
            return 'unsupported_' + (sorted(events)[0] if events else 'quantity')
    return ''


def priority_error(row, catalog, *, city=''):
    """Apply the same gate to draft, supplemental and reused direction cards."""
    ids = row.get('evidence_ids')
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in catalog for i in ids):
        return 'invalid_priority_reference'
    sources = [catalog[i] for i in ids]
    for field in ('focus', 'comparison', 'reason', 'action'):
        error = premise_error(row.get(field, ''), sources, city=city)
        if error:
            return field + '_' + error
    return ''
