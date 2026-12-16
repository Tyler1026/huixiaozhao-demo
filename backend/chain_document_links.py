"""Conservative same-document candidates for independent delivery review.

A city in a legal name is an identity clue only. Neither a shipment nor a
name establishes a production address, running capacity or market strength.
"""
import re

from .chain_assessment import _aliases


_WORD = r'[\u3400-\u9fffA-Za-z0-9·]'
_ALIAS = rf'(?P<alias>{_WORD}{{2,18}})'
_COMPANY = rf'(?P<company>{_WORD}{{2,40}}?(?:股份有限公司|有限责任公司|有限公司))'
_DEFINITIONS = (
    re.compile(r'^[“「"]?' + _ALIAS + r'[”」"]?\s*(?:是指|指)\s*' + _COMPANY + r'(?=$|[，,、（(\s])'),
    re.compile(r'^' + _COMPANY + r'\s*[（(]\s*(?:以下简称|下称|简称)\s*[“「"]?'
               + _ALIAS + r'[”」"]?\s*[）)]'),
)
_GENERIC = re.compile(r'^(?:本?公司|发行人|上市公司|集团|本集团|子公司|本企业|客户|供应商|甲方|乙方|我司)$')
_INVALID = re.compile(r'更正|撤回|有误|错误|不实|澄清|否认|并非|不生产|未生产|代工|委托|外包|转售|转交|外购|代理|'
                      r'预计|预期|计划|尚未|未能|尚待|拟于|拟向|传言|假设|如果|可能|取消|暂停|终止|停止')
_RETRACTION = re.compile(r'^(?:上述|前述|以上|此前|原|该|现|后续|特此|经核实|公司|本公司|关于|对|另行|本次|[，,])*'
                         r'(?:表述|内容|披露|说法|信息|公告|报道|交付记录|交付情况|交付信息|交付表述)?'
                         r'(?:有误|不实|错误|更正|纠正|澄清|勘误|撤回|予以撤回|并不属实)')
_DIMENSION = r'\d+(?:\.\d+)?(?:英寸|寸|毫米|厘米|纳米|微米|mm|cm|[μµu]m|nm)'
_SIZE = re.compile('^' + _DIMENSION, re.I)
_END_SIZE = re.compile(_DIMENSION + '$', re.I)
_ACTOR_PREFIX = r'(?:(?:报告期内|本报告期内|本期|截至目前|目前|今年|\d{4}年(?:\d{1,2}月)?)[，,]?)?' \
                r'(?:(?:本?公司)?(?:全资子公司|控股子公司|子公司))?'
_CUSTOMER = r'向(?:下游|终端|国内|主要|部分|多家|相关)?客户(?:[A-Z])?'
_DELIVERY = re.compile(
    r'(?:(?:现已|已经|已)(?:' + _CUSTOMER + r')?|(?:' + _CUSTOMER + r')(?:已经|已))'
    r'(?P<batch>小批量|批量|正式|陆续|首批)?'
    r'(?:交付了?(?P<after>小批量|批量|首批)?(?P<direct>[^，,。；;！？!?]{2,90})'
    r'|完成了?(?P<completed>[^，,。；;！？!?]{2,90}?)的?(?P<before>小批量|批量|首批)?交付)'
    r'[。；;]?$')
_PRODUCT_PREFIX = re.compile(r'^(?:的)?(?:[\u3400-\u9fffA-Za-z]{0,12}?(?:主要产品|主营产品|核心产品|产品)'
                             r'(?:主要)?(?:以|包括|包含|为|是|有|：|:)|主营|主要生产|生产|主要经营|主要销售|主打)$')


def _compact(value):
    return re.sub(r'\s+', '', value)


def _identities(text, city):
    # Collect non-local definitions too. An alias assigned to two legal
    # entities cannot select a local party just because one name is familiar.
    by_alias = {}
    for line in re.split(r'[。；;\n]', text):
        line = line.strip()
        if not line or len(line) > 400 or '公司' not in line:
            continue
        for pattern in _DEFINITIONS:
            match = pattern.match(line)
            if not match:
                continue
            alias, company = match['alias'], match['company']
            by_alias.setdefault(alias, {}).setdefault(company, line)
    places = _aliases(city)
    for alias, companies in by_alias.items():
        if len(companies) != 1 or _GENERIC.fullmatch(alias):
            continue
        company, quote = next(iter(companies.items()))
        if (any(place in company for place in places)
                and not re.search(r'客户|供应商|曾用名|原名|更正|不再|并非|代工|委托|、', quote)):
            yield alias, company, quote


def _size_product(value):
    size = _SIZE.match(value)
    return (size[0], value[size.end():]) if size else ('', value)


def _raw_product(quote, product):
    # Recover the PDF's whitespace, including a line break inside a word.
    return re.search(r'\s*'.join(map(re.escape, product)), quote)[0]


