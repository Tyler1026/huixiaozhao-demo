"""Allocate public discovery work. Coverage signals never approve, merge or rewrite facts."""
from __future__ import annotations

import hashlib
import re
from typing import NamedTuple


class _Goal(NamedTuple):
    tier: str
    weight: int
    anchor: str
    fields: dict[str, str]
    query: str


# Numbers refer to the existing, stable order of city_collect.plan. A document must
# first pass the subject and region filters. Metadata and model summaries do not count.
_YEAR = r'(?:19|20)\d{2}年'
_COMPANY = r'有限公司|股份公司|集团公司|合作社|研究院'
_FILING = r'年度报告|半年度报告|招股说明书|问询函|公开转让说明书|上市保荐书|公告编号|发行说明书'
_GOALS = {
    1: _Goal('max', 8, '国民经济和社会发展统计公报|国民经济与社会发展统计公报',
             {'年度': _YEAR, '地区生产总值': '地区生产总值|GDP', '工业': '规上工业|规模以上工业',
              '投资': '固定资产投资', '金额': r'\d亿元'},
             '最新市级统计局国民经济和社会发展统计公报全文及财政收入，排除行业公报和摘要'),
    2: _Goal('max', 4, '统计年鉴|统计年报|统计表|统计公报|年末常住人口',
             {'年度统计表': '统计年鉴|统计年报|统计表', '年份': _YEAR, '人口或就业': '人口|就业',
              '货运量': '货运量|货物吞吐量|货物周转量'},
             '统计年鉴分章表格及交通运输年表原始附件，人口就业、港口和货运数据'),
    3: _Goal('max', 9, '产业链|产业集群|产业规模|分行业|制造业|主导产业|细分行业',
             {'统计期': _YEAR, '产品或细分行业': '主要产品|产品产量|细分行业|分行业|产业链|行业名称',
              '实际规模': r'(?:产值|产量|销量|增加值|营业收入|营收|规上企业)[达到为约计共超有实现完成突破]*'
                        r'\d[\d.,]*(?:亿元|万元|家|吨|万台|万只|万辆)'},
             '市经信部门人大建议答复、分行业统计表，细分产业企业数、代表产品及实际规模，排除规划目标'),
    4: _Goal('max', 10, '供应商|配套企业|供需|技术需求|技术难题|揭榜挂帅|攻关需求|场景清单|批量供货',
             {'主体': _COMPANY, '供给关系': '已供货|批量供货|已交付|配套供应|主要供应商|已供应',
              '公开需求': '需求方|需求单位|技术需求清单|揭榜挂帅.{0,15}征集|征集.{0,15}需求|攻关需求清单',
              '产品或技术': '产品|技术|部件|材料|工艺', '阶段': '截至|截止|已交付|已供货|征集期|申报时间|签约'},
             '企业技术需求清单、揭榜挂帅和应用场景附件，需求单位、技术难点、合作方式和截止日期，排除活动新闻'),
    5: _Goal('gpt', 10, _FILING,
             {'年报或问询': '年度报告|问询函', '报告期': _YEAR, '披露主体': _COMPANY,
              '本地厂址': '生产基地|工厂地址|厂区|厂址',
              '产品': '主要产品|主营产品|产品名称|产品种类', '产销': '销量|销售量|产能利用率'},
             '交易所、巨潮资讯年度报告或问询回复原始PDF，逐厂列产品和产销量、产能利用率，保留厂区行与表头，排除集团合计'),
    6: _Goal('gpt', 9, _FILING,
             {'招股书或公告': '招股说明书|问询函|公开转让说明书|上市保荐书|公告编号|发行说明书',
              '期间': _YEAR, '披露主体': _COMPANY, '产品或规格': '产品|原材料|型号|规格',
              '采购或交付进度': '向.{1,30}采购|采购金额|供应商认证|通过.{0,12}认证|已交付|批量交付|供货协议|批量供货'},
             '交易所原始招股书、问询回复和更正公告，核对同一产品规格、供应商、采购方、认证日期与实际交付阶段'),
    7: _Goal('max', 6, '开发区|工业园|产业园|产业新城|高新区|经开区',
             {'控规': '控制性详细规划|控规', '工业用地面积': r'工业用地.{0,35}\d(?:公顷|亩|平方米|平方公里)',
              '公用工程或环境限制': '供水|供电|污水处理|排污|总量控制'},
             '园区控制性详细规划批复及环评全文，工业用地平衡表、公用工程和排放约束，分开面积和比例'),
    8: _Goal('max', 6, '环境影响报告|竣工环境保护验收|环保验收|验收监测',
             {'厂址': '厂址|建设地点|项目地点|项目地址', '产品方案': '产品方案|生产规模|产品名称',
              '工艺': '工艺|生产线', '原辅料': '原辅材|原辅料|原材料'},
             '企业环评报告或项目竣工环保验收监测报告附件全文，区分设计产能与验收时实际运行'),
    9: _Goal('max', 4, '政府工作报告|发展规划|专项规划|行动计划|实施方案',
             {'正式文件': '印发|政府工作报告|现予公布', '产业布局': '产业布局|产业链|产业集群|重点项目',
              '年份': _YEAR}, '政府工作报告或产业专项规划正式发布原文，重点产业布局、项目和规划年份'),
    10: _Goal('gpt', 6, '实施细则|实施办法|若干意见|扶持政策|申报指南|资金管理办法',
              {'发文机关': '人民政府|经济和信息化局|财政局|管委会', '适用条件': '适用范围|申报条件|支持对象|符合条件',
               '门槛标准': r'\d(?:万元|元|%|％)', '有效期': '有效期|有效至|施行至'},
              '制造业技改补助细则原件，发文机关、适用范围、门槛、标准和有效期，核对延期、废止及替代文件'),
    11: _Goal('gpt', 5, '产业|工业园|开发区|制造业',
              {'比较城市': '对标|相较|相比|比较|差距|优于|高于|低于', '比较口径': '产值|营收|成本|集聚度|配套率',
               '时间': _YEAR}, '政府或协会研究，对比具名周边城市同一细分产业或同类园区的同期规模、配套率和成本差异'),
    12: _Goal('gpt', 4, '联运|产业协同|产业转移|跨区合作|产业合作|共建园区',
              {'协作机制': '开通|签订|签署|正式投用|已建成', '承接条件': '成本|运价|时效|配套|用地|承接条件'},
              '具名跨市合作协议、共建园区或联运线路实例，承接条件、物流时效和成本'),
}
_OUTAGE = {'configuration', 'search_failed', 'timeout', 'search_timeout', 'unavailable', 'rate_limit'}


