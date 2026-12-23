"""Read originals from the authorized city's published research delivery only."""
import base64
import hashlib
import io
import json
import zipfile
from urllib.parse import urlsplit

from .source_article import source_publication_date
from .city_fact_passages import evidence_id, keep_groups, report_passages
from .topic_reports import TopicReportError
from .technical_listings import technical_listings
from .topic_research import overlaps_excluded, select_source_paragraphs
from report_service.providers import validate_https_url
from report_service.full_contract import canonical_url, classify_source_type

CITY_PACK = 'city-pack-v1'
MAX_ZIP = 30_000_000
MAX_EVIDENCE = 15_000_000
# These labels are emitted for original bodies by the report service. This
# allowlist is applied only to the checksum-verified, authorized city delivery;
# search snippets and unknown retrieval labels remain ineligible for facts.
ORIGINAL_RETRIEVALS = frozenset((
    'exa_fulltext', 'fetched', 'openai_discovery_original',
    'reviewed_public_original', 'official_original',
))


def _city_key(value):
    return value.strip().removesuffix('市') if isinstance(value,str) else ''


def _bound_edition(document, project, binding):
    """Reject upgrades, downgrades and a matching city with a different edition."""
    from report_service.city_pack_store import region_key
    version, package_id = document.get('edition'), document.get('packageId')
    try:
        matches = (document.get('version') == CITY_PACK
                   and type(version) is int and version > 0
                   and type(binding.get('cityPackVersion')) is int
                   and version == binding['cityPackVersion']
                   and isinstance(package_id, str) and bool(package_id.strip())
                   and package_id == binding.get('cityPackId')
                   and region_key(document.get('province'), document.get('city'))
                   == region_key(project.get('province'), project.get('city')))
    except ValueError:
        matches = False
    if not matches:
        raise TopicReportError('city_package_mismatch', '城市包与当前工作区的地区或发布版本不一致，请刷新后重试。')


