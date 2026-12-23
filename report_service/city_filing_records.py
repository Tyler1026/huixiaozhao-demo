"""Bind an issuer's explicit aliases to dated, same-filing business disclosures."""
from __future__ import annotations

import re

from . import city_facts as cf


_NAME = r'[\u3400-\u9fffA-Za-z0-9·（）()]{2,40}'
_LEGAL = _NAME + r'(?:股份有限公司|有限责任公司|有限公司)'
_DEFINITION = re.compile(r'[（(](?:以下简称|下称|简称)[：:]?([^（）()。；;]{1,92})[）)]')
_FILING = r'(?:问询函|招股说明书|上市公告书|年度报告|半年度报告|季度报告|年报|发行股票|回复公告)'
_ALIAS = re.compile(r'[“「"](' + _NAME + r')[”」"]')
_DATE = r'(?:19|20)\d{2}年(?:0?[1-9]|1[012])月'
_CHANGE = re.compile(r'(直接客户由(' + _NAME + r')变更为)(' + _NAME + r')')
_CERT = re.compile(r'(完成了?|通过了?|取得了?)((' + _NAME + r')的(?:直接)?供应商(?:资格)?认证)')
_AGREEMENT = re.compile(r'(?:(?:与|和)' + _LEGAL + r'|与' + _NAME + r'双方|、' + _NAME + r'(?:和|及)'
                        + _NAME + r'三方)?(签署了?|签订了?)(《[^《》。；;，,]{1,55}(?:合同|协议)书?》)')
_SUPPLY = re.compile(r'(?:以直接供应商资格)?向(' + _NAME + r'?)((?:小批量|批量|正式)?供货)(' + _NAME + r')?')
_CORRECTION = re.compile(r'更正|作废|有误|错误|不实|不属实|撤回|澄清|勘误|纠正|撤销|否认|无效')
_EXCLUDE = re.compile(r'例示|拟|假设|模拟|样例|仅供参考|终止|未|并非|无法|待定|将|有待|尚待|传闻|意向|间接供货|'
                      r'代为|委托|代签|不曾|不能|草案|中止|暂缓|协商|有望|准备|预计|考虑|可能|拒绝|并不|商议|约定签')
_RETRACTED = re.compile(r'(?:上述|本次|前述|以上|该).{0,16}(?:未生效|不存在|尚未|失效|草案|虚假|假设|样例|仅为计划)')


def _aliases(text, quote, company):
    """Use only a named issuer's own, unambiguous definitions."""
    name = re.escape(company)
    head = cf._compact(text[:600])
    if (not re.search(r'(?:^|关于)' + name + r'[^。；;]{0,70}' + _FILING, head)
            or re.search(r'新闻|报道|消息|记者|广告|摘要', head[:80])):
        return []
    clause = cf._compact(quote)
    match = re.search(r'(?:^|[，,：:]|作为|发行人为|发行人系)' + name + _DEFINITION.pattern, clause)
    if not match:
        return []
    compact = cf._compact(text)
    aliases = []
    if re.fullmatch(_NAME, match[1]):
        declared = [match[1]]
    elif re.fullmatch(r'X(?:[、，,或及]X)*', _ALIAS.sub('X', match[1])):
        declared = _ALIAS.findall(match[1])
    else:
        return []
    for alias in declared:
        if re.search(r'子公司|母公司|客户|供应商|分公司|本集团', alias):
            continue
        # A second assignment, including a glossary row, defeats the binding.
        if sum(alias in re.split(r'[、，,或及“”「」"]', d[1])
               for d in _DEFINITION.finditer(compact)) != 1:
            continue
        if re.search(re.escape(alias) + r'[”」"]?(?:是指|系指|特指|改指|指)[：:]?[“「"]?(?!'
                     + name + r')' + _LEGAL, compact):
            continue
        aliases.append(alias)
    return aliases


def _month(value):
    year, month = re.findall(r'\d+', value)
    return int(year), int(month)


def _events(quote, actor):
    """Consume whole clauses. Dates on later actions never date the earlier ones."""
    text = re.sub(r'^注\d*[：:]', '', cf._compact(quote).rstrip('。；;'))
    parts = re.split('[，,]', text)
    if not parts or any(not part for part in parts):
        return []
    actor = re.escape(actor)
    if re.fullmatch(_DATE + '起?', parts[0]) and len(parts) > 1:
        period = parts.pop(0)
        first = re.fullmatch(actor + r'(?:已)?(.+)', parts.pop(0))
        if not first:
            return []
        clause = first[1]
    else:
        first = re.fullmatch(actor + r'(?:已)?[于自](' + _DATE + r'起?)(.+)', parts.pop(0))
        if not first:
            return []
        period, clause = first.groups()
    agreement = _AGREEMENT.fullmatch(clause)
    if agreement:
        if parts:
            later = re.fullmatch(actor + r'于(' + _DATE + r')开始(?:批量)?(?:实现)?供货', parts.pop(0))
            if not later or _month(later[1]) < _month(period) or parts:
                return []
        return [('contract', period, agreement[1], agreement[2], '')]
    cert = _CERT.fullmatch(clause)
    events = []
    if cert:
        events.append(('certification', period, cert[1], cert[2], ''))
        if parts and re.fullmatch(r'与' + re.escape(cert[3]) + r'签[订署]了?《[^《》]{1,55}(?:合同|协议)书?》', parts[0]):
            parts.pop(0)
        if not parts:
            return events
        start = re.fullmatch(r'(?:并)?自(' + _DATE + r'起)(.+)', parts.pop(0))
        if not start or _month(start[1]) < _month(period):
            return []
        period, clause = start.groups()
    supply = _SUPPLY.fullmatch(clause)
    if supply:
        if cert and supply[1] != cert[3]:
            return []
        if supply[3]:
            if not re.fullmatch(_LEGAL, supply[1]):
                return []
            events.append(('delivery', period, supply[2], supply[3], supply[1]))
        if not parts:
            return events
        change = re.fullmatch(actor + r'的(.+)', parts.pop(0))
        if not change:
            return []
        clause = change[1]
    elif cert:
        return []
    change = _CHANGE.fullmatch(clause.removeprefix('的'))
    if (not change or parts or change[2] == change[3] or (supply and supply[1] != change[3])):
        return []
    events.append(('customer_change', period, change[1], change[3], ''))
    return events


