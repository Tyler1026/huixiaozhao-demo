"""Closed, source-bound alternatives to a single city/metric/value sentence."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from . import city_facts as cf


# Preserve the complete industry scope, including the size threshold. A later
# money figure may only belong to the same group within this one statement.
_PERIOD = r'(?P<period>(?:截至)?(?:19|20)\d\d年(?:末|底|上半年|下半年|第[一二三四1-4]季度)?)'
_DIGITS = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_MONEY = _DIGITS + r'(?:万亿|亿|万)?元'
_SECTOR = r'[\u3400-\u9fffA-Za-z、]{2,38}'
_COUNT = r'(?P<count>\d+(?:,\d{3})*家)'
_SALES = (r'(?:[，,](?P<metric>(?:实现)?(?:总营业收入|营业收入|营收|工业总产值|总产值|产值))'
          r'(?:达|达到|为)?(?P<amount>' + _MONEY + r')(?:[，,](?:同比)?(?:增长|下降)\d+(?:\.\d+)?[%％])?)?')
_GROUP = re.compile(_PERIOD + r'[，,]?(?P<place>全市|[\u3400-\u9fff]{2,10}?市)(?:共有|有)?'
                    r'(?:(?P<chain>' + _SECTOR + r'(?:产业链|产业集群|行业))(?P<label>规上企业|规模以上企业|企业)'
                    r'|(?P<group>(?:' + _SECTOR + r')?(?:规上|规模以上)(?:' + _SECTOR + r')?企业))'
                    r'(?:达|达到|为|共)?' + _COUNT + _SALES + '。')
_UNSAFE = re.compile(r'目标|预计|预测|争取|计划|拟|争创|力争|将达|有望|预算|假设|远景|预期|新增|新认定|'
                     r'样本|以上项目|上市|排名|全省|全国|外地|辖区|示例|材料模板|草案|征求意见|'
                     r'非本市|否认|更正|勘误|撤回|有误|不实|无效|修正|修订|作废|未经核实|模拟|对比|相比|'
                     r'没有依据|没有事实依据|不代表|非实际|举例|草稿|规划|设计值|基期|虚拟|情景|测算|'
                     r'待核|非实绩|并非|未达|不属实|示意|示范值|假定|暂定|上年数据|上年度|'
                     r'数据如下|口径变更|其他辖区|以下为|某企业|某重点|本段为')
# Adjacent sentences can qualify a statement, but independent facts (for
# instance, national rankings) do not change its denominator.
_QUALIFIER = re.compile(r'预测|预期|预计|计划|目标|假设|样例|虚拟|模拟|举例|情景|测算|草案|更正|勘误|撤回|'
                        r'有误|不实|无效|修正|修订|作废|未经核实|没有(?:事实)?依据|并非|不代表|规划|拟定|'
                        r'待核|非实际|未达|不属实|仅供|示例|基期|其他辖区|上年数据|草稿|虚构|设计值')
# A city bureau's signed reply can resolve 全市. A government hostname, a
# search title, the candidate's own location, or the date on a page cannot.
_ISSUER = re.compile(r'(?m)^\s*(?P<name>[\u3400-\u9fff]{2,10}?市[\u3400-\u9fff]{2,16}局)关于[^。\f]{2,84}?(?:答复|回复)[^。\f]{0,16}?函[ \t\r]*$')
_BULLETIN = re.compile(r'(?m)^[ \t]*((?:19|20)\d\d年[\u3400-\u9fff]{2,10}市国民经济和社会发展统计公报)[ \t\r]*$')
_PRODUCT = re.compile(r'([\u3400-\u9fffA-Za-z]{2,26}产量)(' + _DIGITS + r'(?:亿|万|千)?(?:辆|吨|台|只|支|件|套|片|个))')
_INCOME = re.compile(r'((?:规模以上|规上)工业企业营业收入)(' + _MONEY + ')')
_CHANGE = r'(?:[，,](?:同比)?(?:下降|增长)\d+(?:\.\d+)?[%％])?'


def _issuer(doc, record, city):
    text = doc['text']
    titles = list(_ISSUER.finditer(text))
    if len(titles) != 1 or not titles[0]['name'].startswith(city):
        return None
    title = titles[0]
    office = title['name']
    if title.end() > min(record['start'], 1200) or re.search('市|县|区', office[len(city):]):
        return None
    signature = re.search(r'(?m)^[ \t]*' + re.escape(office) + r'[ \t\r]*$', text[record['end']:])
    if not signature:
        return None
    # Distinguish the petitioner's question from the bureau's own findings.
    context = cf._compact(text[title.end():record['start']]).replace(city, '')
    marker = r'现(?:答复|回复)如下[：:]'
    if len(re.findall(marker, context)) != 1 or re.search(marker, text[record['end']:]):
        return None
    if re.search(r'外地|考察|兄弟市|其他地区|其他辖区|邻市|外市|走访|交流学习|参访|转引|据悉|各市|另一城市|'
                 r'[\u3400-\u9fff](?![我本全与城强地的])[\u3400-\u9fff]市(?!场|级|域|值|民)|'
                 r'省内其他|转载|引述|该地|当地政府|外省|外县|他市', context):
        return None
    return cf._span(doc, title[0].strip())


def _disclaimed(doc, start, end):
    before = cf._compact(doc['text'][max(0, start - 80):start])
    following = cf._compact(doc['text'][end:end + 100]).lstrip('。；;').split('。')[0]
    return (cf._unsafe_record(doc, start, end) or _QUALIFIER.search(before)
            or _QUALIFIER.search(following) or cf._DENIAL.search(following))


def _sector(row, doc, ref, city):
    text = doc['text']
    match = _GROUP.fullmatch(cf._compact(ref['quote']))
    if not match or match['place'] not in ('全市', city):
        return False
    start, end = ref['start'], ref['end']
    if ('\f' in ref['quote'] or re.search(r'\d\s+\d', ref['quote'])
            or text.count(ref['quote']) != 1 or text[:start].rstrip()[-1:] not in ('', '。', '！', '？')
            or _UNSAFE.search(match[0]) or _disclaimed(doc, start, end)):
        return False
    heading = _issuer(doc, ref, city) if match['place'] == '全市' else None
    if match['place'] == '全市' and not heading:
        return False
    group = match['group'] or match['chain'] + match['label']
    if any(x in group for x in ('其中', '市', '区县', '县域', '约', '近', '超过', '仅', '未', '不含', '合计')):
        return False
    subject, metric, value = [cf._compact(row[k]) for k in ('subject', 'predicate', 'value')]
    if cf._compact(row['period']) != match['period']:
        return False
    # Two inconsistent entries for the same period and scope require a
    # correction source. A different year is not a competing observation.
    for other in _GROUP.finditer(cf._compact(text)):
        if (other[0] != match[0] and other['period'] == match['period']
                and other['place'] in ('全市', city) and other['group'] == match['group']
                and other['chain'] == match['chain'] and other['label'] == match['label']):
            return False
    if match['chain']:
        if subject != city + match['chain']:
            return False
        count_field = match['label']
    else:
        count_field = group
        if subject != (city if value == match['count'] else match['place'] + group) and not (
                value == match['amount'] and subject == group):
            return False
    if (metric, value) not in ((count_field, match['count']), (match['metric'], match['amount'])):
        return False
    if match['chain'] and metric == match['metric']:
        row['industry_scope'] = match['label']
    row.update(evidence=([heading] if heading else []) + [ref], phase='statistic', location_basis='territory')
    return True


def _annual(row, doc, city):
    """Tie product output and industrial income to a signed annual bulletin.

    Require both the unique heading and the intact metric sentence. Preserve
    the entire local paragraph, including other metrics, for independent review.
    """
    text = doc['text']
    if len(row['evidence']) != 2 or row['subject'] != city:
        return False
    heading, ref = sorted(row['evidence'], key=lambda r: r['start'])
    title = row['period'] + city + '国民经济和社会发展统计公报'
    if (heading['quote'] != title or _BULLETIN.findall(text) != [title]
            or heading['start'] > 600 or heading['end'] >= ref['start']
            or not re.search(r'(?m)^(?:信息)?来源[：:]\s*(?:' + re.escape(city) + r'|市)统计局[ \t\r]*$',
                             text[heading['end']:heading['end'] + 250])):
        return False
    if (_UNSAFE.search(text[:heading['start']]) or text.count(row['predicate']) != 1
            or re.search(r'(?:19|20)\d\d年[^\n]{2,18}市[^\n]{0,20}统计公报', text[heading['end']:])):
        return False
    start = text.rfind('\n', 0, ref['start']) + 1
    end = text.find('\n', ref['end'])
    paragraph = text[start:None if end == -1 else end]
    body = cf._compact(paragraph)
    prior = cf._compact(text[:start].rstrip().split('\n')[-1])
    preceding = cf._compact(text[start:ref['start']])
    if (re.search(r'(?:19|20)\d{2}年|[一二三四五六七八九〇零]{4}年|外地|市数据|其他城市|省内|区县|参考',
                  prior.replace(row['period'] + '全市', '全市'))
            or not ('全市' in preceding or preceding.startswith('全年工业'))
            or len(paragraph) > 400 or '\n' in paragraph or text.count(paragraph) != 1
            or re.search(r'县|区|省|全国|[一二三四五六七八九〇零]{4}年|全行业|全集团|境外|[0-9]年|季度|半年|去年|上年同期|[0-9]月|累计|示范|园区|基地|公司|外地|市',
                         body.replace('全市', '').replace('地区生产总值', ''))
            or _UNSAFE.search(body) or _disclaimed(doc, start, start + len(paragraph))
            or cf._PLANNED.search(body) or text.count(ref['quote']) != 1):
        return False
    quote = cf._compact(ref['quote'])
    if not quote.endswith('。') or not ('。' + quote) in ('。' + body):
        return False
    target = cf._compact(row['predicate']), cf._compact(row['value'])
    matches = []
    for clause in re.split('[；;]', quote[:-1]):
        base = re.sub(_CHANGE + '$', '', clause)
        cell = _PRODUCT.fullmatch(base) or _INCOME.fullmatch(base)
        if cell:
            matches.append(cell.groups())
        elif not re.fullmatch('利润总额' + _MONEY, base):
            return False
    if target not in matches or len({key for key, _ in matches}) != len(matches):
        return False
    record = cf._span(doc, paragraph)
    if not record:
        return False
    row.update(evidence=[heading, record], phase='statistic', location_basis='territory')
    return True


def bind_industry(row, doc, province, city):
    if (row['kind'] != 'stat' or row['topic'] != '产业基础'
            or cf._local(row['location']) != cf._local(city)):
        return None
    local = cf._local(city) + '市'
    sector = [r for r in row['evidence'] if _GROUP.fullmatch(cf._compact(r['quote']))]
    annual = any(_BULLETIN.fullmatch(r['quote']) for r in row['evidence']) and (
        row['predicate'].endswith('产量') or row['predicate'].endswith('工业企业营业收入'))
    if not sector and not annual:
        return None
    try:
        p = urlsplit(doc.get('url') or '')
        if (p.scheme != 'https' or not (p.hostname or '').endswith('.gov.cn')
                or p.username is not None or p.port not in (None, 443)):
            return False
    except ValueError:
        return False
    if re.search('更正|勘误|撤销|修正|否认|作废|不属实|征求意见稿', doc['text']):
        return False
    if annual:
        return _annual(row, doc, local)
    return len(sector) == 1 and _sector(row, doc, sector[0], local)