def _match(number, city, text):
    goal = _GOALS[number]
    if city not in text or not re.search(goal.anchor, text):
        return set()
    head = text[:600]
    filing = re.search(_FILING, head)
    if number not in (4, 5, 6) and filing:
        return set()
    if number in (1, 2, 5, 6, 8, 9, 10) and not re.search(goal.anchor, head):
        return set()
    fields = {name for name, pattern in goal.fields.items() if re.search(pattern, text)}
    place = re.escape(city)
    if number == 1 and not re.search(place + r'市?(?:\d{4}年)?国民经济[和与]社会发展统计公报', head):
        return set()
    if number == 2 and ('统计公报' in head or not re.search(goal.fields['年度统计表'], head)):
        fields.discard('年度统计表')
    if number == 3 and re.search('规划|行动计划|实施方案|目标|力争', head):
        fields.discard('实际规模')
    if number == 4 and re.search(r'需求方[：:][^，。]{0,20}[*＊]{2,}', text):
        fields.discard('主体')
    if number in (5, 6) and '披露主体' not in fields:
        return set()
    if number == 5 and not re.search(
            rf'(?:{place}[^。]{{0,45}}(?:生产基地|厂址|工厂|厂区)|(?:生产基地|厂址|工厂|厂区)[^。]{{0,45}}{place})', text):
        fields.discard('本地厂址')
    if number == 7 and not re.search('工业用地|控制性详细规划|控规', text):
        return set()
    if number == 7 and '简本' in head:
        fields.discard('控规')
    if number == 10 and re.search('征求意见稿|已废止|已失效|停止执行', text):
        fields.discard('有效期')
    if number in (11, 12):
        others = text.replace(city + '市', '').replace(city, '')
        if not re.search(r'[一-龥]{2,7}市(?!场|民)|[一-龥]{2,4}[、和与][一-龥]{2,4}(?:等城市|两市)', others):
            return set()
        if number == 11 and not re.search(
                rf'{place}.{{0,35}}(?:相比|对标|对比|高于|低于|差距)|(?:相比|对标|对比).{{0,35}}{place}|各市|分市', text):
            fields.discard('比较城市')
    return fields


