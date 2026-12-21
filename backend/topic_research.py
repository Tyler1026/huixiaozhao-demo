"""Bounded public research for interactive topic reports.

Only public labels selected by the server leave this module. Questions and saved basis
are checked locally; they are never appended to an external search query.
Search transport, response limits and URL guards belong to the existing live
report provider. This module neither downloads arbitrary URLs nor calls a model.

``ready`` means original excerpts were retrieved, not that a report is true.
Report checks distinguish cross_checked, single_source and unsupported. Even a
cross check proves only support by these saved passages, not exhaustive truth.
"""
from __future__ import annotations

import datetime as dt
import copy
import hashlib
import json
import os
import math
import re
import time
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from urllib.parse import urlsplit

from report_service import full_contract as contract
from report_service import full_synthesis as grounding
from report_service import providers
from report_service.hosted import configured_environment
from report_service.full_provider import FullLiveProvider
from .source_article import source_article_body, source_article_spans, source_publication_date

MAX_SOURCES = 20
MAX_CHAIN_SOURCES = 48
MAX_CHAIN_QUOTES_PER_URL = 12
MAX_CHAIN_EVIDENCE_CHARS = 40000
MAX_EXCERPT_CHARS = 1600
MAX_FULLTEXT_CHARS = 120000
MAX_CHECKS = 80
_REF = re.compile(r'\[(tr_[a-f0-9]{20})\]')
_ANY_SOURCE_REF = re.compile(r'\[((?:tr_)[A-Za-z0-9_]+|\d+|[Ee]\d+)\]')
_URL = re.compile(r'https?://[^\s<>\[\]（）()，。；;、"\']+')
_NUMBER = re.compile(r'\d[\d,.]*(?:\s*(?:%|％|亿元|万元|元|吨|亩|平方公里|平方米|公里|家|项|个|发|颗|年|月|日))')
_UNCERTAIN = re.compile(r'待核|未核|未披露|未显示|未检索|无证据|无法确认|不能确认|尚不明确|可能|推断|建议|拟议')
_PLAN = re.compile(r'拟(?:建|于|在|投资)|计划|预计|将于|力争|到20\d{2}年|目标')
_COMPLETE = re.compile(r'启用|投产|建成|竣工|落地|交付|已形成|已布局|已签')
_PROMISE = re.compile(r'(?:落地即|即可|必将|保证|确保|锁定).{0,35}(?:订单|采购|收益|补贴|营收)')
_ABSENCE = re.compile(r'❌\s*(?:\*\*)?\s*缺失|本地.{0,12}(?:不存在|缺失|空白)|全部外购|零布局')
_LOCATION = re.compile(r'(?P<name>[\u3400-\u9fffA-Za-z0-9（）()·]{2,50}?(?:股份有限公司|有限责任公司|有限公司|公司|集团))\s*(?:的)?\s*(?P<kind>注册地址|注册地|住所|办公地址|总部)\s*(?:为|在|位于|：|:)?\s*(?P<place>[^，。；;\n]{2,55})')
_CHAIN_ASSESSMENT = re.compile(
    r'薄弱|短板|不足|短缺|缺乏|瓶颈|卡脖子|外部依赖|进口依赖|依赖进口|对外依存|'
    r'供需对接|供应缺口|供给缺口|配套能力|协同机制|中试资源|技术成熟度|成熟(?:产品|机载|配套)|'
    r'已(?:形成|建成|投产|具备|集聚|实现)|量产|批量(?:化)?生产|产能|研发能力|'
    r'研发平台|中试平台|供应体系|配套体系|完善的产业生态')
_CHAIN_BASE = re.compile(r'已(?:经)?(?:形成|建成|投产|具备|集聚|实现|交付)|组建|量产|批量(?:化)?生产|现有.{0,12}(?:企业|供应|产能)|覆盖.{0,12}(?:研发|生产|供应)')
_CHAIN_CONSTRAINT = re.compile(r'不足|短缺|缺乏|短板|瓶颈|不畅|脱节|受制|受限|进口依赖|依赖进口|对外依存')
# Only used when a diagnostic paragraph borrows its industry context from the
# source title. A city name or a generic government-site title is insufficient.
_INDUSTRY_CONTEXT_TERMS = (
    '低空', '航空', '航天', '火箭', '卫星', '生物医药', '医药', '制药', '医疗',
    '能源', '储能', '氢能', '聚变', '半导体', '芯片', '集成电路', '汽车',
    '钢铁', '农业', '房地产', '文旅', '旅游', '教育')
_ENERGY_BRANCHES = (
    ('hydrogen', '氢能 制氢 储氢 运氢 加氢',
     re.compile(r'氢能|氢基|绿氢|制氢|储氢|运氢|加氢|液氢|氢气|电解槽|电解水|燃料电池|膜电极|双极板|质子交换膜')),
    ('long_duration', '长时储能 液流电池 压缩空气储能 熔盐储热',
     re.compile(r'长时储能|液流电池|全钒|铁铬|锌溴|压缩空气(?:储能|系统)?|熔盐|储热|热储能')),
)
_RESEARCH_ROLES = ('constraint', 'demand', 'supply', 'planning', 'background')
_RESEARCH_CONSTRAINT = re.compile(r'短板|不足|短缺|缺乏|瓶颈|依赖|受制|受限|不畅|脱节|难以|过长|偏高|偏低|成本高|效率低|进度慢|手续复杂|仍需.{0,18}验证|尚待.{0,18}验证|仍.{0,8}面临.{0,12}挑战')
_RESEARCH_DEMAND = re.compile(r'需求|采购|订单|所需|需要|应用条件|并网|交付')
_RESEARCH_SUPPLY = re.compile(r'已(?:建成|投产|形成|交付|实现)|现有|生产|制造|供应|产品|研制|研发|提供')
_RESEARCH_PLANNING = re.compile(r'规划|行动方案|行动计划|培育|支持|鼓励|推动|引导|布局|到20\d{2}年')


