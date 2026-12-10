"""Choose one bounded, unchanged original passage relevant to the lookup."""
import re


def evidence_excerpt(text, query, place, limit):
    if not isinstance(text, str):
        return ''
    if len(text) <= limit:
        return text
    # Place is server-owned request geography, never inferred from a source.
    region = re.split(r'省|自治区|特别行政区', place)[-1]
    subdivisions = re.findall(r'[^市区县]+[市区县]', region)
    specific = subdivisions[-1] if subdivisions else region
    regions = [specific.casefold()]
    if len(specific) >= 3 and specific[-1:] in '市区县':
        regions.append(specific[:-1].casefold())
    regions = [value for value in regions if len(value) >= 2]
    topics = list(dict.fromkeys(value.casefold() for value in re.findall(r'[\w\u4e00-\u9fff]+', query.replace(place, ' '))
                                if len(value) >= 2))[:20]
    folded = text.casefold()
    # Case folding can change Unicode length. Keep offsets exact in that case.
    if len(folded) != len(text):
        return text[:limit]
    positions = {0}
    for term in regions + topics:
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
        return (bool(region_hits), sum(bool(count) for count in topic_hits),
                region_hits, sum(min(3, count) for count in topic_hits), -start)
    start = max(positions, key=score)
    # No generated summary, concatenation or altered quoting enters evidence.
    return text[start:start + limit]
