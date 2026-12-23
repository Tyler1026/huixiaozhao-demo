"""Bind a filing statistic to one labelled factory row and column.

The input is archived text, not a PDF coordinate grid. Accept complete rows of
annual plant disclosures, never infer missing cells by arithmetic.
"""
from __future__ import annotations

import re

_TITLE = re.compile(r'(?:^|(?<=[\n\f]))[ \t]*(?P<issuer>[一-鿿A-Za-z0-9（）()·]{2,60}有限公司)'
                    r'[ \t]*(?P<year>(?:19|20)\d\d[ \t]*年)年?度报告[ \t]*(?=\r?\n|$)')
_SITE = re.compile(r'[一-鿿A-Za-z0-9（）()·]{2,50}(?:工厂|厂区|基地|厂)')
_HEAD = re.compile(r'(?:主要)?(?:厂区(?:[或及]项目)?|工厂|生产基地|基地)')
_MEASURE = r'设计产能|理论产能|年化理论产能|产能利用率|在建产能|实际产量|产量|生产量|销量|销售量'
_HEADER = re.compile('(' + _MEASURE + r'|在建产能已投资额|在建产能预计完工时间)'
                     r'(?:[（(]([^()（）]+)[）)])?')
_DATE = '在建产能预计完工时间'
_MONEY = '在建产能已投资额'
_RATE = '产能利用率'
_CAPACITY_UNIT = r'(?:(?:亿|万|千)?(?:吨|片|件|支|套|只|台|个|米|平方米|升|根|卷|瓶|辆)|[kMG]?Wh)'
_MONEY_UNIT = r'(?:亿|万|千)?元'
_NUM = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_EXCLUDE = re.compile(r'汇总|合并|合计|集团口径|集团整体|受托|委托|代工|外包|模拟|预测|假设|拟建|仅供|'
                      r'草案|模板|举例|样例|示例|虚构|作废|失效|修订|有误|不属实|更正|勘误|撤销|误植|'
                      r'估算|非实际|预估|目标值|计划值|预计值|异地|不在|暂未')
_DATE_NOTE = re.compile(r'注[：:]在建产能预计完工时间以项目实际进(?:程|度)为准[。.]?')
_OTHER_PERIOD = re.compile(r'上年|上期|去年|同期|前期|历史|期初|期后|季度|半年|月|年初|往年|下年|'
                           r'上个报告期|上一报告期|(?:19|20)\d{2}|[二〇零一三四五六七八九]{4}年')


def _headings(lines):
    """Restore vertically wrapped cells using their horizontal order.

    The middle line in a staggered header contains separate columns. Only
    suffixes directly below the corresponding column can complete its name.
    """
    tokens = lines[0].split()
    used = 1
    if not tokens or not _HEAD.fullmatch(tokens[0]):
        if len(lines) < 3:
            return None
        cells = sorted((m.start(), m[0]) for line in lines[:2] for m in re.finditer(r'\S+', line))
        if len(cells) != len(set(x for x, _ in cells)):
            return None
        tokens = [v for _, v in cells]
        for m in re.finditer(r'\S+', lines[2]):
            left = [i for i, (x, _) in enumerate(cells) if x <= m.start()]
            if not left:
                return None
            tokens[left[-1]] += m[0]
        used = 3
    if not tokens or not _HEAD.fullmatch(tokens[0]):
        return None
    columns = {}
    for label in tokens[1:]:
        parsed = _HEADER.fullmatch(label)
        if not parsed or parsed[1] in columns:
            return None
        columns[parsed[1]] = parsed[2] or ''
    if not any(re.fullmatch(_MEASURE, key) for key in columns):
        return None
    return columns, used


def _cells(line, columns, table_unit):
    # Keep spaces *between* numbers as significant separators.
    units = _CAPACITY_UNIT + '|' + _MONEY_UNIT + r'|[%％年月]'
    line = re.sub(r'(?<=\d)[ \t]+(?=(?:' + units + r')(?:\s|$|\d))', '', line)
    line = re.sub(r'(?<=年)[ \t]+(?=\d+月)', '', line)
    cells = line.split()
    if len(cells) != len(columns):
        return None
    values = {}
    for (key, unit), cell in zip(columns.items(), cells):
        if key == _DATE:
            if unit or not re.fullmatch(r'(?:19|20)\d\d年(?:0?[1-9]|1[0-2])月|0|注|[-—]', cell):
                return None
            continue
        expected = {_RATE: r'[%％]', _MONEY: _MONEY_UNIT}.get(key, _CAPACITY_UNIT)
        if key != _RATE and re.fullmatch(expected, table_unit):
            if unit and unit != table_unit:
                return None
            unit = table_unit
        if unit and not re.fullmatch(expected, unit):
            return None
        match = re.fullmatch('(' + _NUM + ')(' + expected + ')?', cell)
        if not match or (unit and match[2] and match[2] != unit):
            return None
        if match[2] or unit:
            values[key] = match[1] + (match[2] or unit)
        elif cell != '0':
            return None
    return values