def energy_topic_branches(topic):
    """Split only the explicit hydrogen/long-duration combined direction."""
    if not (re.search(r'氢', topic) and re.search(r'长时储能|液流|压缩空气|熔盐', topic)):
        return ()
    return _ENERGY_BRANCHES


def _research_tags(quote, topic, title=''):
    branches = energy_topic_branches(topic)
    branch_ids = [key for key, _, pattern in branches if pattern.search(quote)]
    # An identity table may rely on its document title, but a generic lithium
    # battery paragraph cannot inherit long-duration relevance from a page.
    if branches and not branch_ids and re.search(r'公司.{0,8}名称|注册地址|公司网址', quote):
        branch_ids = [key for key, _, pattern in branches if pattern.search(title)]
    if (branches and not branch_ids and _RESEARCH_CONSTRAINT.search(quote)
            and re.search(r'离子膜|交换膜|电极|电解液|稳定性|活性物质|碳毡|电堆|催化剂|双极板|能量效率', quote)
            and not re.search(r'锂离子|锂电池|动力电池|新能源汽车', quote)):
        branch_ids = [key for key, _, pattern in branches if pattern.search(title)]
    roles = [role for role, pattern in (('constraint', _RESEARCH_CONSTRAINT),
             ('demand', _RESEARCH_DEMAND), ('supply', _RESEARCH_SUPPLY),
             ('planning', _RESEARCH_PLANNING)) if pattern.search(quote)]
    return branch_ids, roles or ['background']


def _balanced_report_rows(candidates, limit, topic, char_limit=40000):
    """Balance complete excerpts across technical branches and evidence roles."""
    branches = [key for key, _, _ in energy_topic_branches(topic)] or ['topic']
    buckets = []
    for role in _RESEARCH_ROLES:
        for branch in branches:
            buckets.append([row for row in candidates if role in row.get('research_roles', ['background'])
                and (branch == 'topic' or branch in row.get('research_branches', []))])
    selected, seen, size = [], set(), 0
    while any(buckets) and len(selected) < limit:
        for bucket in buckets:
            while bucket and bucket[0]['id'] in seen:
                bucket.pop(0)
            if not bucket or len(selected) >= limit:
                continue
            row = bucket.pop(0); seen.add(row['id'])
            cost = len(json.dumps(row, ensure_ascii=False))
            if size + cost <= char_limit:
                selected.append(row); size += cost
    return selected


def _digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _clean(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value or ''))


