"""Original report download with explicit storage dependencies."""
import json

def report_file(self,use_database,read,file_path):
    import base64, urllib.parse
    qs = urllib.parse.parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '', keep_blank_values=True)
    city = (qs.get('city') or [''])[0]
    kind = (qs.get('kind') or ['full'])[0]
    request_id = (qs.get('requestId') or [''])[0]
    project_key = (qs.get('projectKey') or [''])[0]
    def error(status, message):
        body = json.dumps({'ok': False, 'error': message}, ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.cors(); self.end_headers(); self.wfile.write(body)
    if kind not in {'full', 'short', 'research'}:
        return error(400, '不支持的报告文件类型')
    if any(name in qs and (len(qs[name]) != 1 or not qs[name][0].strip())
           for name in ('city', 'requestId', 'projectKey', 'kind')):
        return error(400, '报告下载参数无效')
    try:
        if use_database:
            stored = read()
            if stored is None:
                raise OSError('storage unavailable')
            store = json.loads(stored)
        else:
            with open(file_path, encoding='utf-8') as f2:
                store = json.loads(f2.read())
        if not isinstance(store, dict):
            raise ValueError('invalid storage')
    except Exception:
        return error(503, '报告存储暂不可用，请稍后重试')
    # The server has already restricted this view to authorized projects.
    # Even for an admin, never let an old city-only link choose another park.
    files = None
    requests = [r for r in (store.get('REPORT_REQUESTS') or []) if isinstance(r, dict)]
    def owner(row):
        return row.get('projectKey') or row.get('targetWorkspaceKey')

    if request_id:
        from .city_workspaces import _region_text
        selected = [r for r in requests if r.get('id') == request_id]
        # Published links use the root's label, while the original request
        # can carry a city suffix. Only an exact, unique ID can bridge them.
        if (len(selected) != 1 or not city or not isinstance(selected[0].get('city'), str)
                or _region_text(selected[0]['city'], '市') != _region_text(city, '市')
                or (project_key and owner(selected[0]) != project_key)):
            return error(404, '未找到该报告申请')
        if selected[0].get('status') != 'done':
            return error(409, '该报告申请尚未完成')
        files = selected[0].get('files')
    else:
        done = [r for r in requests if r.get('city') == city and r.get('files')
                and r.get('status', 'done') == 'done' and (not project_key or owner(r) == project_key)]
        projects = {key: pv for key, pv in (store.get('PROJECTS') or {}).items()
                    if isinstance(pv, dict) and pv.get('city') == city and pv.get('reportFiles')
                    and (not project_key or key == project_key)}
        if not project_key:
            roots = {owner(row) for row in done} | set(projects)
            for label, record in (store.get('CITY_WORKSPACES') or {}).items():
                if isinstance(record, dict) and label.removesuffix('市') == city.removesuffix('市'):
                    roots.add(record.get('projectKey'))
            for key, record in (store.get('ORG_WORKSPACES') or {}).items():
                if isinstance(record, dict) and record.get('city', '').removesuffix('市') == city.removesuffix('市'):
                    roots.add(key)
            if len(roots) > 1:
                return error(409, '该地区有多个报告归属，请从对应园区选择具体报告')
        if done:
            files = done[-1]['files']
        elif projects:
            files = next(iter(projects.values()))['reportFiles']
    meta = next((m for m in (files or []) if isinstance(m, dict) and m.get('kind') == kind), None)
    legacy_research = False
    if not meta and kind == 'research' and files:
        # The old full Word already contains every research chapter. Package
        # its original bytes on demand; never alter a saved file or receipt.
        meta = next((m for m in files if m.get('kind') == 'full'), None)
        legacy_research = meta is not None
    if not meta or not meta.get('b64'):
        msg = json.dumps({'ok': False, 'error': '未找到该城市原始报告文件'}).encode()
        self.send_response(404); self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(msg)))
        self.cors(); self.end_headers(); self.wfile.write(msg); return
    try:
        blob = base64.b64decode(''.join(meta['b64'].split()), validate=True)
        if not blob:
            raise ValueError('empty artifact')
    except Exception:
        return error(503, '报告文件校验失败，请稍后重试')
    fname = meta.get('name') or (city + '_报告.docx')
    if legacy_research:
        from io import BytesIO
        from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
        package = BytesIO()
        with ZipFile(package, 'w') as archive:
            info = ZipInfo('original_full_report.docx', (1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, blob)
        blob = package.getvalue()
        fname = city + '_完整研究附件_原始报告.zip'
    fname_enc = urllib.parse.quote(fname)
    self.send_response(200)
    self.send_header('Content-Type', 'application/zip' if kind == 'research' else
                     'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    self.send_header('Content-Disposition',
                     "attachment; filename*=UTF-8''" + fname_enc)
    self.send_header('Content-Length', str(len(blob)))
    self.cors(); self.end_headers(); self.wfile.write(blob)
    return
