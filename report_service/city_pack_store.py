"""Public-only research jobs. The website sync document never owns unfinished jobs."""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS city_packs (
    id TEXT PRIMARY KEY, region TEXT NOT NULL, version INTEGER NOT NULL,
    status TEXT NOT NULL, summary TEXT NOT NULL, checkpoint TEXT NOT NULL,
    updated_at BIGINT NOT NULL, lease TEXT, until_ms BIGINT NOT NULL DEFAULT 0,
    UNIQUE(region, version)
);
CREATE TABLE IF NOT EXISTS city_originals (
    digest TEXT PRIMARY KEY, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS city_packs_status ON city_packs(status, until_ms);
"""
LEASE_MS = 180_000


class PackError(ValueError):
    pass


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def region_key(province, city):
    def clean(value, suffixes):
        if not isinstance(value, str):
            raise PackError('请填写省份和城市')
        value = unicodedata.normalize('NFKC', value.strip())
        if not re.fullmatch(r'[\u3400-\u9fff·]{2,32}', value):
            raise PackError('请使用完整的中文省份和城市名称')
        for suffix in suffixes:
            if value.endswith(suffix) and len(value) > len(suffix) + 1:
                return value[:-len(suffix)]
        return value
    return clean(province, ('壮族自治区', '维吾尔自治区', '回族自治区', '自治区', '省', '市')) + '/' + clean(city, ('市',))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class CityPackStore:
    """One fenced writer per package. SQL is shared by FullStore and PostgresFullStore."""

    def __init__(self, store, clock=time.time):
        self.store = store
        self.clock = clock
        with store.db() as db:
            db.executescript(SCHEMA)

    def now(self):
        return int(self.clock() * 1000)

    def list(self):
        with self.store.db() as db:
            return [json.loads(row['summary']) for row in db.execute(
                'SELECT summary FROM city_packs ORDER BY updated_at DESC, version DESC')]

    def create(self, province, city):
        region = region_key(province, city)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            last = db.execute('SELECT version,status,summary FROM city_packs WHERE region=? ORDER BY version DESC LIMIT 1',
                              (region,)).fetchone()
            if last and last['status'] not in ('failed', 'ready'):
                return json.loads(last['summary'])
            previous = db.execute("SELECT id FROM city_packs WHERE region=? AND status='ready' ORDER BY version DESC LIMIT 1",
                                  (region,)).fetchone()
            now = self.now()
            info = dict(id=uuid.uuid4().hex, province=province.strip(), city=city.strip(),
                        version=last['version'] + 1 if last else 1, status='queued', createdAt=now,
                        updatedAt=now, progress='等待公开资料采集', error='',
                        stats=dict(documents=0, verified=0, pending=0, conflict=0, queries=0, reused=0))
            data = dict(previous=previous['id'] if previous else None, documents=[], facts=[], errors=[],
                        metrics={}, attempts=0, step='plan')
            db.execute('INSERT INTO city_packs(id,region,version,status,summary,checkpoint,updated_at) VALUES(?,?,?,?,?,?,?)',
                       (info['id'], region, info['version'], info['status'], encode(info), encode(data), now))
            return info

    def read(self, uid):
        if not isinstance(uid, str) or not re.fullmatch(r'[0-9a-f]{32}', uid):
            raise PackError('城市包编号无效')
        with self.store.db() as db:
            row = db.execute('SELECT summary, checkpoint FROM city_packs WHERE id=?', (uid,)).fetchone()
            if not row:
                raise PackError('城市包不存在')
            return json.loads(row['summary']), json.loads(row['checkpoint'])

    def restore(self, documents):
        docs = []
        if not documents:
            return docs
        with self.store.db() as db:
            keys = [doc['id'] for doc in documents]
            placeholders = ','.join('?' for _ in keys)
            bodies = {row['digest']:row['body'] for row in db.execute(
                'SELECT digest,body FROM city_originals WHERE digest IN (' + placeholders + ')', keys)}
            for doc in documents:
                text = bodies.get(doc['id'])
                if not text or digest(text) != doc['id']:
                    raise PackError('资料原文缺失或校验不符')
                docs.append(dict(doc, text=text))
        return docs

    def retry(self, uid):
        self.read(uid)
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM city_packs WHERE id=?', (uid,)).fetchone()
            if row['status'] != 'failed' or db.execute(
                    'SELECT 1 FROM city_packs WHERE region=? AND version>?', (row['region'], row['version'])).fetchone():
                raise PackError('只能重试该城市最新的失败任务')
            info, data = json.loads(row['summary']), json.loads(row['checkpoint'])
            info.update(status='queued', updatedAt=self.now(), error='', progress='等待从上次检查点继续')
            if data.pop('restartOnRetry', False):
                data.update(step='plan', facts=[], documents=[], errors=[])
                info['stats'].update(documents=0, verified=0, pending=0, conflict=0, reused=0, failedQueries=0)
            data['attempts'] = 0
            db.execute("UPDATE city_packs SET status='queued', summary=?,checkpoint=?,updated_at=?,until_ms=0 WHERE id=?",
                       (encode(info), encode(data), info['updatedAt'], uid))
            return info

    def claim(self):
        now = self.now()
        with self.store.db() as db:
            eligible = "status NOT IN ('ready','failed') AND until_ms<=?"
            if not db.execute('SELECT 1 FROM city_packs WHERE ' + eligible + ' LIMIT 1', (now,)).fetchone():
                return None
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM city_packs WHERE ' + eligible + ' ORDER BY updated_at,id LIMIT 1',
                             (now,)).fetchone()
            if not row:
                return None
            token = uuid.uuid4().hex
            db.execute('UPDATE city_packs SET lease=?,until_ms=? WHERE id=?', (token, now + LEASE_MS, row['id']))
            return token, json.loads(row['summary']), json.loads(row['checkpoint'])

    def renew(self, uid, token):
        now = self.now()
        with self.store.db() as db:
            db.execute('UPDATE city_packs SET until_ms=? WHERE id=? AND lease=? AND until_ms>?',
                       (now + LEASE_MS, uid, token, now))

    def save(self, token, info, data, delay=0):
        now = self.now()
        info['updatedAt'] = now
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM city_packs WHERE id=? AND lease=? AND until_ms>?',
                              (info['id'], token, now)).fetchone():
                raise PackError('城市包任务已由其他执行进程接管')
            refs = []
            for doc in data['documents']:
                if 'text' in doc:
                    if digest(doc['text']) != doc['id']:
                        raise PackError('原文校验不符')
                    db.execute('INSERT INTO city_originals(digest,body) VALUES(?,?) ON CONFLICT(digest) DO NOTHING',
                               (doc['id'], doc['text']))
                refs.append({k: v for k, v in doc.items() if k != 'text'})
            db.execute('UPDATE city_packs SET status=?, summary=?, checkpoint=?, updated_at=?, lease=NULL, until_ms=? WHERE id=?',
                       (info['status'], encode(info), encode(dict(data, documents=refs)), now, now+delay*1000, info['id']))