def _read_row(lines):
    """A wrapped site name may straddle the data line, never a second row."""
    parts = lines[0].split(maxsplit=1)
    if len(parts) == 2 and _SITE.fullmatch(parts[0]):
        return parts[0], parts[1], 1
    if (len(parts) == 1 and len(lines) >= 3 and not _SITE.fullmatch(parts[0])
            and lines[2].strip() in ('厂', '区', '基地', '地')
            and _SITE.fullmatch(parts[0] + lines[2].strip())):
        return parts[0] + lines[2].strip(), lines[1], 3
    return None


def bind_table(row, doc, province, city):
    """Return None outside our scope. Ambiguous table records fail closed."""
    from . import city_facts as cf

    refs = row['evidence']
    if (row['kind'] != 'stat' or not _SITE.fullmatch(row['subject'])
            or not any(re.search(_MEASURE, r['quote']) and
                       '\n' in r['quote'] for r in refs)):
        return None
    subject = row['subject']
    local = cf._local(city)
    region = re.match(r'(?:' + re.escape(province.removesuffix('省')) + r'省?)?' +
                      re.escape(local) + '市?', subject)
    if (len(refs) != 1 or row['topic'] not in ('存量企业', '产业基础')
            or cf._local(row['location']) != local or not region
            or re.search(r'公司|集团|合计|总计|汇总|委外|受托|市|省|自治|驻|异地|海外|[（）()·]',
                         subject[region.end():])):
        return False
    text, ref = doc['text'], refs[0]
    if ref['doc_id'] != doc['id'] or ref['quote'] != text[ref['start']:ref['end']]:
        return False
    # The report heading itself, not a metadata date or projected finish,
    # supplies both the reporting period and the identity of the filer.
    titles = list(_TITLE.finditer(text))
    if len({(t['issuer'], cf._compact(t['year'])) for t in titles}) != 1:
        return False
    heading = next((t for t in reversed(titles) if t.start() <= ref['start']), None)
    if (not heading or cf._compact(heading['year']) != cf._compact(row['period'])
            or re.match(r'关于|按照|根据|转载|参照|引用|整理自', heading['issuer'])):
        return False
    start = heading.start('issuer')
    if ref['end'] - start > 400 or '\f' in text[start:ref['end']]:
        return False
    page = text[start:start + 1200].split('\f', 1)[0]
    lines = page.splitlines(keepends=True)
    h = next((i for i, line in enumerate(lines) if re.match(r'\s*(?:主要)?(?:厂区|生产基地|工厂|基地)', line)), None)
    if h is None:
        return False
    header = _headings(lines[h:])
    if not header:
        return False
    columns, used = header
    prefix = cf._compact(''.join(lines[1:h]))
    if _OTHER_PERIOD.search(prefix) or cf._PLANNED.search(prefix) or '√不适用' in prefix:
        return False
    # A standalone money caption applies only to the investment column, never
    # to design capacity or utilisation. Reject stray or competing unit labels.
    table_unit = ''
    if '单位' in prefix or '币种' in prefix:
        caption = re.fullmatch(r'单位[：:](' + _MONEY_UNIT + '|' + _CAPACITY_UNIT +
                               r')(?:币种[：:]人民币)?', cf._compact(lines[h - 1]))
        if not caption or prefix.count('单位') != 1 or prefix.count('币种') > 1:
            return False
        table_unit = caption[1]
        if _MONEY not in columns and table_unit.endswith('元'):
            return False
    pos = h + used
    found = {}
    while pos < len(lines):
        item = _read_row(lines[pos:])
        if not item:
            break
        name, raw, count = item
        values = _cells(raw, columns, table_unit)
        if values is None or name in found:
            return False
        pos += count
        found[name] = (values, pos)
    if subject not in found:
        return False
    values, end = found[subject]
    if (values.get(row['predicate']) != cf._compact(row['value'])
            or not re.fullmatch(_NUM + r' *(?:' + _CAPACITY_UNIT + '|' + _MONEY_UNIT + r'|[%％])',
                                row['value'])):
        return False
    body = ''.join(lines[:pos]).rstrip()
    end_of_table = start + len(body)
    tail = cf._compact(text[end_of_table:end_of_table + 180])
    date_note = _DATE_NOTE.match(tail)
    if re.search(r'注[ \t]*$', body, re.M) and not date_note:
        return False
    tail = tail[date_note.end():] if date_note else tail
    if (tail.startswith(('注', '说明', '*')) or subject in tail
            or re.search(r'上年|上期|上一年度|去年|历史数据|同期数据|计划数|预测数|计划值|目标数|'
                         r'(?:该表|上述|以上|本表|表中|前表).{0,30}(?:数据|口径|属|为|按|指)', tail)):
        return False
    around = cf._compact(text[max(0, start - 96):start]) + tail
    quote = ''.join(lines[:end]).rstrip()
    if (ref['start'] > start + len(''.join(lines[:h])) or ref['end'] < start + len(quote)
            or len(quote) > 400 or cf._unsafe_record(doc, start, end_of_table)
            or _EXCLUDE.search(cf._compact(body)) or _EXCLUDE.search(around)
            or cf._DENIAL.search(around) or cf._INSTRUCTION.search(tail)):
        return False
    row.update(phase='statistic', location_basis='explicit_site', site=subject,
               company=heading['issuer'], evidence=[dict(doc_id=doc['id'], quote=quote,
                                                        start=start, end=start + len(quote))])
    return True
