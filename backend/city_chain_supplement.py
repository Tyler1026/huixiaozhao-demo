"""Supplement a mandatory city package without replacing its originals."""
import copy

from .chain_assessment import _DEICTIC, _aliases, _scope
from .topic_chain import chain_source_catalog


def passage_scope(quote, city, title=''):
    """An association for this passage, never proof of local activity."""
    aliases = _aliases(city)
    if (any(alias in quote for alias in aliases)
            or (_DEICTIC.search(quote) and isinstance(title, str)
                and any(alias in title for alias in aliases)
                and _scope(quote, {'title': title, 'quote': quote}, city)[0] == 'local')):
        return 'city_related'
    return 'industry_background'


def supplement_city_chain(base, extra, context):
    merged=copy.deepcopy(base)
    if any(extra.get(key)!=context.get(key) for key in ('city','topic')):
        merged['onlineSupplement']={'status':'scope_mismatch','added':0}
        return merged
    catalog=chain_source_catalog(extra,context,limit=96)
    existing={row['id'] for row in merged.get('evidence',[])}
    added=[]
    for row in extra.get('evidence',[]):
        if row.get('id') not in catalog or row['id'] in existing:
            continue
        sid=row['source_id'];source=extra['sources'][sid]
        previous=merged['sources'].get(sid)
        if previous and any(previous.get(key)!=source.get(key) for key in ('url','fulltext_sha256')):
            continue
        if len(merged['evidence'])>=192:
            break
        scope=catalog[row['id']]['source_scope']
        merged['sources'].setdefault(sid,copy.deepcopy(source))
        merged['evidence'].append(dict(copy.deepcopy(row),source_scope=scope))
        existing.add(row['id'])
        added.append(row['id'])
    # An internal selection hint only. Keep the original archive order and
    # require normal quote/hash validation again when building the catalogue.
    merged['_chain_supplement_ids']=added
    merged['queries']=list(dict.fromkeys(base.get('queries',[])+extra.get('queries',[])))
    merged['onlineSupplement']={'status':extra.get('status','unavailable'),'added':len(added),
                                'errors':copy.deepcopy(extra.get('errors',[]))}
    return merged