def _safe(doc, ref, *, identity=False):
    text, start, end = doc['text'], ref['start'], ref['end']
    quote = text[start:end]
    before, tail = text[:start].rstrip(), text[end:]
    start_ok = not before or before[-1] in '。；;：:！!？?' or (
        identity and re.search(r'(?:年报|报告|问询函|招股说明书|释义)\s*$', before))
    # A PDF footnote may end without punctuation. Keep a paragraph boundary
    # only if the next indented line starts an independent issuer statement.
    boundary = re.match(r'[。；;]|\r?\n[ \t]{2,}(?:本?公司|发行人)的', tail)
    lead = cf._compact(re.split('[。；;]', before[-100:])[-1])
    context = cf._compact(before[-100:])
    return (quote == ref['quote'] and len(quote) <= 400 and text.count(quote) == 1
            and start_ok and (quote[-1] in '。；;' or not tail or boundary)
            and not (_EXCLUDE.search(lead) or cf._UNCERTAIN.search(lead) or cf._PLANNED.search(lead))
            and not re.search(r'摘自|引自|引用|转载|转述|传闻|未经?核实|尚待核实|假设|举例|'
                              r'以[下上]均为|其他企业的公告|外地企业|另行定义', context)
            and not cf._unsafe_record(doc, start, end)
            and not _EXCLUDE.search(cf._compact(quote))
            and not cf._PLANNED.search(cf._compact(quote))
            and not _CORRECTION.search(cf._compact(tail[:100]).split('。')[0]))


def _conflict(text, ref, period, action, obj):
    other = cf._compact(text[:ref['start']] + '。' + text[ref['end']:])
    # A previous period's pending qualification does not invalidate a later
    # certification. A retraction, same-period denial or competing buyer does.
    for part in re.split(r'[。；;！？!?]', other):
        if not part:
            continue
        if _CORRECTION.search(part) or _RETRACTED.search(part):
            return True
        months = re.findall(_DATE, part)
        if months and not any(_month(m) == _month(period) or
                              ('截至' in part and _month(m) > _month(period)) for m in months):
            continue
        if action.startswith('直接客户由'):
            related = '直接客户' in part and (obj in part or months)
        elif '供应商' in obj:
            related = obj.split('的')[0] in part and '认证' in part
        else:
            related = obj in part
        if related and (cf._DENIAL.search(part) or re.search('未曾|未完成|未取得|未签|未通过|未变更', part)
                        or (months and _EXCLUDE.search(part))):
            return True
        if (months and action.startswith('直接客户由') and action in part
                and not re.search(re.escape(action + obj) + r'(?:$|[，,])', part)):
            return True
    return False


def bind_filing(row, doc, province, city):
    """Return None outside this evidence form and False for an unsafe filing claim."""
    if row['topic'] != '存量企业' or row['kind'] != 'event':
        return None
    pred, value = row['predicate'], row['value']
    if not (pred.startswith(('签署', '签订', '直接客户由')) or ('供应商' in value and '认证' in value)
            or (pred.endswith('供货') and len(row['evidence']) > 1)):
        return None
    company = row['subject']
    place = cf._local(city)
    if (not place or cf._local(row['location']) != place or not re.fullmatch(_LEGAL, company)
            or not re.search(r'(?:^|^' + re.escape(province) + r'|[（(])' + re.escape(place), company)
            or len(row['evidence']) != 2 or not row['period']):
        return False
    identity, event = sorted(row['evidence'], key=lambda x: x['start'])
    if (identity['end'] > event['start'] or identity['doc_id'] != doc['id'] or event['doc_id'] != doc['id']
            or not _safe(doc, identity, identity=True) or not _safe(doc, event)):
        return False
    text = doc['text']
    desired = tuple(cf._compact(row[k]) for k in ('period', 'predicate', 'value'))
    for alias in _aliases(text, identity['quote'], company):
        for phase, period, action, obj, buyer in _events(event['quote'], alias):
            if (period, action, obj) != desired:
                continue
            if buyer == company or _conflict(text, event, period, action, obj):
                return False
            row['evidence'] = [identity, event]
            cf._details(row, phase, 'name_only')
            if phase == 'delivery':
                row.update(supplier=company, buyer=buyer, batch='small' if '小批量' in action else 'unspecified')
            return True
    return False