def _verified_quotes(document):
    """Validate the original bodies and offsets, never trust generated fact prose."""
    invalid = TopicReportError('city_package_invalid', '城市包原文或事实引证校验失败，请核对发布版本。')
    stages, facts = document.get('stages'), document.get('facts')
    if not isinstance(stages, dict) or set(stages) != {'public_originals'}:
        raise invalid
    stage = stages['public_originals']
    rows = stage.get('evidence') if isinstance(stage, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(facts, list) or not facts:
        raise invalid
    texts, preferred = {}, {}
    for row in rows:
        if not isinstance(row, dict):
            raise invalid
        text, key = row.get('excerpt'), row.get('id')
        try:
            validate_https_url(row.get('url'))
        except (ValueError, TypeError):
            raise invalid from None
        if (not isinstance(text, str) or not 20 <= len(text) <= 120000 or not text.strip()
                or not isinstance(row.get('retrieval'), str) or row['retrieval'] not in ORIGINAL_RETRIEVALS
                or key != hashlib.sha256(text.encode()).hexdigest() or key in texts):
            raise invalid
        ranges = row.get('excludedRanges', [])
        if not isinstance(ranges, list) or any(
                not isinstance(span, list) or len(span) != 2
                or not all(type(offset) is int for offset in span)
                or not 0 <= span[0] < span[1] <= len(text) for span in ranges):
            raise invalid
        conflicts = row.get('conflictRanges', [])
        if (not isinstance(conflicts, list) or any(
                not isinstance(span, list) or not all(type(n) is int for n in span)
                or span not in ranges for span in conflicts)):
            raise invalid
        texts[key] = text
    for fact in facts:
        if (not isinstance(fact, dict) or fact.get('status') != 'verified'
                or not isinstance(fact.get('evidence'), list) or not fact['evidence']):
            raise invalid
        for ref in fact['evidence']:
            if not isinstance(ref, dict):
                raise invalid
            key, quote, start, end = (ref.get(k) for k in ('doc_id', 'quote', 'start', 'end'))
            if (not isinstance(key, str) or key not in texts or not isinstance(quote, str) or not quote.strip()
                    or type(start) is not int or type(end) is not int
                    or not 0 <= start < end <= len(texts[key]) or texts[key][start:end] != quote):
                raise invalid
            preferred.setdefault(key, set()).add(quote)
    return preferred


def inherit_exclusions(base, extra):
    """An alternate URL for the same original cannot restore rejected facts."""
    exclusions = base.get('_city_excluded_ranges')
    if not exclusions or not extra or not extra.get('evidence'):
        return extra
    sources = dict(extra.get('sources') or {})
    restricted = {}
    for sid, source in sources.items():
        spans = exclusions.get(source.get('fulltext_sha256'))
        if spans:
            restricted[sid] = spans
            sources[sid] = dict(source, excludedRanges=spans)
    if not restricted:
        return extra
    kept = []
    for row in extra['evidence']:
        sid = row.get('source_id')
        if sid in restricted:
            text, quote = sources[sid].get('fulltext'), row.get('quote')
            if (not isinstance(text, str) or not isinstance(quote, str) or quote not in text
                    or overlaps_excluded(text, quote, restricted[sid])):
                continue
        kept.append(row)
    used = {row.get('source_id') for row in kept}
    return dict(extra, evidence=kept, sources={k:v for k,v in sources.items() if k in used})


def package_research(document, city, topic, request_id, *, mode='draft', allow_supplement=False):
    if (not isinstance(document, dict) or not _city_key(city)
            or _city_key(document.get('city')) != _city_key(city)
            or document.get('synthetic') is not False):
        raise TopicReportError('city_package_mismatch', '城市研究材料与当前工作区不一致，请联系管理员核对发布版本。')
    result = {'city':city, 'topic':topic, 'status':'pending', 'sources':{},
              'evidence':[], 'errors':[], 'queries':[], 'automatic_research':False,
              'public_research':{'status':'city_package', 'requestId':request_id,
                                 'retrieval':'archive', 'network_requested':False}}
    modern = document.get('version') == CITY_PACK
    preferred = _verified_quotes(document) if modern else {}
    report_facts = {}
    if modern and mode in ('draft', 'full'):
        for fact in document['facts']:
            keys = {ref['doc_id'] for ref in fact['evidence']}
            if len(keys) == 1:
                report_facts.setdefault(keys.pop(), []).append(fact)
    if modern and mode == 'full':
        # A listing records what was posted, never a fact or a source for a suggestion.
        result['technical_listings'] = technical_listings(document, city, topic)
    if modern:
        result['_city_excluded_ranges'] = {
            row['id']: row['excludedRanges'] for row in document['stages']['public_originals']['evidence']
            if row.get('excludedRanges')}
        result['public_research'].update(version=CITY_PACK, edition=document['edition'],
                                         packageId=document['packageId'])
    city_label = _city_key(city)
    seen = set()
    for stage in (document.get('stages') or {}).values():
        if not isinstance(stage, dict):
            continue
        for row in stage.get('evidence') or []:
            if not isinstance(row, dict):
                continue
            text, url = row.get('excerpt'), row.get('url')
            if (not isinstance(text, str) or not 20 <= len(text) <= 120000
                    or row.get('retrieval') not in ORIGINAL_RETRIEVALS):
                continue
            try:
                validate_https_url(url)
            except (TypeError, ValueError):
                continue
            if url in seen:
                continue
            quotes = preferred.get(row['id'], ()) if modern else ()
            options = dict(preferred_quotes=quotes, excluded_ranges=row.get('excludedRanges', []),
                           source_title=row.get('title', '')) if modern else {}
            paragraphs = select_source_paragraphs(text, topic, limit=4, mode=mode, **options)
            if report_facts and row['id'] in report_facts:
                paragraphs = report_passages(row, report_facts[row['id']], document.get('province'),
                                             city, topic, paragraphs, limit=4)
            if not paragraphs:
                continue
            sid = 'source_'+hashlib.sha256((canonical_url(url)+'\0'+text).encode()).hexdigest()[:20]
            # The same archived body can arrive with different queries or fragments.
            # Keep its first URL so existing quotes still match the stored original.
            if sid in result['sources']:
                continue
            host=urlsplit(url).hostname or ''
            kind=classify_source_type(host)
            if any(host==domain or host.endswith('.'+domain) for domain in
                   ('hubeidaily.net','cnhubei.com','people.com.cn','xinhuanet.com','gmw.cn','chinanews.com')):
                kind='media'
            meta = {'url':url, 'title':row.get('title',''), 'published_at':source_publication_date(text, row.get('published_at') or row.get('published')),
                    'retrieved_at':row.get('retrieved_at',''), 'retrieval':'fetched',
                    'source_type':kind, 'city_package_original':True,
                    'source_scope':'city_related' if city_label in text else 'industry_background',
                    'publisher_id':urlsplit(url).hostname, 'status':'source', 'archived':True,
                    'origin_id':sid, 'city':city, 'requestId':request_id}
            result['sources'][sid] = dict(meta, id=sid, fulltext=text,
                fulltext_sha256=hashlib.sha256(text.encode()).hexdigest())
            if modern:
                result['sources'][sid]['excludedRanges'] = row.get('excludedRanges', [])
            for paragraph in paragraphs:
                quote = paragraph['quote']
                if modern:
                    if quote not in text:
                        continue
                    paragraph['city_fact_match'] = any(q in quote for q in quotes)
                eid = evidence_id(url, quote)
                result['evidence'].append(dict(meta, **paragraph, id=eid, source_id=sid, excerpt=quote))
            seen.add(url)
    # Rank the complete package before applying the budget. Early economy
    # chapters must not crowd out the actual supply-chain research later on.
    result['evidence'].sort(key=lambda row: (
        not row.get('city_record'),
        row['source_type'] not in ('government','disclosure','company','research'),
        not row.get('city_fact_match'), -row.get('relevance_score',0), row['id']))
    if report_facts:
        result['evidence'] = keep_groups(result['evidence'], 48)
    else:
        result['evidence'] = result['evidence'][:96 if mode == 'chain' else 48]
    used={row['source_id'] for row in result['evidence']}
    result['sources']={sid:row for sid,row in result['sources'].items() if sid in used}
    if not result['evidence']:
        if modern and (mode == 'chain' or allow_supplement):
            # Only a valid, bound edition can request a public supplement.
            result['public_research']['direction_matched'] = False
            return result
        raise TopicReportError('city_topic_evidence_missing', '当前城市材料包中未找到该方向的可引用原文，请在管理端补充对应原始来源。')
    return result


def load_city_document(context, state):
    """State is the server-authenticated scoped snapshot, never browser input."""
    projects = state.get('PROJECTS') or {}
    request_id = context['reportRequestId']
    root = projects.get(context['workspaceId'])
    binding = root.get('baseReportVersion') if isinstance(root, dict) else None
    bound = isinstance(binding, dict) and ('cityPackId' in binding or 'cityPackVersion' in binding)
    keys = (context['workspaceId'],) if bound else (context['projectKey'],context['workspaceId'])
    project = next((projects.get(key) for key in keys
        if isinstance(projects.get(key),dict) and projects[key].get('reportRequestId') == request_id
        and _city_key(projects[key].get('city')) == _city_key(context['city'])
        and isinstance(projects[key].get('baseReportVersion'),dict)
        and projects[key]['baseReportVersion'].get('requestId') == request_id), None)
    if not request_id or not project:
        raise TopicReportError('city_package_missing', '当前城市尚未绑定已发布研究材料包，请在管理端发布后重试。')
    delivery = next((row for row in project.get('reportFiles',[]) if isinstance(row,dict)
                     and row.get('kind') == 'research'), None)
    if not delivery or not isinstance(delivery.get('b64'),str) or len(delivery['b64']) > MAX_ZIP*4//3+4:
        raise TopicReportError('city_package_missing', '当前城市完整研究附件缺失，请在管理端重新发布材料包。')
    try:
        payload = base64.b64decode(delivery['b64'],validate=True)
        if len(payload) > MAX_ZIP or hashlib.sha256(payload).hexdigest() != delivery.get('sha256'):
            raise ValueError('delivery checksum')
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            entries = [entry for entry in archive.infolist() if entry.filename == 'evidence.json']
            if len(entries) != 1 or entries[0].file_size > MAX_EVIDENCE:
                raise ValueError('evidence size')
            document = json.loads(archive.read(entries[0]))
    except (ValueError, KeyError, OSError, zipfile.BadZipFile, RuntimeError):
        raise TopicReportError('city_package_invalid', '当前城市研究附件校验失败，请联系管理员核对材料包。') from None
    if (not isinstance(document, dict) or document.get('synthetic') is not False
            or _city_key(document.get('city')) != _city_key(context['city'])):
        raise TopicReportError('city_package_mismatch', '城市研究材料与当前工作区不一致。')
    if bound or document.get('version') == CITY_PACK:
        if not bound or project is not root:
            raise TopicReportError('city_package_mismatch', '城市包未绑定到当前工作区。')
        _bound_edition(document, root, binding)
        _verified_quotes(document)
    return document


def load_city_package(context, state):
    document = load_city_document(context, state)
    return package_research(document, context['city'], context['topic'], context['reportRequestId'],
                            mode=context.get('_researchMode','draft'),
                            allow_supplement=context.get('_allowPublicSupplement') is True)
