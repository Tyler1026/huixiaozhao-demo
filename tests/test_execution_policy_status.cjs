const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, '../frontend/ops/script-03-sections', name), 'utf8');

function row(status = 'paused', version = 3) {
  return {id: 'rrpolicy', city: '离线市', province: '离线省', ts: 1, engine: 'full-v1', engineReportId: 'job', status,
    executionPolicy: {policy_version: 'standard-live-v1', version, state: status,
      pause_reason: 'quality_repeated', usage: {attempts_total: 2, retries: 1, work_seconds: 70}}};
}
function harness(rows = [row()]) {
  const intervals = [], calls = [], toasts = [], inputs = {'#rrCity': {value: '离线市'}, '#rrProv': {value: '离线省'}};
  const c = {AUTH: {user: 'fixture-admin', scope: 'admin'}, Date, Math, Promise, URL, window: {}, setTimeout, clearTimeout,
    setInterval: (fn, delay) => intervals.push({fn, delay}),
    localStorage: {getItem: () => null, setItem() {}}, render() {}, toast: value => toasts.push(value),
    $: key => inputs[key], fetch: async (url, options) => {calls.push({url, options}); return {ok: true, json: async () => ({ok:true,version:'fixture',changed:false,requests:rows,resetGen:null})};}};
  Object.assign(c,{_authEpoch:1,RESET_GEN:null,opsTab:'reports',_opsDataReady:true,_opsSyncVersion:'fixture',document:{hidden:false,addEventListener(){}},addEventListener(){},renderOpsV2(){}});c.window=c;
  vm.createContext(c); vm.runInContext(read('03.js') + '\n' + read('05.js'), c);
  c.REPORT_REQUESTS = JSON.parse(JSON.stringify(rows));
  c._authJson=url=>c.fetch(url,{}).then(r=>r.json());c.setTimeout=()=>1;c.clearTimeout=()=>{};
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/ops/sync-poll.js'),'utf8'),c);
  return {c,calls,toasts,poll:()=>c.opsSyncPoll(true)};
}

test('paused and pause requested remain static and do not promise automatic retry or money cap', () => {
  for (const status of ['paused', 'pause_requested']) {
    const {c} = harness([row(status)]);
    const html = c.rrPanel();
    assert.match(html, status === 'paused' ? /已暂停·等待管理员继续/ : /正在暂停·当前步骤收尾/);
    assert.match(html, /累计启动 2 次，自动重试 1 次/);
    assert.match(html, /费用需另行核对/);
    assert.doesNotMatch(c.rrProgress(row(status)), /ops-live-dot|animation|自动重试中/);
    assert.match(html, /cancelReportRequest/);
    assert.doesNotMatch(html, /downloadReqFile|pushReportToRag/);
  }
});

test('paused report exposes its safe failure summary and escapes diagnostic labels', () => {
  const value=row();value.lastDiagnostic={stage:'chain',part:'补链强链方向<script>',code:'upstream',issues:['other_provider'],operation:'chat',http_status:502};
  const {c}=harness([value]);const html=c.rrPanel();
  assert.match(html,/最近失败：chain \/ 补链强链方向&lt;script&gt;/);
  assert.match(html,/上游状态 HTTP 502/);
  assert.match(html,/操作 chat/);
  assert.doesNotMatch(html,/<script>/);
});

test('search payment failure identifies the service needing account action', () => {
  const value=row();value.lastDiagnostic={code:'configuration',operation:'search',http_status:402};
  const {c}=harness([value]);assert.match(c.rrPanel(),/检索服务额度或付费状态需处理，恢复后再接续/);
});
test('running report exposes historical retry details without pausing or leaking unknown reasons', () => {
  const value=row('running');value.lastDiagnostic={stage:'economy',part:'财政与投资',code:'quality',issues:['citation_reference'],citation_initial_reason:'citation_out_of_range',citation_reason:'citation_repair_prose_changed'};
  const {c}=harness([value]);const html=c.rrProgress(value);
  assert.match(html,/上次重试诊断（历史记录）/);assert.match(html,/来源编号超出本次列表/);
  assert.match(html,/引用修正改变了正文，已拒绝保存/);
  value.lastDiagnostic.citation_reason='SECRET';value.lastDiagnostic.citation_initial_reason='SECRET';
  assert.doesNotMatch(c.rrProgress(value),/SECRET/);
});
test('stale policy snapshots cannot restart held work; newer explicit continue can', () => {
  for (const status of ['paused', 'pause_requested']) {
    const {c} = harness([row(status)]);
    for (const changed of [row('running', 2), row('running', 3), {...row('running', 4), engineReportId: 'wrong'}]) {
      assert.equal(c._rrMergeRequests([changed]), false);
      assert.equal(c.REPORT_REQUESTS[0].status, status);
    }
    assert.equal(c._rrMergeRequests([row('running', 4)]), true);
    assert.equal(c.REPORT_REQUESTS[0].status, 'running');
  }
});
test('terminal completion and cancellation cannot regress to held or running states', () => {
  for (const status of ['done', 'cancelled']) {
    const {c} = harness([row(status)]);
    for (const next of ['running', 'paused', 'pause_requested']) {
      c._rrMergeRequests([row(next, 99)]); assert.equal(c.REPORT_REQUESTS[0].status, status);
    }
  }
});
test('polling paused work only reads state and duplicate same city submission does not POST', async () => {
  const {c, calls, toasts, poll} = harness();
  c.submitReportRequest();
  assert.match(toasts[0], /已有进行中的申请/);
  await poll();
  assert.equal(calls.length, 1);
  assert.ok(calls[0].url.startsWith('/api/admin/sync-status'));
  assert.notEqual(calls[0].options.method, 'POST');
});
test('unsafe audit text and numeric poison are never rendered as policy detail', () => {
  const value = row();
  Object.assign(value.executionPolicy, {pause_reason: '<script>secret</script>', reason: 'secret', actor: 'secret'});
  value.executionPolicy.usage = {attempts_total: Infinity, retries: true, work_seconds: -1};
  const {c} = harness([value]);
  assert.doesNotMatch(c.rrPanel(), /secret|Infinity|NaN|累计启动|累计工作/);
});
test('attention filter includes paused but active filter does not', () => {
  const {c} = harness();
  assert.match(c.rrPanel({status: 'attention'}), /rrpolicy/);
  assert.doesNotMatch(c.rrPanel({status: 'active'}), /rrpolicy/);
});

