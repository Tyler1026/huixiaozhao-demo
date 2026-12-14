"""Select a small, question-specific set of evidence from the authorized chat corpus."""
import re

from .kb_context import material_retrieval_text


# The published policy heading and its display label differ. Match actual section
# names, not the project's industry label (older callers send that as "topic").
_POLICY = '政策、规划与领导关注'
_PARK = '园区与承载条件'
_COMPANY = '链主与存量企业'
_INDUSTRY = '主导产业与产业链'
_ASK = {
    _INDUSTRY: re.compile('产业链|主导产业|产业基础|细分方向|产业集群|招引方向|补链|强链|上下游'),
    _PARK: re.compile('园区|开发区|落地|落在|承载|选址|厂房|用地|能耗|载体'),
    _COMPANY: re.compile('企业|公司|链主|供应商|客户|厂商'),
    _POLICY: re.compile('政策|补贴|奖补|扶持|规划|准入|资助'),
}
_EVIDENCE = {
    _INDUSTRY: re.compile('产业|补链|供应链|上下游|配套|产能'),
    _PARK: re.compile('园区|产业园|开发区|经开区|高新区|厂房|用地|地块|能耗|承载|载体|电力|环评'),
    _COMPANY: re.compile('企业|公司|集团|股份|链主|供应商|厂商|客户'),
    _POLICY: re.compile('政策|条例|通知|补贴|奖补|扶持|规划|准入|资助|办法'),
}
_CARRIER = re.compile('厂房|用地|地块|用电|电力|能耗|环评|排污|准入|承载|载体|标准地|可供|工业用水')
_COMPANY_NAME = re.compile('公司|集团|股份|厂商|企业名录')


def _section(name):
    return _POLICY if name == '政策、规划与国家战略' else name


def _focus(question, city):
    """Consecutive terms from the request, without generic task and city words."""
    text = question[:512].lower()
    if city:
        text = text.replace(city.rstrip('市县区').lower() or city.lower(), ' ')
    for pattern in _ASK.values():
        text = pattern.sub(' ', text)
    text = re.sub(
        '招商|招引|引进|哪些|重点|推荐|适合|项目|对接|情况|条件|优先|方向|本地|现有|相关|请问|提供|我们|如何|投资|分析|产业|材料来源'
        '|分布|当地|本市|承接|资料|有何|主要|能够|列出|目前|希望|负责人|结合|区县|为什么|具体|依据|确认|信息',
        ' ', text)
    terms = set()
    for word in re.findall(r'[a-z0-9]{2,}|[一-鿿]{2,}', text):
        if word.isascii() or len(word) == 2:
            terms.add(word)
        else:
            terms.update(word[i:i+3] for i in range(len(word)-2))
    return terms


def select_chat(question, corpus, retrieve, limit=6):
    """Keep the existing lexical score and order, reserving only useful matches."""
    chunks = corpus['chunks']
    section = _section(corpus['topic'])
    if section and (section in _ASK or section in corpus['section_titles']):
        scoped = [c for c in chunks if _section(c.get('topic')) == section]
        return retrieve(question, scoped, top_k=limit)

    requested = [key for key, pattern in _ASK.items() if pattern.search(question)]
    if len(requested) < 2:
        return retrieve(question, chunks, top_k=limit)

    # Rank the whole eligible corpus before truncating; a topic missing in the
    # first six cannot be recovered by shuffling just those six.
    _, ranked = retrieve(question, chunks, top_k=len(chunks))
    focus = _focus(question, corpus['city'])
    evidence = [(score, row, material_retrieval_text(row).lower()) for score, row in ranked]
    # An incidental phrase like "告诉我" must not disqualify every company.
    # Only use distinctive terms that actually recur in the retrieved corpus.
    focus = {term for term in focus if any(term in text for _, _, text in evidence)}
    wants_capacity = bool(_CARRIER.search(question))
    candidates = {}
    eligible = []
    for score, row, text in evidence:
        kind = _section(row.get('topic'))
        if kind not in requested or row.get('correction'):
            eligible.append((score, row))
            continue
        detail = sum(term in text for term in focus)
        specific = ((kind == _PARK and bool(_CARRIER.search(text))) or
                    (kind == _COMPANY and bool(_COMPANY_NAME.search(text))))
        # A company needs a product match when the user names one. Local land
        # and utility figures can still be useful without naming the product.
        if kind == _COMPANY and focus and not detail:
            continue
        if kind == _PARK and not (detail or specific or
                                  (not wants_capacity and _EVIDENCE[kind].search(text))):
            continue
        eligible.append((score, row))
        if not _EVIDENCE[kind].search(text):
            continue
        if not (detail or specific or any(m.group() in text for m in _ASK[kind].finditer(question))):
            continue
        strength = (detail, specific, score)
        if kind not in candidates or strength > candidates[kind][0]:
            candidates[kind] = (strength, row)

    # Prefer saved corrections even if they take up all available positions.
    priority = [id(row) for _, row in eligible if row.get('correction')]
    priority.extend(id(row) for _, row in candidates.values())
    priority.extend(id(row) for _, row in eligible)
    chosen = set(list(dict.fromkeys(priority))[:limit])
    selected = [(score, row) for score, row in eligible if id(row) in chosen][:limit]
    return [row for _, row in selected], selected