def _city(task):
    city = task['query'].split(maxsplit=2)[1]
    return city.removesuffix('市') or city


def relevant(task, doc):
    """A primary read should not suppress reserve URLs for a mere topical mention."""
    if task.get('number') not in _GOALS:
        return False
    return len(_match(task['number'], _city(task), re.sub(r'\s+', '', doc.get('text', '')))) >= 2


def assess(tasks, documents, facts, errors):
    """Reconsider every original across tasks. 'full' describes retrieval, never factual support."""
    sources = {doc['id']: re.sub(r'\s+', '', doc['text']) for doc in documents}
    failures = {e['id'] for e in errors if e['code'] in _OUTAGE}
    coverage = []
    for index, task in enumerate(tasks, 1):
        n = task.get('number', index)
        goal, city = _GOALS[n], _city(task)
        matches = {uid: found for uid, text in sources.items() if (found := _match(n, city, text))}
        # Never complete a local filing or table by combining partial statements
        # from unrelated sources. Supply and public demand are independent leads.
        fields = max(matches.values(), key=len, default=set())
        if n == 4:
            # A supplier filing does not establish an unrelated demand's identity.
            demands = [x for x in matches.values() if '公开需求' in x]
            fields = max(demands, key=len, default=fields)
            if any('供给关系' in x for x in matches.values()):
                fields = fields | {'供给关系'}
        missing = [key for key in goal.fields if key not in fields]
        own = {doc['id'] for doc in documents if any(h['id'] == task['id'] for h in doc.get('hits', []))}
        tied = [f for f in facts if f['topic'] == task['topic']
                and any(ref['doc_id'] in matches or ref['doc_id'] in own for ref in f['evidence'])]
        if n == 5 and not any(f.get('site') and f.get('location_basis') == 'explicit_site'
                              and f['status'] == 'verified' and f.get('kind') == 'stat'
                              and re.search('销量|销售量|产能利用率', f.get('predicate', ''))
                              and any(ref['doc_id'] in matches and '本地厂址' in matches[ref['doc_id']]
                                      for ref in f['evidence']) for f in facts):
            missing.append('单厂产销归属')
        conflict = any(f['status'] == 'conflict' for f in tied)
        if conflict:
            missing.append('更正公告与冲突口径')
        tier = 'gpt' if conflict or task['id'] in failures else goal.tier
        if n == 4 and '公开需求' in fields and '供给关系' not in fields and '主体' in fields:
            tier = 'gpt'
        level = 'missing' if not matches else 'partial' if missing else 'full'
        priority = goal.weight + (3 if not matches else 0) + (20 if conflict else 0)
        coverage.append(dict(id=task['id'], number=n, level=level, missing=missing, documents=list(matches),
                             tier=tier, priority=priority, conflict=conflict))
    return coverage


def supplement(tasks, assessments):
    """One search per unresolved question. Only static field labels and the public region leave here."""
    originals = {t['id']: t for t in tasks}
    ranked = sorted((a for a in assessments if a['missing']), key=lambda a: (-a['priority'], a['number']))
    jobs = []
    for item in ranked[:6]:
        original = originals[item['id']]
        province, city, _ = original['query'].split(maxsplit=2)
        number, tier = item['number'], item['tier']
        target = _GOALS[number].query
        if number == 4 and tier == 'gpt' and '公开需求' not in item['missing']:
            target = '招股说明书、交易所问询回复原件，产品配套、供应方和实际交付阶段'
        query = f"{province} {city} {target}。重点补查{'、'.join(item['missing'])}。"
        uid = hashlib.sha256((original['id'] + tier + query).encode()).hexdigest()[:24]
        jobs.append(dict(id='gap-' + uid, parent=original['id'], number=number, tier=tier,
                         topic=original['topic'], channel=original['channel'], query=query))
    return sorted(jobs, key=lambda job: job['tier'])