test('only a current native draft exposes missing-chapter repair', () => {
  const {c}=harness([row('draft_ready')]);let modal;
  c.openModal=(...args)=>{modal=args;};
  assert.match(c.rrPanel(),/补全未完成章节/);
  assert.doesNotMatch(c.rrPanel(),/downloadReqFile|pushReportToRag/);
  c.openReportRepair('rrpolicy',2);assert.equal(modal,undefined);
  c.openReportRepair('rrpolicy',3);assert.match(modal[1],/rrRepairSources/);
  for(const status of ['running','done','cancelled'])assert.doesNotMatch(harness([row(status)]).c.rrPanel(),/openReportRepair/);
});

test('repair validates originals and sends the exact task version; failed acknowledgment keeps input open', async () => {
  const {c,calls}=harness([row('draft_ready')]);let closed=0;
  const input={value:''},button={textContent:'补证并继续生成',disabled:false};
  c.$=()=>input;c.closeModal=()=>closed++;
  for(const value of ['', 'https://example.com/doc', 'https://www.huzhou.gov.cn/',
      'https://user:pass@www.huzhou.gov.cn/doc', 'https://www.huzhou.gov.cn.evil.test/doc']){
    input.value=value;await c.submitReportRepair('rrpolicy',3,button);
  }
  assert.equal(calls.length,0);
  input.value='https://www.huzhou.gov.cn/doc\nhttps://www.huzhou.gov.cn/doc';
  c.fetch=async(url,options)=>{calls.push({url,options});return {ok:false,json:async()=>({ok:false,message:'changed'})};};
  await c.submitReportRepair('rrpolicy',3,button);
  assert.equal(closed,0);assert.equal(button.disabled,false);
  assert.equal(calls[0].url,'/api/report-repair');
  assert.deepEqual(JSON.parse(calls[0].options.body),{requestId:'rrpolicy',version:3,extraAttempt:false,unverified:false,sources:['https://www.huzhou.gov.cn/doc']});
  c.fetch=async()=>({ok:true,json:async()=>({ok:true,id:'rrpolicy',status:'queued'})});
  await c.submitReportRepair('rrpolicy',3,button);assert.equal(closed,1);
});

test('saved draft is visibly previewed and downloaded through a real prepared link', async () => {
  const {c}=harness([row()]);let modal,revoked=[];
  c.Blob=Blob;c.URL=class extends URL {};
  c.URL.createObjectURL=()=> 'blob:https://app.example/offline';
  c.URL.revokeObjectURL=value=>revoked.push(value);
  c.openModal=(...args)=>modal=args;
  c.fetch=async()=>({ok:true,json:async()=>({ok:true,id:'rrpolicy',text:'# 草稿\n<script>do not execute</script>'})});
  const button={textContent:'下载研判草稿'};
  await c.reportControl('rrpolicy',3,'draft',button);
  assert.match(modal[1],/&lt;script&gt;do not execute&lt;\/script&gt;/);
  assert.doesNotMatch(modal[1],/<script>/);
  assert.match(modal[2],/href="blob:https:\/\/app.example\/offline"/);
  assert.match(modal[2],/download="rrpolicy-招商研判草稿.md"/);
  assert.equal(button.disabled,false);assert.deepEqual(revoked,[]);
  modal[3]();assert.deepEqual(revoked,['blob:https://app.example/offline']);
});

test('closing a modal releases its prepared artifact without affecting other layers', () => {
  const {c}=harness();const layers=[];let released=0;
  c.document.createElement=()=>({remove(){layers.splice(layers.indexOf(this),1);}});
  c.document.body={appendChild:value=>layers.push(value)};
  c.document.querySelectorAll=()=>layers;
  vm.runInContext(read('07.js').split('var NAV=')[0],c);
  c.openModal('ordinary','body');c.openModal('draft','body','footer',()=>released++);
  c.closeModal();assert.equal(released,1);assert.equal(layers.length,1);
  c.closeModal();assert.equal(released,1);assert.equal(layers.length,0);
});