def _short_form(text, full, short):
    # Keep the distinguishing type AND head noun, dropping only an interior
    # material qualifier. Never infer the type from the head noun alone.
    prefix = re.match(r'^[\u3400-\u9fffA-Za-z0-9]{1,8}?(?:型|级)', full)
    if not prefix or not short.startswith(prefix[0]):
        return False
    head = short[prefix.end():]
    # Be conservative about dropping parts of compound materials. For
    # example, silicon and silicon carbide are different substrates.
    if len(head) != 2 or not full.endswith(head) or len(full) - len(short) < 2:
        return False
    # Multiple materials with that same type and head make the omission
    # ambiguous even when all of them appear in the same issuer's report.
    possibilities = re.findall(re.escape(prefix[0]) + r'[\u3400-\u9fffA-Za-z0-9]{0,12}?' + re.escape(head), text)
    # A coordination such as “A型和B型衬底” names two types, not a
    # third material between the type and the noun.
    distinct = {item for item in possibilities if not re.fullmatch(
        r'(?:和|及|与|或)[\u3400-\u9fffA-Za-z0-9]{1,8}(?:型|级)', item[prefix.end():-len(head)])}
    return distinct == {full, short}


def _product_context(records, actor, alias, identity, product, size):
    for quote in records:
        line = _compact(quote)
        if product not in line or _INVALID.search(line):
            continue
        subject = actor.match(line)
        if subject:
            start = subject.end()
        elif (line.startswith(('公司', '本公司')) and re.search(r'控股子公司|全资子公司', identity)
              and re.search(r'(?:同时|其中|此外|控股子公司|全资子公司|[，,])' + re.escape(alias)
                            + r'(?!(?:的)?(?:客户|供应商|代工厂))', line)):
            # A consolidated product description is usable only as context
            # when it also explicitly names this subsidiary.
            start = 3 if line.startswith('本公司') else 2
        else:
            continue
        before = line[start:line.index(product)]
        stated = _END_SIZE.search(before)
        if stated:
            if stated[0] != size:
                continue
            before = before[:stated.start()]
        if _PRODUCT_PREFIX.fullmatch(before) and not re.search(r'其他|另一|客户|供应商|公司', before):
            return quote
    return ''


def _records(text):
    # A glossary row or page header need not end in punctuation. Keep soft
    # line wraps *inside* sentences, especially inside product names.
    for match in re.finditer(r'[^。！？!?；;]+[。！？!?；;]?', text):
        quote = match[0].strip()
        lines = quote.splitlines(keepends=True)
        start = 0
        for index, line in enumerate(lines[:-1]):
            if any(pattern.match(line.strip()) for pattern in _DEFINITIONS) or re.match(
                    r'^(?:\d+\s*/\s*\d+$|[一二三四五六七八九十0-9]+、|（[一二三四五六七八九十]+）|'
                    r'.{0,60}(?:年报|年度报告|季度报告)$)', line.strip()):
                start = index + 1
        if start:
            quote = ''.join(lines[start:]).strip()
        if quote:
            yield quote


def document_links(text, name, city):
    """Return literal spans for review within ONE archived original only."""
    if not all(isinstance(value, str) and value.strip() for value in (text, name, city)):
        return []
    name = _compact(name)
    if not 2 <= len(name) <= 60:
        return []
    requested_size, product = _size_product(name)
    compact = _compact(text)
    if len(product) < 2 or product not in compact or '交付' not in compact:
        return []
    records = list(_records(text))
    events = [(i, _compact(q)) for i, q in enumerate(records) if len(q) <= 400 and '交' in q]
    output = []
    for alias, company, identity in _identities(text, city):
        actor = re.compile('^' + _ACTOR_PREFIX + '(?:' + re.escape(company) + '|' + re.escape(alias) + ')')
        for index, line in events:
            quote = records[index]
            subject = actor.match(line)
            if not subject or _INVALID.search(line):
                continue
            inline = _DEFINITIONS[1].match(line)
            if inline and (inline['company'], inline['alias']) != (company, alias):
                continue
            event = _DELIVERY.fullmatch(line[(inline or subject).end():])
            if not event:
                continue
            following = _compact(records[index + 1]) if index + 1 < len(records) else ''
            if _RETRACTION.match(following):
                continue
            item = event['direct'] or event['completed']
            size, delivered = _size_product(item)
            if requested_size and requested_size != size:
                continue
            exact = delivered == product
            if not exact and not _short_form(compact, product, delivered):
                continue
            context = _product_context(records, actor, alias, identity, product, size)
            if not exact and not context:
                continue
            if len(context) > 400:
                continue
            small = '小批量' in (event['batch'], event['before'], event['after'])
            output.append(dict(alias=alias, company=company, relation='exact' if exact else 'short',
                               product_span=_raw_product(quote, item if requested_size else delivered),
                               identity_quote=identity, product_quote=context or quote, delivery_quote=quote,
                               batch='small' if small else 'unspecified'))
    return output
