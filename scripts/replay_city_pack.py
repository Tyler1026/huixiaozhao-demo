"""Offline regression against previously captured chain search JSON, never a live blind test."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from report_service.city_collect import merge_documents
from report_service.city_facts import extract, review
from report_service.evidence_excerpt import evidence_excerpt
from report_service.providers import MAX_EVIDENCE_CHARS


def replay(folder):
    fixture = json.loads((ROOT/'tests/fixtures/chain_document_1225505188.json').read_text())
    docs, old, bodies = [], [], []
    originals = fixture['excerpts']
    for file in sorted(folder.glob('*/raw-*.json')):
        row = json.loads(file.read_text())
        for hit in row['response'].get('results', []):
            text = hit.get('text')
            if not text:
                continue
            digest = sha256(text.encode()).hexdigest()
            bodies.append(digest)
            if hit['url'].split('?')[0] != fixture['url']:
                continue
            docs.append(dict(id=digest, text=text, title=fixture['header'], url=fixture['url'],
                             hits=[{'query':row['query']}], retrieval='fetched'))
            excerpt = evidence_excerpt(text, row['query'], '浙江省湖州市', MAX_EVIDENCE_CHARS)
            old.append([k for k, v in originals.items() if v in excerpt])
    if not docs:
        raise ValueError('没有找到指定回归原件')
    docs = merge_documents(docs)
    recovered, verified = [], []
    for doc in docs:
        pages = []
        def fixture_model(system, prompt):
            data = json.loads(prompt)
            if 'facts' in data:
                return json.dumps({'reviews':[dict(id=f['id'],verdict='supported') for f in data['facts']]})
            snippets = data['documents'][0]['passages']
            pages.extend(k for k, q in originals.items() if any(q in s for s in snippets))
            return json.dumps({'facts':[dict(
                topic='存量企业', kind='event', subject='湖州东尼半导体科技有限公司',
                predicate='小批量交付', value=value, location='湖州', period='',
                evidence=[dict(doc_id=doc['id'],quote=originals['9'])])
                for value in ('8英寸导电型碳化硅衬底','12英寸导电型碳化硅衬底','半绝缘型碳化硅衬底')]})
        candidates = extract([doc], '浙江省', '湖州市', fixture_model)
        records = review(candidates, [doc], '浙江省', '湖州市', fixture_model)
        recovered.append(pages)
        selected = [f for f in records if f['status']=='verified']
        if (set(pages) != set(originals) or len(selected) != 1
                or selected[0].get('specification') != '8英寸'
                or selected[0]['value'] != '8英寸导电型碳化硅衬底'
                or selected[0]['location_basis'] != 'name_only'
                or selected[0].get('batch') != 'small'
                or len(selected[0]['evidence']) != 3):
            raise AssertionError('指定原件的事实关联或反例回归失败')
        verified.append({'value':selected[0]['value'],'evidenceCount':len(selected[0]['evidence']),
                         'scope':selected[0]['location_basis'], 'batch':selected[0]['batch']})
    return dict(test='offline capture replay, predetermined candidates and permissive review double',
                rawRecords=len(bodies), distinctBodies=len(set(bodies)), filingHits=len(old),
                uniqueFilings=len(docs), oldExcerptPages=old, collectedPages=recovered, verified=verified)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    print(json.dumps(replay(parser.parse_args().folder),ensure_ascii=False,indent=2))
