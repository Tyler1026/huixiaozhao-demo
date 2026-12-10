"""Choose one bounded, unchanged original passage relevant to the lookup."""
import re


def place_terms(place, *, explicit_only=False):
    region = re.split(r'省|自治区|特别行政区', place)[-1].strip()
    subdivisions = re.findall(r'[^市区县]+[市区县]', region)
    if explicit_only and not subdivisions:
        return ()
    specific = subdivisions[-1].strip() if subdivisions else region
    terms = [specific.casefold()]
    if len(specific) >= 3 and specific[-1:] in '市区县':
        terms.append(specific[:-1].casefold())
    return tuple(value for value in terms if len(value) >= 2)


def evidence_excerpt(text, query, place, limit):
    if not isinstance(text, str):
        return ''
    if len(text) <= limit:
        return text
    # Place is server-owned request geography, never inferred from a source.
    regions = place_terms(place)
    topics = list(dict.fromkeys(value.casefold() for value in re.findall(r'[\w\u4e00-\u9fff]+', query.replace(place, ' '))
                                if len(value) >= 2))[:20]
    focus = [term for term in topics if term not in {'亿元','万元','万亿元','总量'}
             and not re.fullmatch(r'[0-9]+年?', term)]
    folded = text.casefold()
    # Case folding can change Unicode length. Keep offsets exact in that case.
    if len(folded) != len(text):
        return text[:limit]
    positions = {0}
    for term in (*regions, *topics):
        offset = 0
        for _ in range(60):
            found = folded.find(term, offset)
            if found < 0:
                break
            start = max(0, min(len(text) - limit, found - limit // 3))
            positions.add(start)
            offset = found + len(term)
    def score(start):
        passage = folded[start:start + limit]
        region_hits = sum(min(3, passage.count(term)) for term in regions)
        topic_hits = [passage.count(term) for term in topics]
        geographic_hits = [match.start() for term in regions for match in re.finditer(re.escape(term), passage)]
        nearby = sum(any(abs(match.start() - point) <= 200 for point in geographic_hits)
                     for term in focus for match in re.finditer(re.escape(term), passage))
        return (bool(region_hits), nearby, sum(bool(count) for count in topic_hits),
                region_hits, sum(min(3, count) for count in topic_hits), -start)
    start = max(positions, key=score)
    # No generated summary, concatenation or altered quoting enters evidence.
    return text[start:start + limit]