def _public_label(value, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError('invalid_public_label')
    value = value.strip()
    if (re.search(r'[\x00-\x1f@/:\\<>]|\d{7,}', value)
            or not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9（）()·、， ,+\-]+', value)):
        raise ValueError('invalid_public_label')
    return value


def _document_title(title, fulltext):
    """Recover a displayed document heading when search only returns site chrome."""
    if not re.search(r'人民政府(?:网站)?$|政府网站$|门户网站$|^首页$|^无标题$', title or ''):
        return title
    for line in fulltext[:1500].splitlines()[:12]:
        heading = line.strip().lstrip('#').strip()
        if (12 <= len(heading) <= 140 and heading.startswith('《') and heading.endswith('》')
                and re.search(r'方案|规划|意见|办法|通知', heading)):
            return heading
    return title


def search_plan(city, topic, mode='draft', *, local_first=False):
    """No questionnaire answers, materials, company secrets or model text."""
    city, topic = _public_label(city, 40), _public_label(topic, 100)
    if mode not in ('draft', 'full', 'chain'):
        raise ValueError('invalid_mode')
    common = f'{city} {topic}'
    if mode == 'chain':
        from .topic_chain import _CHIP_TOPIC, research_facets
        facets = research_facets(topic)
        # Intent words otherwise bias every query toward future action plans.
        # These two shorter queries explicitly look for existing local supply.
        subject = re.sub(r'本地化|国产替代|前沿赛道|补链|强链|招引|招商|承接|集聚|培育', '', topic).strip() or topic
        focus = (('材料供应', '材料制备 量产', '应用 采购') if _CHIP_TOPIC.search(subject)
                 else ('材料 关键部件', '研制 制造 总装 测试', '运营 应用 服务'))
        lanes = [f'{common} 产业链 {lane} {role} ' + ' '.join(facets[lane][:5])
                 for lane, role in zip(('上游', '中游', '下游'), focus)]
        plans = [f'{common} 产业链 行动方案 全文 site:gov.cn', f'{common} 产业链 规划 建成 投产 原文']
        gaps = [f'{common} 本地产业链 短板 配套不足 供应缺口 外部依赖 原文',
                f'{common} 本地产能 研发中试 量产 协同配套 现状 原文']
        local = [f'{city} {subject} 现有企业 生产基地 已投产 已交付',
                 f'{city} {subject} 上下游 配套产品 研发制造 已形成']
        return local + gaps + lanes + plans if local_first else lanes + plans + gaps + local
    branches = energy_topic_branches(topic)
    if branches:
        roles = ['现有企业 产品 产线 供应 已投产 已交付 年度报告',
                 '成本 效率 关键部件 交付周期 并网 技术瓶颈 原文',
                 '产业规划 行动方案 重点培育 site:gov.cn']
        if mode == 'full':
            roles.insert(2, '项目 应用 采购 需求 验证条件 官方原文')
        return [f'{"" if role.startswith("成本 效率") else city + " "}{label} {role}'
                for role in roles for _, label, _ in branches]
    queries = [f'{common} 现有企业 产品 产线 供应 已投产 已交付 企业官网 年度报告',
               f'{common} 需求 进口依赖 技术瓶颈 研发 中试 验证阶段 官方原文',
               f'{common} 产业政策 行动方案 适用条件 site:gov.cn']
    if mode == 'full':
        queries += [f'{common} 注册地址 生产基地 公司公告',
                    f'{common} 开工 投产 项目进度 官方 核实']
    return queries


def _public_nodes(node_targets, limit=6):
    """Keep only bounded server-selected products and optional public legal names."""
    from .topic_chain import _DOCUMENT_NAME, _GENERIC_NAMES
    names = {}
    for target in node_targets or ():
        name = target.get('name') if isinstance(target, dict) else target
        if not isinstance(name, str):
            continue
        name = name.strip()
        if (name in names or name in _GENERIC_NAMES or _DOCUMENT_NAME.search(name)
                or name in {'解决方案', '整体解决方案', '应用场景', '终端应用'}):
            continue
        try:
            # A slash can be part of a product (DC/DC). Preserve it for
            # matching the original even though the search label omits it.
            _public_label(name.replace('/', ' '), 100)
        except ValueError:
            continue
        company = target.get('public_company') if isinstance(target, dict) else None
        if (not isinstance(company, str) or re.search(r'\d{7,}', company)
                or not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9（）()·]{2,50}(?:有限公司|有限责任公司|股份公司)', company)):
            company = ''
        names[name] = company
        if len(names) == limit:
            break
    return names


def node_search_plan(city, topic, node_targets):
    """Public server-selected node labels only; never private questionnaire text."""
    city = _public_label(city, 40)
    _public_label(topic, 100)
    # Share the batch deadline across products before scheduling follow-ups.
    first_round, follow_ups = [], []
    for product, company in _public_nodes(node_targets).items():
        name = product.replace('/', ' ')
        first_round.append(f'{city} {name} 生产基地 企业 项目进展 投产 供应 采购需求')
        follow_ups.append(f'{company or city} {name} 年度报告 交付 履约风险 进口依赖 技术瓶颈')
    return first_round + follow_ups


def _city_chain_queries(city, topic, targets):
    """One wave of up to three queries. Each product still needs its own quote."""
    city, topic = _public_label(city, 40), _public_label(topic, 100)
    products = _public_nodes(targets, limit=10)
    if len(products) <= 1:
        return node_search_plan(city, topic, targets)
    # The route interleaves lanes. A stride of three keeps similar products
    # together and gives each group a search worker without a second queue.
    names = [((company + ' ') if company else '') + name.replace('/', ' ')
             for name, company in products.items()]
    return [city + ' ' + ' 或 '.join(names[i::3]) +
            ' 在当地的工厂、投产或交付履约风险，查地方政府原文或交易所、巨潮资讯公告'
            for i in range(min(3, len(names)))]


def _publisher(url):
    host = (urlsplit(url).hostname or '').lower()
    parts = host.split('.')
    # Conservative comparison only, not a URL validation or routing primitive.
    return '.'.join(parts[-3:] if host.endswith(('.gov.cn', '.com.cn', '.org.cn')) else parts[-2:])


def _primary_type(url, trusted_company_domains):
    host = (urlsplit(url).hostname or '').lower()
    kind = contract.classify_source_type(host)
    if kind in ('government', 'disclosure'):
        return kind
    from .public_research import academic_primary_source_type
    if academic_primary_source_type(url) == 'research':
        return 'research'
    for domain in trusted_company_domains:
        if host == domain or host.endswith('.' + domain):
            return 'company'
    return ''


def _grams(text):
    dense = re.sub(r'[^\w\u3400-\u9fff]', '', text.lower())
    return {dense[i:i+9] for i in range(max(0, len(dense)-8))}


def _same_origin(a, b):
    if contract.canonical_url(a['url']) == contract.canonical_url(b['url']):
        return True
    aa, bb = _grams(a['quote']), _grams(b['quote'])
    # Same press release hosted elsewhere is not an independent witness.
    return bool(aa and bb and len(aa & bb) / min(len(aa), len(bb)) >= .82)


def _document_keys(entry):
    """Explicit document identities, not a shared generic website title."""
    title = entry.get('title', '')
    keys = {_clean(value) for value in re.findall(r'《([^》]{6,180})》', title)}
    keys.update(_clean(value) for value in grounding._DOCUMENT.findall(
        title + '\n' + entry.get('quote', '')))
    if re.search(r'方案|规划|办法|措施|意见', title) and len(_clean(title)) >= 12:
        keys.add(_clean(title))
    return keys


def _independent_sources(a, b):
    # Stored origin IDs describe acquisition, and may differ for a repost or a
    # second extraction of the same document. Recheck the saved passages too.
    if not a.get('origin_id') or not b.get('origin_id'):
        return False
    if a['origin_id'] == b['origin_id'] or _publisher(a['url']) == _publisher(b['url']):
        return False
    if _same_origin(a, b) or _document_keys(a) & _document_keys(b):
        return False
    return True


def _crosscheck_identity(statement):
    """Only auto-verify identities this deterministic checker can bind.

    An industrial narrative needs semantic review of its product, stage and
    conditions. Literal support still earns single_source, not a fabricated
    independent verdict based on a shared capacity/completion phrase.
    """
    claim = _stripped(statement)
    if _LOCATION.search(claim):
        return True
    groups = grounding._metric_groups(claim)
    return bool(groups and not any(key in {'产能', '投资', '研发'} for key, _ in groups)
                and grounding._claim_years(claim)
                and (grounding._claim_regions(claim) or grounding._claim_companies(claim)))


def _balanced_chain_rows(candidates, limit, char_limit=None, *, targets=(), city=''):
    """Keep whole diagnostic excerpts alongside the three industrial lanes."""
    selected, seen, size = [], set(), 0
    if targets:
        from .chain_assessment import _aliases
        from .chain_node_research import _RISK
        aliases = _aliases(city)

        def priority(row):
            # Selection hints only. A place name in a document never grants
            # the node a local scope, an operational finding or a grade.
            quote = row['quote']
            return (any(alias in quote for alias in aliases), bool(_RISK.search(quote)),
                    bool(_CHAIN_BASE.search(quote) or _CHAIN_CONSTRAINT.search(quote)),
                    row.get('published_at') or '', row.get('relevance_score', 0))

        ranked = sorted(candidates, key=priority, reverse=True)
        buckets = {name: [row for row in ranked if name in row['target_nodes']] for name in targets}
    else:
        buckets = {lane: [row for row in candidates if lane in row.get('chain_facets', [])]
                   for lane in ('约束', '基础', '评价', '上游', '中游', '下游')}
    def key(row):
        return row.get('id') or row['quote']
    def accept(row):
        nonlocal size
        seen.add(key(row))
        cost = len(json.dumps(row, ensure_ascii=False))
        if char_limit is not None and size + cost > char_limit:
            return
        selected.append(row); size += cost
    while any(buckets.values()) and len(selected) < limit:
        for lane in buckets:
            while buckets[lane] and key(buckets[lane][0]) in seen:
                buckets[lane].pop(0)
            if buckets[lane] and len(selected) < limit:
                row = buckets[lane].pop(0)
                accept(row)
    for row in candidates:
        if len(selected) >= limit:
            break
        if key(row) not in seen:
            accept(row)
    return selected


_PAGE_FOOTER = re.compile(r'(?m)^[ \t　]*([1-9]\d{0,3})[ \t　]*[/／][ \t　]*([1-9]\d{0,3})[ \t　]*\r?$')
_REPORT_HEADER = re.compile(r'^[^\r\n。！？；，]{0,100}20\d{2}\s*年(?:半年度|年度|第[一二三四1-4]季度)报告(?:全文)?$')
_PDF_TITLE = re.compile(r'^(?:公开\s*)?PDF(?:\s*原文.*)?$|\.pdf$|^\[PDF\]', re.I)
_PDF_HEADING = re.compile(r'^(?:第[一二三四五六七八九十百\d]+[节章]|[一二三四五六七八九十百\d]+、|[（(][一二三四五六七八九十百\d]+[）)])')
_PDF_SENTENCE_END = re.compile(r'[。！？!?]+[”’」』]*')
_PDF_SUBJECT = re.compile(r'^(?:本?公司|[\u3400-\u9fffA-Za-z]{1,24}(?:公司|集团|工厂|分厂))')


def _numbered_pages(text):
    """Trust a consistent series of standalone printed footers, never line counts."""
    footers = list(_PAGE_FOOTER.finditer(text))
    if len(footers) < 2 or text[footers[-1].end():].strip():
        return []
    total = int(footers[0][2])
    if total < len(footers):
        return []
    pages, start = [], 0
    for number, footer in enumerate(footers, 1):
        if int(footer[1]) != number or int(footer[2]) != total or not text[start:footer.start()].strip():
            return []
        pages.append((start, footer.start()))
        start = footer.end()
    return pages


def _quote_page(text, quote, pages):
    offset = text.find(quote)
    if offset < 0 or text.find(quote, offset + 1) >= 0:
        return None
    return next((number for number, (start, end) in enumerate(pages, 1)
                 if start <= offset and offset + len(quote) <= end), None)


def page_for_quote(text, quote):
    """Return a page only for a unique, unchanged excerpt within that page."""
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip():
        return None
    return _quote_page(text, quote, _numbered_pages(text))


def _pdf_passages(block):
    """Preserve soft line breaks verbatim. Drop unfinished sentences at hard boundaries."""
    pending, ambiguous = [], False
    for line in block.splitlines(keepends=True):
        label = line.strip()
        if (not label or _PAGE_FOOTER.fullmatch(label) or _REPORT_HEADER.fullmatch(label)
                or re.match(r'^\S{1,32}\s+指(?:\s|$)', label)
                or (_PDF_HEADING.match(label) and not _PDF_SENTENCE_END.search(label)
                    and not re.search(r'[，、,]$', label))):
            pending, ambiguous = [], False
            continue
        # Never join a new company to a previous subject or silently drop a
        # qualification (e.g. "尚无证据证明\n甲公司已……") before that company.
        if pending and _PDF_SUBJECT.match(label):
            ambiguous = True
        start = 0
        for match in _PDF_SENTENCE_END.finditer(line):
            if not ambiguous:
                yield ''.join(pending) + line[start:match.end()]
            pending, ambiguous = [], False
            start = match.end()
        if line[start:].strip():
            pending.append(line[start:])


def overlaps_excluded(text, quote, ranges):
    """Reject a quote if any copy overlaps an excluded half-open source range."""
    size = len(quote)
    return any(text.find(quote, max(0, start - size + 1), end + size - 1) >= 0
               for start, end in ranges)


def select_source_paragraphs(text, topic, *, limit=None, mode='draft', source_title='',
                             node_targets=(), city='', preferred_quotes=(), excluded_ranges=()):
    """Relevant whole source paragraphs; never split a sentence to fit.

    A long, unsegmented page yields no quote instead of a misleading fragment.
    City names alone do not create relevance. Reuse the saved-evidence topic
    vocabulary so the online and local retrieval boundaries agree.
    """
    from .topic_evidence import topic_terms
    if not isinstance(text, str):
        return []
    limit = (MAX_CHAIN_QUOTES_PER_URL if mode == 'chain' else 3) if limit is None else limit
    terms = topic_terms(topic)
    from .topic_chain import _CHIP_TOPIC, _node_source_supports, research_facets
    from .chain_node_research import _matches
    facets = research_facets(topic) if mode == 'chain' else {}
    chip = bool(facets and _CHIP_TOPIC.search(topic))
    targets = {name: _clean(name) for name in _public_nodes(node_targets, limit=10)} if node_targets and mode == 'chain' else {}
    if node_targets and mode == 'chain' and not targets:
        return []
    title_matches = ([term for term in terms if term.casefold() in source_title.casefold()]
                     if mode == 'chain' and isinstance(source_title, str) else [])
    own_context = {word for word in _INDUSTRY_CONTEXT_TERMS
                   if any(word in term for term in terms)}
    max_chars = 5000 if mode == 'chain' else MAX_EXCERPT_CHARS
    if not terms:
        return []
    # A web article may merely mention a report. Keep ordinary article
    # boundaries unless we have an actual PDF or a disclosure heading.
    title = source_title if isinstance(source_title, str) else ''
    pdf = bool(_PDF_TITLE.search(title) or _REPORT_HEADER.fullmatch(text.partition('\n')[0].strip())
               or (mode == 'chain' and _REPORT_HEADER.fullmatch(title)))
    pages = _numbered_pages(text) if pdf else []
    blocks = (block for span in source_article_spans(grounding._eligible_body(text))
              for block in re.split(r'\n\s*\n', span.strip()))
    candidates, seen = [], set()
    for block in blocks:
        # Preserve existing web block boundaries. PDF line wraps are not
        # paragraph breaks and must never create an independent fragment.
        lines = _pdf_passages(block) if pdf else (block.splitlines() if len(block) > max_chars else [block])
        for paragraph in lines:
            paragraph = paragraph.strip()
            minimum = 20 if targets or energy_topic_branches(topic) and _RESEARCH_CONSTRAINT.search(paragraph) else 35
            if not minimum <= len(paragraph) <= max_chars or paragraph in seen:
                continue
            if excluded_ranges and overlaps_excluded(text, paragraph, excluded_ranges):
                continue
            # The same exact-product and industry boundary used for final
            # attachment applies here, before the per-URL excerpt limit.
            normalized = _clean(paragraph) if targets else ''
            targeted = [name for name, term in targets.items() if term in normalized
                        and _matches({'quote': paragraph}, name, topic)]
            if targets and not targeted:
                continue
            matches = [term for term in terms if term.casefold() in paragraph.casefold()]
            branch_ids, roles = _research_tags(paragraph, topic, source_title)
            if energy_topic_branches(topic) and not branch_ids:
                continue
            facet_matches = {lane: [term for term in vocabulary if term.casefold() in paragraph.casefold()
                                   and (not chip or _node_source_supports(term, paragraph, topic))]
                             for lane, vocabulary in facets.items()}
            assessment = mode == 'chain' and bool(_CHAIN_ASSESSMENT.search(paragraph))
            foreign_context = any(word in paragraph and word not in own_context
                                  for word in _INDUSTRY_CONTEXT_TERMS)
            from_title = assessment and bool(title_matches) and not foreign_context
            if not targeted and not matches and not any(facet_matches.values()) and not from_title and not branch_ids:
                continue
            seen.add(paragraph)
            candidate = {'quote': paragraph, 'match_terms': matches,
                         'relevance_score': sum(min(8, len(t)) for t in matches),
                         'research_branches': branch_ids, 'research_roles': roles}
            if targeted:
                candidate['target_nodes'] = targeted
            if branch_ids and not any(pattern.search(paragraph) for _, _, pattern in energy_topic_branches(topic)):
                candidate['topic_context'] = 'source_title'
            if facets:
                candidate['chain_facets'] = [lane for lane, found in facet_matches.items() if found]
                if assessment:
                    candidate['chain_facets'].append('评价')
                if _CHAIN_BASE.search(paragraph):
                    candidate['chain_facets'].append('基础')
                if _CHAIN_CONSTRAINT.search(paragraph):
                    candidate['chain_facets'].append('约束')
                if from_title and not matches:
                    candidate['topic_context'] = 'source_title'
                    candidate['title_match_terms'] = title_matches
            candidates.append(candidate)
    candidates.sort(key=lambda entry: -entry['relevance_score'])
    if facets:
        # Select whole paragraphs across all four roles before repeated high
        # keyword-score passages can consume one page's entire allowance.
        selected = _balanced_chain_rows(candidates, limit, targets=targets, city=city)
    else:
        # Per-document balance prevents a long introduction from taking every
        # slot before its later constraint or policy direction can be selected.
        identified = [dict(row, id=str(index)) for index, row in enumerate(candidates)]
        selected = [{key:value for key, value in row.items() if key != 'id'}
                    for row in _balanced_report_rows(identified, limit, topic)]
    if preferred_quotes:
        # An approved fact only ranks already eligible paragraphs. Never turn
        # a short fact quote into a new fragment or suppress its qualifications.
        preferred = [row for row in candidates if any(q and q in row['quote'] for q in preferred_quotes)]
        if preferred:
            seen_quotes = {row['quote'] for row in preferred}
            selected = (preferred + [row for row in selected if row['quote'] not in seen_quotes])[:limit]
    if pages:
        for row in selected:
            page = _quote_page(text, row['quote'], pages)
            if page is not None:
                row['pdf_page'] = page
    return selected


def research_topic(city, topic, *, mode='draft', questions=(), basis=(), provider=None,
                   trusted_company_domains=(), now=None, progress=None, deadline_seconds=None,
                   node_targets=(), city_chain=False):
    """Search public sources and return an auditable, JSON-serializable bundle.

    ``trusted_company_domains`` must be derived by the server from established
    source metadata, not from an arbitrary client field or a search title.
    Brave description-only hits are pending: they cannot establish original
    passage support. Exa full text uses the existing bounded search transport.
    """
    output = {'status': 'unavailable', 'evidence': [], 'sources': {}, 'checks': [], 'queries': [], 'candidates': [],
              'errors': [], 'city': city, 'topic': topic, 'mode': mode,
              'automatic_research': False, 'automatic_cross_check': False}
    try:
        if node_targets:
            node_targets = tuple(node_targets)
        if city_chain and mode == 'chain' and node_targets:
            queries = _city_chain_queries(city, topic, node_targets)
        else:
            queries = (node_search_plan(city, topic, node_targets) if node_targets else
                       search_plan(city, topic, mode, local_first=city_chain))
        if not queries:
            raise ValueError('invalid_public_node')
        live = copy.copy(provider) if provider is not None else providers.OpenAIResearchProvider.from_env(configured_environment(os.environ))
        if not live.enabled:
            raise ValueError('research_disabled')
        live._validate_endpoints()
        domains = []
        for domain in trusted_company_domains:
            providers.validate_https_url('https://' + domain)
            if urlsplit('https://' + domain).hostname != domain:
                raise ValueError('invalid_company_domain')
            domains.append(domain.lower())
    except (ValueError, TypeError, AttributeError):
        output['errors'] = [{'code': 'research_configuration', 'message': '公开调研服务未配置或公开检索范围无效'}]
        return output
    stamp = now or dt.datetime.now(dt.timezone.utc).isoformat()
    try:
        budget = float((85 if mode == 'draft' else 115) if deadline_seconds is None else deadline_seconds)
    except (ValueError, TypeError):
        budget = 0
    if not math.isfinite(budget) or budget <= 0:
        output['errors'] = [{'code': 'research_deadline', 'message': '公开调研时间预算不足'}]
        return output
    budget = min(budget, 115)
    # The existing transport receives the reduced timeout on this private copy.
    live.timeout = min(float(getattr(live, 'timeout', 30)), 30, budget)
    deadline = time.monotonic() + budget
    if city_chain and mode == 'chain':
        # Reserve time to normalize returned originals before the route cutoff.
        live.chain_search_deadline = deadline - min(1.5, budget * 0.1)
    output['queries'] = queries
    closed = threading.Event()

    def emit(state, query, **extra):
        if callable(progress) and not closed.is_set():
            try:
                progress({'state': state, 'query': query,
                          'message': {'started': '正在检索公开原文', 'completed': '公开检索完成',
                                      'failed': '本项公开检索未完成'}[state], **extra})
            except Exception:
                pass  # A disconnected progress consumer cannot change evidence.

    def retrieve(query):
        if time.monotonic() >= deadline:
            raise FutureTimeout()
        emit('started', query)
        # The OpenAI path already fetches up to eight originals. Apply the
        # source-type filter before losing an official document to the top five.
        openai_chain = city_chain and mode == 'chain' and getattr(live, '_openai_search_first', False)
        payload = live._search(query, 8 if openai_chain else min(live.search_count, 5))
        normalized = live._normalize_results(payload)
        raw = payload.get('results') if isinstance(payload, dict) else []
        texts = {x.get('url'): x.get('text') for x in raw or [] if isinstance(x, dict)}
        partial = isinstance(payload, dict) and payload.get('partial_timeout') is True
        emit('failed' if partial else 'completed', query, result_count=len(normalized))
        return query, normalized, texts, partial

    evidence, seen, per_url = [], set(), {}
    source_limit = MAX_CHAIN_SOURCES if mode == 'chain' else MAX_SOURCES
    per_url_limit = MAX_CHAIN_QUOTES_PER_URL if mode == 'chain' else 3
    # Keep a bounded candidate pool until all public lane queries return. The
    # final 48-row output is balanced globally, not filled by the first query.
    candidate_limit = len(queries) * 5 * per_url_limit
    executor = ThreadPoolExecutor(max_workers=3)
    try:
        pending = [executor.submit(retrieve, query) for query in queries]
        for query, future in zip(queries, pending):
            try:
                _, results, texts, partial = future.result(timeout=max(0, deadline-time.monotonic()))
                if partial:
                    output['errors'].append({'code': 'research_deadline', 'query': query,
                                             'message': '公开检索达到时间预算，未完成的部分保留待核'})
            except FutureTimeout:
                future.cancel()
                emit('failed', query, code='research_deadline')
                output['errors'].append({'code': 'research_deadline', 'query': query,
                                         'message': '公开检索达到时间预算，未完成的部分保留待核'})
                continue
            except Exception:
                # Do not copy upstream exception bodies/keys into persisted UI data.
                output['errors'].append({'code': 'research_search_failed', 'query': query,
                                         'message': '公开检索未完成'})
                emit('failed', query, code='research_search_failed')
                continue
            for item in results:
                url = item.get('url', '')
                try:
                    providers.validate_https_url(url)
                except (ValueError, TypeError):
                    continue
                if (per_url.get(contract.canonical_url(url), 0) >= per_url_limit
                        or len(evidence) >= candidate_limit):
                    continue
                kind = _primary_type(url, domains)
                raw_text = texts.get(url)
                if not kind or not isinstance(raw_text, str) or not raw_text.strip():
                    if kind and len(output['candidates']) < MAX_SOURCES:
                        output['candidates'].append({'url': url, 'title': item.get('title', ''),
                                                     'retrieval': 'snippet', 'status': 'pending'})
                    continue
                fulltext = grounding._eligible_body(raw_text).strip()
                if len(fulltext) > MAX_FULLTEXT_CHARS:
                    continue
                source_title = _document_title(item.get('title', ''), source_article_body(fulltext))
                paragraphs = select_source_paragraphs(fulltext, topic, limit=per_url_limit, mode=mode,
                                                      source_title=source_title, node_targets=node_targets, city=city)
                canonical = contract.canonical_url(url)
                if not paragraphs:
                    if len(output['candidates']) < MAX_SOURCES:
                        output['candidates'].append({'url': url, 'title': item.get('title', ''),
                            'retrieval': 'fetched', 'status': 'pending',
                            'reason': 'no_complete_topic_relevant_paragraph'})
                    continue
                source_id = 'source_' + _digest(canonical+'\0'+fulltext)[:20]
                metadata = {'url': url, 'title': source_title,
                         'published_at': source_publication_date(fulltext, item.get('published')),
                         'published': source_publication_date(fulltext, item.get('published')), 'retrieved_at': stamp,
                         'retrieval': 'fetched', 'retrieval_provider': ('openai_discovery_public_original'
                             if getattr(live, '_openai_search_first', False) else live.search_provider),
                         'source_type': kind, 'source': urlsplit(url).hostname,
                         'search_query': query, 'search_place': city, 'status': 'source',
                         'publisher_id': _publisher(url)}
                source_probe = {'url': url, 'quote': fulltext}
                origin = next((s['origin_id'] for s in output['sources'].values()
                               if _same_origin(source_probe, {'url': s['url'], 'quote': s['fulltext']})), None)
                origin = origin or 'origin_' + _digest(fulltext)[:20]
                for paragraph in paragraphs:
                    if per_url.get(canonical, 0) >= per_url_limit or len(evidence) >= candidate_limit:
                        break
                    quote = paragraph['quote']
                    entry = dict(metadata, **paragraph, excerpt=quote, source_id=source_id,
                                 origin_id=origin, id='tr_' + _digest(url+'\0'+quote)[:20])
                    if entry['id'] in seen or not FullLiveProvider._usable_evidence([entry]):
                        continue
                    seen.add(entry['id'])
                    per_url[canonical] = per_url.get(canonical, 0) + 1
                    evidence.append(entry)
                    output['sources'].setdefault(source_id,
                        dict(metadata, id=source_id, origin_id=origin, fulltext=fulltext,
                             fulltext_sha256=_digest(fulltext)))
    finally:
        closed.set()
        executor.shutdown(wait=False, cancel_futures=True)
    if mode == 'chain':
        evidence = _balanced_chain_rows(evidence, source_limit, MAX_CHAIN_EVIDENCE_CHARS,
                                        targets=_public_nodes(node_targets, limit=10 if city_chain else 6), city=city)
    else:
        evidence = _balanced_report_rows(evidence, source_limit, topic)
    used_sources = {entry['source_id'] for entry in evidence}
    output['sources'] = {key: value for key, value in output['sources'].items() if key in used_sources}
    output['evidence'] = evidence[:source_limit]
    if not evidence:
        output['errors'].append({'code': 'original_evidence_missing', 'message': '未取得可核查的官方或企业原始正文'})
        output['status'] = 'pending' if not output['errors'][:-1] else 'unavailable'
        return output
    output['automatic_research'] = True
    output['status'] = 'pending' if output['errors'] else 'ready'
    # No private input is sent to retrieve(); it is only checked after retrieval.
    local_texts = []
    bases = [basis] if isinstance(basis, str) else list(basis or ())
    asks = [questions] if isinstance(questions, str) else list(questions or ())
    for item in bases[:MAX_CHECKS] + asks[:MAX_CHECKS]:
        value = item if isinstance(item, str) else (item.get('text') or item.get('quote') or '') if isinstance(item, dict) else ''
        if isinstance(value, str):
            local_texts.append(value)
    checked = validate_report('\n'.join(local_texts), output, require_citations=False)
    output['checks'] = checked['checks']
    output['automatic_cross_check'] = any(c['support_status'] == 'cross_checked' for c in checked['checks'])
    return output


def _statements(text):
    for line_number, line in enumerate((text or '').splitlines(), 1):
        line = re.sub(r'^[\s#>*\-]+', '', line).strip()
        if not line or re.fullmatch(r'[|\-:\s]+', line):
            continue
        # References commonly follow sentence punctuation. Keep the complete
        # line so those references and all qualifications remain bound.
        parts = [line]
        for part in parts:
            part = part.strip()
            if part and (_NUMBER.search(part) or _LOCATION.search(part) or _COMPLETE.search(part)
                         or _PROMISE.search(part) or _ABSENCE.search(part) or '排他性' in part):
                yield line_number, part


def _stripped(statement):
    return _REF.sub('', re.sub(r'\*\*|`', '', statement)).strip()


def _location_support(statement, evidence):
    match = _LOCATION.search(_stripped(statement))
    if not match:
        return None
    name, kind, place = match.group('name', 'kind', 'place')
    place = _URL.sub('', place).split('[')[0].strip(' ：:|')
    field = r'注册(?:地址|地)|住所' if kind in ('注册地址', '注册地', '住所') else r'办公地址|总部'
    for entry in evidence:
        body = source_article_body(grounding._eligible_body(entry['quote']))
        if not body:
            continue
        issuer = name in entry.get('title', '') or name in body.splitlines()[0]
        for paragraph in re.split(r'\n|[。；;]', body):
            if not (name in paragraph or issuer):
                continue
            for found in re.finditer(r'(?:' + field + r')\s*(?:为|在|位于|：|:)?\s*([^，。；;\n]+)', paragraph):
                if _clean(place) in _clean(found.group(1)):
                    return {'supported': True, 'quote': paragraph, 'source_sha256': _digest(paragraph)}
    return {'supported': False, 'reason': 'same_entity_and_address_field_not_supported'}


def _support(statement, entry):
    clean = _stripped(statement)
    original = entry.get('source_excerpt') or entry.get('excerpt') or entry.get('quote', '')
    if entry.get('retrieval') == 'snippet' or entry.get('status') in {
            'pending', 'unavailable', 'unsupported', 'rejected'}:
        return {'supported': False, 'reason': 'original_source_not_available'}
    if entry.get('_has_archive') and _clean(entry.get('quote', '')) not in _clean(original):
        return {'supported': False, 'reason': 'quote_not_in_archived_source'}
    location = _location_support(clean, [entry])
    if location is not None:
        return location
    policy_entry = dict(entry, excerpt=entry.get('source_excerpt') or entry.get('excerpt') or entry.get('quote', ''))
    policy_issues = grounding.synthesis_issues(clean, {'current': {'metadata': {'evidence': [policy_entry]}}})
    if any(issue['kind'] == 'policy_condition_lost' for issue in policy_issues):
        return {'supported': False, 'reason': 'policy_condition_lost'}
    # Generic metric overlap (e.g. "capacity") cannot bind products, policies,
    # delivery, maturity or their qualifications. Require the entire stated
    # proposition in this saved excerpt. This intentionally leaves paraphrases
    # unresolved instead of treating one keyword as an independent witness.
    claim = _clean(clean).rstrip('。；;.!！?？')
    saved = _clean(entry.get('quote', ''))
    literal = bool(claim and claim in saved)
    if literal:
        position = saved.index(claim)
        start = max(saved.rfind(mark, 0, position) for mark in '。；;！!？?\n') + 1
        ends = [saved.find(mark, position + len(claim)) for mark in '。；;！!？?\n']
        end = min((value for value in ends if value >= 0), default=len(saved))
        context = saved[start:end]
        if re.search(r'无法确认|不能确认|未能确认|尚未证实|未获证实|没有证据|说法不实|虚假|予以否认|据称|网传|传闻', context):
            return {'supported': False, 'reason': 'source_does_not_confirm_claim'}
        prefix = saved[start:position]
        if re.search(r'如果|假如|若|只有|以.{0,30}为前提|在.{0,30}条件下', prefix):
            return {'supported': False, 'reason': 'source_condition_not_in_claim'}
        if _COMPLETE.search(clean) and not _PLAN.search(clean) and _PLAN.search(context):
            return {'supported': False, 'reason': 'plan_does_not_prove_completion'}
        return {'supported': True, 'quote': entry['quote'], 'source_sha256': _digest(entry['quote'])}
    observations = grounding.evidence_observations(evidence=[entry])
    result = grounding.source_support(clean, observations, entry['url'])
    if not result.get('supported'):
        return result
    quote = result.get('quote', '')
    if _COMPLETE.search(clean) and not _PLAN.search(clean) and _PLAN.search(quote):
        return {'supported': False, 'reason': 'plan_does_not_prove_completion'}
    # The shared verifier normalizes financial quantities; additionally protect
    # counts, area and time values it deliberately does not model.
    values = {_clean(x.group()) for x in _NUMBER.finditer(clean) if not x.group().endswith('年')}
    source_values = {_clean(x.group()) for x in _NUMBER.finditer(quote)}
    nonfinancial = {v for v in values if not re.search(r'亿元|万元|元|吨|亩|%|％', v)}
    if not nonfinancial <= source_values:
        return {'supported': False, 'reason': 'count_area_or_date_not_in_same_span'}
    return {'supported': False, 'reason': 'claim_object_predicate_or_conditions_not_literal'}


def validate_report(text, research_result, *, require_citations=True):
    """Check saved original spans, not a model's self-reported verdict.

    Unsupported claims remain explicit; this function never silently repairs a
    report or upgrades user confirmation into verified evidence.
    """
    if not isinstance(text, str) or len(text) > 200000:
        return {'status': 'unsupported', 'verified': False, 'checks': [],
                'issues': [{'kind': 'invalid_or_oversized_report'}], 'scope': 'saved_original_passages_only'}
    evidence = research_result.get('evidence', []) if isinstance(research_result, dict) else []
    archives = research_result.get('sources', {}) if isinstance(research_result, dict) else {}
    evidence = [dict(e, source_excerpt=archives.get(e.get('source_id'), {}).get('fulltext', e.get('excerpt') or e.get('quote', '')),
                         _has_archive=e.get('source_id') in archives)
                for e in evidence if isinstance(e, dict)]
    by_id = {e['id']: e for e in evidence if isinstance(e, dict) and e.get('id')}
    checks, issues = [], []
    reference_pattern = _ANY_SOURCE_REF if require_citations else _REF
    unknown_refs = set(reference_pattern.findall(text or '')) - set(by_id)
    for ref in sorted(unknown_refs):
        issues.append({'kind': 'unknown_evidence_reference', 'evidence_id': ref})
    for line, statement in list(_statements(text))[:MAX_CHECKS]:
        declared = _REF.findall(statement)
        urls = _URL.findall(statement)
        selected = [e for e in evidence if e.get('id') in declared or e.get('url') in urls]
        if not require_citations:
            selected = evidence
        reasons = []
        negative_promise = re.search(r'(?:不得|不能|不应|不要|无法).{0,8}(?:承诺|保证|锁定)', statement)
        if _PROMISE.search(statement) and not negative_promise:
            reasons.append('unverified_procurement_or_benefit_promise')
        if _ABSENCE.search(statement):
            reasons.append('absence_requires_direct_survey_evidence')
        if '排他性' in statement:
            reasons.append('exclusivity_requires_comparative_evidence')
        if require_citations and not selected and not _UNCERTAIN.search(statement):
            reasons.append('missing_original_evidence_reference')
        supports = []
        supporting_entries = []
        for entry in selected:
            support = _support(statement, entry)
            if support.get('supported'):
                supporting_entries.append(entry)
                supports.append({'evidence_id': entry['id'], 'url': entry['url'],
                                 'origin_id': entry['origin_id'], 'publisher_id': entry['publisher_id'],
                                 'quote': support.get('quote', ''), 'source_sha256': support.get('source_sha256', '')})
        independent = _crosscheck_identity(statement) and any(_independent_sources(a, b)
                          for i, a in enumerate(supporting_entries) for b in supporting_entries[i+1:])
        status = 'cross_checked' if independent else 'single_source' if supports else 'unsupported'
        if reasons:
            status = 'unsupported'
        if not supports and not reasons:
            reasons = ['claim_not_supported_by_original_span']
        checks.append({'line': line, 'claim': statement, 'support_status': status,
                       'sources': supports, 'reasons': reasons,
                       'explicitly_uncertain': bool(_UNCERTAIN.search(statement))})
    if len(list(_statements(text))) > MAX_CHECKS:
        issues.append({'kind': 'claim_limit_exceeded', 'limit': MAX_CHECKS})
    status = ('cross_checked' if checks and all(c['support_status'] == 'cross_checked' for c in checks)
              else 'single_source' if checks and all(c['support_status'] != 'unsupported' for c in checks)
              else 'unsupported')
    if issues:
        status = 'unsupported'
    return {'status': status, 'verified': status == 'cross_checked', 'checks': checks, 'issues': issues,
            'scope': 'saved_original_passages_only'}
