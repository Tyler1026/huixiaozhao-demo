"""Legacy persistence boundary. Import has no database I/O."""
import os
import time
try:
    import psycopg2
    _PG_AVAIL=True
except ImportError:
    _PG_AVAIL=False

# HTML 与 server.py 同目录（云端部署打包在一起）
SYNC_PATH    = os.environ.get("SYNC_PATH", "/tmp/sync_data.json")
DATABASE_URL = os.environ.get("DATABASE_URL", "")

def _db_conn():
    return psycopg2.connect(DATABASE_URL)

def _init_db():
    if not (_PG_AVAIL and DATABASE_URL):
        print("[db] 未配置 DATABASE_URL，使用文件存储降级模式")
        return
    try:
        conn = _db_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sync_data (
                id INTEGER PRIMARY KEY DEFAULT 1,
                data TEXT NOT NULL DEFAULT '{}',
                updated_at TIMESTAMP DEFAULT NOW(),
                CHECK (id = 1)
            )
        """)
        # 【2026-09-18】写入前快照表：sync_data 是 id=1 单行原地覆盖，
        # 一次误写就永久丢数据（松江智库 238 条即因此丢失）。这里留一条后路。
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sync_history (
                ts BIGINT PRIMARY KEY,
                data TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)
        from .upload_originals import initialize
        initialize(cur)
        conn.commit(); cur.close(); conn.close()
        print("[db] PostgreSQL sync_data + sync_history 表就绪")
    except Exception as e:
        print(f"[db] 初始化失败: {e}")

def _db_get():
    try:
        conn = _db_conn(); cur = conn.cursor()
        cur.execute("SELECT data FROM sync_data WHERE id=1")
        row = cur.fetchone(); cur.close(); conn.close()
        return row[0] if row else '{}'
    except Exception as e:
        print(f"[db] 读取失败: {e}"); return None

SNAPSHOT_KEEP = 30   # 保留最近 N 份写入前快照

def _db_snapshot(cur, *, min_interval_seconds=0):
    """Copy the pre-write value inside PostgreSQL, without loading it again.

    Only background progress checkpoints may share a five-minute snapshot.
    Business writes always take their own pre-write recovery point.
    """
    try:
        stamp = int(time.time() * 1000)
        condition, values = '', [stamp]
        if min_interval_seconds:
            condition = ' AND NOT EXISTS (SELECT 1 FROM sync_history WHERE ts > %s)'
            values.append(stamp - int(min_interval_seconds * 1000))
        cur.execute("INSERT INTO sync_history(ts,data) SELECT "
                    "GREATEST(%s,COALESCE((SELECT max(ts) FROM sync_history),0)+1),data FROM sync_data "
                    "WHERE id=1 AND length(data)>=50" + condition +
                    " ON CONFLICT(ts) DO NOTHING", tuple(values))
        if cur.rowcount:
            cur.execute("DELETE FROM sync_history WHERE ts NOT IN "
                        "(SELECT ts FROM sync_history ORDER BY ts DESC LIMIT %s)", (SNAPSHOT_KEEP,))
        return True
    except Exception as e:
        print('[db] snapshot_failed', type(e).__name__, getattr(e, 'pgcode', None), flush=True)
        return False


def _db_checkpoint_snapshot(cur):
    return _db_snapshot(cur, min_interval_seconds=300)

def _db_set(data_str):
    conn = cur = None
    try:
        conn = _db_conn(); cur = conn.cursor()
        cur.execute('SELECT id FROM sync_data WHERE id=1 FOR UPDATE')
        if _db_snapshot(cur) is False:
            return False
        cur.execute(
            "INSERT INTO sync_data(id,data,updated_at) VALUES(1,%s,NOW()) "
            "ON CONFLICT(id) DO UPDATE SET data=EXCLUDED.data,updated_at=NOW()",
            (data_str,))
        from .sync_poll_index import maintain_optional
        maintain_optional(cur, data_str)
        conn.commit(); return True
    except Exception as e:
        print('[db] write_failed', type(e).__name__, getattr(e, 'pgcode', None), flush=True)
        return False
    finally:
        try:
            if cur:
                cur.close()
        finally:
            if conn:
                conn.close()

def _file_snapshot():
    """文件存储模式：写入前把旧 SYNC_PATH 复制为 .bak.<ts>，保留最近 SNAPSHOT_KEEP 份。"""
    try:
        if not os.path.exists(SYNC_PATH):
            return
        if os.path.getsize(SYNC_PATH) < 50:
            return
        import shutil, glob
        bak = '%s.bak.%d' % (SYNC_PATH, int(time.time() * 1000))
        shutil.copy2(SYNC_PATH, bak)
        olds = sorted(glob.glob(SYNC_PATH + '.bak.*'))
        for f in olds[:-SNAPSHOT_KEEP]:
            try:
                os.remove(f)
            except Exception:
                pass
    except Exception as e:
        print(f"[snap] 文件快照失败(不阻断写入): {e}")
