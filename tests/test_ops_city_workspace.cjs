'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const response = (status, data) => ({status, ok: status >= 200 && status < 300, json: async () => data});
const decode = value => String(value).replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
const inviteCodes = html => Array.from(html.matchAll(/<code class="ic-code">([^<]+)<\/code>/g), match => decode(match[1]));
const handlers = html => Array.from(html.matchAll(/\bonclick="([^"]*)"/g), match => decode(match[1]));
const flush = async () => {for (let i = 0; i < 30; i++) await Promise.resolve();};

// Load the same assembled scripts as the browser. The fixture supplies browser
// I/O only; the filters, renderers, auth gate and event handlers stay unmodified.
async function boot() {
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '../frontend/manifest.json'), 'utf8'));
  const html = manifest['ops.html'].parts.map(file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8')).join('');
  const nodes = {}, storage = new Map(), calls = [], intervals = [], timeouts = [], modals = [];
  const root = nodes.root = {innerHTML: '', style: {}};
  const bodyClasses = new Set();
  const append = {appendChild() {}, removeChild() {}};
  const body = {...append, classList: {add: value => bodyClasses.add(value), remove: value => bodyClasses.delete(value), contains: value => bodyClasses.has(value)}};
  const document = {
    activeElement: null,
    getElementById: id => nodes[id] || null,
    querySelector: selector => selector[0] === '#' ? nodes[selector.slice(1)] || null : null,
    querySelectorAll: () => [], addEventListener() {}, documentElement: {style: {}}, head: append, body,
    createElement: () => ({style: {}, classList: {add() {}, remove() {}}, appendChild() {}, setAttribute() {}}),
  };
  const ctx = {
    crypto: require('node:crypto').webcrypto, console: {log() {}, warn() {}}, Date, Math, Promise, JSON, AbortController, TextEncoder, TextDecoder, URL, Uint8Array, Blob,
    location: {origin: 'http://localhost', search: '', href: 'http://localhost/ops'}, navigator: {}, performance: {now: () => Date.now()},
    localStorage: {getItem: key => storage.get(key) || null, setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key)},
    document, setInterval(fn, ms) {intervals.push({fn, ms}); return intervals.length;},
    setTimeout(fn, ms) {timeouts.push({fn, ms}); return timeouts.length;}, clearTimeout() {}, addEventListener() {},
    fetch: async (url, options = {}) => {calls.push({url, options}); return response(401, {ok: false, error: 'not_authenticated', message: '请登录'});},
  };
  ctx.window = ctx; ctx.globalThis = ctx; vm.createContext(ctx);
  for (const match of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    if (!/\bsrc=/.test(match[1])) vm.runInContext(match[2], ctx, {filename: 'ops.html'});
  }
  for (let i = 0; i < 40; i++) await Promise.resolve();
  ctx.openModal = (title, body, footer) => modals.push({title, body, footer});
  function input(id, value = '', options = {}) {
    const node = {id, tagName: 'INPUT', type: 'text', value, checked: false, style: {}, selectionStart: value.length, selectionEnd: value.length,
      focus() {document.activeElement = this;}, setSelectionRange(start, end) {this.selectionStart = start; this.selectionEnd = end;}, ...options};
    nodes[id] = node; return node;
  }
  function admin() {
    ctx.AUTH = {user: 'admin', scope: 'admin', projectKeys: [], projKey: null};
    ctx._authState = 'ready'; ctx._opsDataReady = true;
    ctx.PROJECTS = {}; ctx.USER_PROFILES = {}; ctx.INVITE_CODES = {}; ctx.REPORT_REQUESTS = []; ctx.CITY_WORKSPACES = {}; ctx.ORG_WORKSPACES = {};
  }
  return {ctx, nodes, root, document, storage, calls, intervals, timeouts, modals, input, admin};
}


function seedCity(h) {
  const entry = {projectKey: 'main', inviteCode: 'CURRENT', ownerUser: 'owner', province: '上海市', createdAt: 1,
    monthlyEnabled: true, nextReportAt: Date.parse('2026-11-01T01:00:00Z')};
  h.ctx.CITY_WORKSPACES = {'闵行区': entry};
  h.ctx.PROJECTS = {main: {city: '闵行区', workspaceId: 'main', kb: []},
    old: {city: '闵行区', kb: []}, report_legacy: {city: '闵行区', kb: [{known: ['old source']}]}};
  h.ctx.INVITE_CODES = {CURRENT: {city: '闵行区', projKey: 'main', usedBy: ['owner', 'member']},
    OLD: {city: '闵行区', projKey: 'old', usedBy: ['old-person'], revoked: true}};
  h.ctx.USER_PROFILES = {owner: {name: '主负责人', projKey: 'main', projectKeys: ['main']},
    member: {name: '同事', projKey: 'main', projectKeys: ['main']},
    outside: {name: '旧成员', projKey: 'old', projectKeys: ['old']}};
  return entry;
}

test('canonical invitation shows server-designated owner, unique members and next monthly time', async () => {
  const h = await boot(); h.admin(); const entry = seedCity(h);
  const html = h.ctx.opsInvitations();
  assert.match(html, /地区主工作区 · main/);
  assert.match(html, /主负责人 · @owner/); assert.match(html, /2 位成员（含主账号）/);
  assert.match(html, /每月 1 日 09:00/); assert.match(html, /2026.11.01 09:00（北京时间）/);
  assert.match(html, /历史邀请码 · old/); assert.match(html, /不参与月度更新/);
  assert.equal(h.ctx.opsWorkspaceKind('old'), '旧工作区');
  entry.ownerUser = null;
  assert.match(h.ctx.opsInviteResults(), /待首位成员注册/);
  assert.doesNotMatch(h.ctx.opsInviteResults(), /主负责人 · @owner/);
});

test('six readable invitation columns retain timestamps, states and exact code actions', async () => {
  const h = await boot(); h.admin(); seedCity(h);
  h.ctx.INVITE_CODES.CURRENT.createdAt = Date.parse('2026-10-01T01:00:00Z');
  const html = h.ctx.opsInviteResults();
  const header = html.match(/<thead>([\s\S]*?)<\/thead>/)[1];
  assert.equal((header.match(/<th\b/g) || []).length, 6);
  assert.match(header, /邀请码 \/ 状态/); assert.match(header, /主账号 \/ 成员/);
  assert.doesNotMatch(header, /生成时间|<th[^>]*>状态<\/th>/);
  const rows = Array.from(html.matchAll(/<tr>([\s\S]*?)<\/tr>/g), match => match[1]).slice(1);
  assert.equal(rows.length, 2);
  for (const row of rows) assert.equal((row.match(/<td\b/g) || []).length, 6);
  const current = rows.find(row => row.includes('data-code="CURRENT"'));
  const identity = current.match(/<td class="ops-ui-invite-identity">([\s\S]*?)<\/td>/)[1];
  assert.match(identity, /生效中/); assert.match(identity, /创建于 2026/);
  assert.match(rows.find(row => row.includes('data-code="OLD"')), /已作废/);
  assert.match(current, /class="ops-ui-invite-members"/);
  assert.match(current, /class="ops-ui-invite-monthly"/);
  const actions = [];
  h.ctx.openMarkDistributedModal = code => actions.push(['distribution', code]);
  h.ctx.revokeInviteCode = code => actions.push(['revoke', code]);
  for (const handler of handlers(current).filter(value => /^(openMarkDistributedModal|revokeInviteCode)\(/.test(value))) vm.runInContext(handler, h.ctx);
  assert.deepEqual(actions, [['distribution', 'CURRENT'], ['revoke', 'CURRENT']]);
  const css = fs.readFileSync(path.join(__dirname, '../frontend/ops/style-01.css'), 'utf8');
  assert.match(css, /\.ops-ui-invite-table\{[^}]*table-layout:auto/);
  assert.doesNotMatch(css, /\.ops-ui-invite-table\s+th(?::nth-child\([^)]*\)|:last-child)\s*\{[^}]*width:\s*\d+%/);
  assert.match(css, /\.ops-ui-invite-members\{[^}]*min-width:/);
  assert.match(css, /\.ops-ui-invite-monthly\{[^}]*min-width:/);
});

test('authoritative active membership arrays override removed legacy default roots, including empty arrays', async () => {
  const h = await boot(); h.admin(); seedCity(h);
  // Shape returned by admin scoped_sync_view -> safe_profile after a joins b
  // and its membership at the original projKey becomes active=false.
  h.ctx.USER_PROFILES = h.ctx._safeProfiles({
    joined: {user: 'joined', name: '已加入', projKey: 'old', projectKeys: ['main'], role: 'member', resident: false,
      memberships: {main: {role: 'member'}}},
    removed: {user: 'removed', name: '已移出', projKey: 'main', projectKeys: [], role: 'member', resident: false,
      memberships: {}},
    legacy: {user: 'legacy', name: '旧账号', projKey: 'main', role: 'member', resident: false},
  });
  assert.deepEqual(Array.from(h.ctx.opsWorkspaceMembers('main')), ['joined', 'legacy']);
  assert.deepEqual(Array.from(h.ctx.opsWorkspaceMembers('old')), []);
  const html = h.ctx.opsInviteResults();
  assert.match(html, /2 位成员（含主账号）/);
});

test('monthly status ignores manual or foreign-root reports and distinguishes generation from publication', async () => {
  const h = await boot(); h.admin(); const entry = seedCity(h);
  h.ctx.REPORT_REQUESTS = [
    {id: 'manual', city: '闵行区', projectKey: 'main', status: 'done', pushed: true, ts: 10000},
    {id: 'wrong-root', city: '闵行区', projectKey: 'old', status: 'done', pushed: true, autoPublish: true, scheduledMonth: '2026-12'},
    {id: 'monthly', city: '闵行区', projectKey: 'main', status: 'running', autoPublish: true, scheduledMonth: '2026-10'},
  ];
  assert.equal(h.ctx.opsMonthlyInfo('闵行区').label, '2026-10 · 生成中');
  const row = h.ctx.REPORT_REQUESTS[2]; row.status = 'done';
  assert.equal(h.ctx.opsMonthlyInfo('闵行区').label, '2026-10 · 待发布');
  row.pushed = true; assert.equal(h.ctx.opsMonthlyInfo('闵行区').label, '2026-10 · 已更新');
  row.publicationSkipped = 'newer-report-already-published'; row.pushed = false;
  assert.equal(h.ctx.opsMonthlyInfo('闵行区').label, '2026-10 · 已有更新版本');
  entry.monthlyEnabled = false; assert.equal(h.ctx.opsMonthlyInfo('闵行区').next, '—');
  assert.match(h.ctx.opsMonthlyInfo('闵行区').label, /^已停用/);
});

test('empty canonical registry produces useful empty states without fabricating city ownership', async () => {
  const h = await boot(); h.admin();
  assert.match(h.ctx.opsInvitations(), /还没有地区工作区/);
  assert.match(h.ctx.opsReports(), /暂无月度更新地区/);
  assert.match(h.ctx.opsRag(), /暂无已初始化的城市智库/);
  assert.deepEqual(Object.keys(h.ctx.PROJECTS), []);
  h.ctx.CITY_WORKSPACES = Object.create({fake: {projectKey: 'fake'}});
  assert.equal(h.ctx.opsCityWorkspace('fake'), null);
  Object.defineProperty(h.ctx.CITY_WORKSPACES, '__proto__', {value: {projectKey: 'main', inviteCode: 'CURRENT'}, enumerable: true});
  assert.equal(h.ctx.opsCityWorkspace('__proto__').projectKey, 'main');
});

function seedOrg(h, key='park', name='独立产业园') {
  const city='闵行区',province='上海市',code='NEW_'+key.toUpperCase();
  const entry=h.ctx.ORG_WORKSPACES[key]={city, province, projectKey:key, orgName:name, inviteCode:code, ownerUser:'lead-'+key, monthlyEnabled:false, nextReportAt:0};
  h.ctx.PROJECTS[key]={id:key,city,workspaceId:key,org:name,kb:[]};
  h.ctx.INVITE_CODES[code]={code,city,projKey:key,usedBy:['lead-'+key]};
  h.ctx.USER_PROFILES['lead-'+key]={name:name+'负责人',projectKeys:[key],projKey:key};
  return entry;
}

test('new institution requires province, city and organization; retries reuse an ID and keep existing roots unchanged', async () => {
  const h=await boot(); h.admin(); const original=seedCity(h); h.ctx.toast=()=>{};
  h.ctx.openInviteCodeModal();
  assert.match(h.modals.at(-1).body,/invOrgInput/);assert.match(h.modals.at(-1).body,/invMonthlyEnabled/);
  h.input('invCityInput','闵行区');h.input('invProvinceInput','');h.input('invOrgInput','');h.input('invEmailInput','');
  h.input('invMonthlyEnabled','true');
  const requests=[];
  h.ctx.fetch=async(url,options)=>{
    assert.equal(url,'/api/admin/invites');
    const body=JSON.parse(options.body);requests.push(body);
    return response(200,{ok:true,reused:requests.length>1,invite:{code:'PARK',city:'闵行区',projKey:'park'},
      project:{id:'park',city:'闵行区',workspaceId:'park',kb:[]},
      cityWorkspace:{city:'闵行区',orgName:'新园区',projectKey:'park',inviteCode:'PARK',creationId:body.creationId,monthlyEnabled:true,nextReportAt:123}});
  };
  await h.ctx.doGenerateInviteCode();assert.equal(requests.length,0);
  h.nodes.invProvinceInput.value='上海市';await h.ctx.doGenerateInviteCode();assert.equal(requests.length,0);
  h.nodes.invOrgInput.value='新园区';await h.ctx.doGenerateInviteCode();await h.ctx.doGenerateInviteCode();
  const creationId=requests[0].creationId;
  assert.match(creationId,/^[a-zA-Z0-9_-]{8,96}$/);
  assert.deepEqual(requests[0],{action:'create',province:'上海市',city:'闵行区',orgName:'新园区',creationId,monthlyEnabled:true,distributedEmail:''});
  assert.deepEqual(requests[1],requests[0]);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'],original);assert.equal(h.ctx.ORG_WORKSPACES.park.inviteCode,'PARK');
  assert.equal(h.ctx.INVITE_CODES.CURRENT.projKey,'main');
  assert.deepEqual(Object.keys(h.ctx.ORG_WORKSPACES),['park']);
  assert.equal(h.ctx.PROJECTS.park.kb.length,0);
});

test('existing institutions use explicit keys even in the same city, preserving schedules and local materials', async () => {
  const h=await boot();h.admin();const original=seedCity(h),park=seedOrg(h),other=seedOrg(h,'next','另一园区');h.ctx.toast=()=>{};
  h.ctx.openInviteCodeModal(true);
  assert.match(h.modals.at(-1).body,/闵行区 · 独立产业园 · park/);assert.match(h.modals.at(-1).body,/地区主工作区 · main/);
  assert.doesNotMatch(h.modals.at(-1).body,/invMonthlyEnabled|invOrgInput/);
  const choice=h.input('invWorkspaceInput','');const requests=[];
  const local=h.ctx.PROJECTS.park;
  h.ctx.fetch=async(url,options)=>{
    const body=JSON.parse(options.body);requests.push(body);
    const key=body.projectKey,entry=key==='park'?park:original;
    return response(200,{ok:true,reused:true,invite:{code:entry.inviteCode,city:'闵行区',projKey:key},project:{id:key,city:'闵行区',workspaceId:key},cityWorkspace:{...entry}});
  };
  await h.ctx.doGenerateInviteCode();assert.equal(requests.length,0);
  choice.value='park';await h.ctx.doGenerateInviteCode();
  assert.deepEqual(requests[0],{action:'create',province:'上海市',city:'闵行区',projectKey:'park'});
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'],original);assert.equal(h.ctx.PROJECTS.park,local);
  choice.value='main';await h.ctx.doGenerateInviteCode();
  assert.deepEqual(requests[1],{...requests[0],projectKey:'main'});
  assert.equal(h.ctx.ORG_WORKSPACES.next,other);
  h.ctx.OPS_UI.invitations.query='独立产业园';assert.deepEqual(inviteCodes(h.ctx.opsInviteResults()),['NEW_PARK']);
});

test('monthly controls require admin and commit only the explicit server-confirmed schedule', async () => {
  const h = await boot(); h.admin(); const original = seedCity(h);
  h.ctx.toast = () => {}; h.ctx.render = () => {};
  const projectsBefore = JSON.stringify(h.ctx.PROJECTS), requestsBefore = JSON.stringify(h.ctx.REPORT_REQUESTS);
  const disabled = {...original, monthlyEnabled: false, nextReportAt: 0};
  assert.match(h.ctx.opsMonthlyCell('闵行区'), /停用月度更新/);
  h.ctx.AUTH.scope = 'client';
  assert.doesNotMatch(h.ctx.opsMonthlyCell('闵行区'), /openMonthlyReportModal/);
  h.ctx.openMonthlyReportModal('闵行区'); assert.equal(h.modals.length, 0);
  h.ctx.AUTH.scope = 'admin'; h.ctx.openMonthlyReportModal('闵行区');
  assert.match(h.modals.at(-1).body, /已排队或正在生成的报告继续处理/);
  h.input('opsMonthlySave'); h.input('opsMonthlyError');
  let payload, resolve, requests = 0;
  h.ctx.fetch = (url, options) => {
    requests++; assert.equal(url, '/api/admin/city-workspaces'); payload = JSON.parse(options.body);
    return new Promise(done => {resolve = done;});
  };
  const first = h.ctx.saveMonthlyReportSettings();
  await h.ctx.saveMonthlyReportSettings(); assert.equal(requests, 1);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'].monthlyEnabled, true);
  assert.deepEqual(payload, {action: 'set_monthly', city: '闵行区', projectKey: 'main', monthlyEnabled: false,
    expectedMonthlyEnabled: true, expectedNextReportAt: original.nextReportAt});
  resolve(response(200, {ok: true, changed: true, city: '闵行区', projectKey: 'main', cityWorkspace: disabled}));
  assert.equal(await first, true);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'].monthlyEnabled, false);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'].nextReportAt, 0);
  assert.match(h.ctx.opsMonthlyCell('闵行区'), /启用月度更新/);
  assert.equal(JSON.stringify(h.ctx.PROJECTS), projectsBefore);
  assert.equal(JSON.stringify(h.ctx.REPORT_REQUESTS), requestsBefore);
});

test('monthly failures, invalid receipts and late responses never change saved UI state', async () => {
  const h = await boot(); h.admin(); const original = seedCity(h);
  h.ctx.toast = () => {}; h.ctx.render = () => {};
  h.input('opsMonthlySave'); const error = h.input('opsMonthlyError');
  h.ctx.openMonthlyReportModal('闵行区');
  h.ctx.fetch = async () => response(409, {ok: false, error: 'monthly_schedule_changed', message: '计划已变化'});
  assert.equal(await h.ctx.saveMonthlyReportSettings(), false);
  assert.match(error.textContent, /计划已变化/);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'], original);
  h.ctx.fetch = async () => response(200, {ok: true, changed: true, city: '其他市', projectKey: 'main',
    cityWorkspace: {...original, monthlyEnabled: false, nextReportAt: 0}});
  assert.equal(await h.ctx.saveMonthlyReportSettings(), false);
  assert.equal(h.ctx.CITY_WORKSPACES['闵行区'], original);
  let resolve;
  h.ctx.fetch = () => new Promise(done => {resolve = done;});
  const pending = h.ctx.saveMonthlyReportSettings(); h.ctx._authEpoch++;
  resolve(response(200, {ok: true, changed: true, city: '闵行区', projectKey: 'main',
    cityWorkspace: {...original, monthlyEnabled: false, nextReportAt: 0}}));
  assert.equal(await pending, false); assert.equal(h.ctx.CITY_WORKSPACES['闵行区'], original);
});

test('RAG create entry uses the invitation service and does not write local synthetic workspaces', async () => {
  const h = await boot(); h.admin(); h.ctx.opsTab = 'rag'; h.ctx.toast = () => {};
  h.ctx.ragAddCityModal();
  const modal = h.modals.at(-1);
  assert.match(modal.body, /invProvinceInput/); assert.match(modal.body, /首位为主账号/);
  h.input('invProvinceInput', '上海市'); h.input('invCityInput', '闵行区'); h.input('invOrgInput','机构甲'); h.input('invEmailInput', '');
  let requests = 0;
  h.ctx.fetch = async (url) => {
    requests++; assert.equal(url, '/api/admin/invites');
    return response(200, {ok: true, invite: {code: 'MAIN', city: '闵行区', projKey: 'main'}, project: {id: 'main', city: '闵行区',workspaceId:'main', kb: []},
      cityWorkspace: {city:'闵行区',orgName:'机构甲',projectKey: 'main', inviteCode: 'MAIN', ownerUser: null}});
  };
  await h.ctx.ragDoAddCity();
  assert.equal(requests, 1); assert.deepEqual(Object.keys(h.ctx.PROJECTS), ['main']); assert.equal(h.ctx.ragCity, 'main');
});

test('RAG selector keeps historic sources but labels and prioritizes only the registered primary workspace', async () => {
  const h = await boot(); h.admin(); seedCity(h); h.ctx.ragCity = null;
  assert.equal(h.ctx.ragProjKey(), 'main');
  h.ctx.ragCity = 'deleted-old-workspace'; assert.equal(h.ctx.ragProjKey(), 'main');
  const html = h.ctx.ragCityOptions();
  assert.match(html, /value="main" selected>闵行区 · 地区主工作区 · 0 条材料/); assert.match(html, /value="report_legacy">闵行区 · 历史报告基础库 · 1 条材料/); assert.doesNotMatch(html, /value="old"/);
  h.ctx.ragOverviewOpen = true;
  const overview = h.ctx.ragWorkspaceOverview('main');
  assert.doesNotMatch(overview, /独立主账号|互不共享数据|邀请码 CURRENT/);
  assert.match(overview, /工作区与报告来源/);
  assert.equal((overview.match(/<strong>地区主工作区(?:<span class="rag-workspace-current">当前<\/span>)?<\/strong>/g) || []).length, 1);
});

test('RAG removes empty legacy and demand entries while preserving all four city roots and business records', async () => {
  const h = await boot(); h.admin();
  const cities = [['hz','湖州市',185],['mh','闵行区',255],['sz','苏州',204],['suizhou','随州市',224]];
  for (const [key,city,count] of cities) {
    h.ctx.CITY_WORKSPACES[city]={projectKey:key};
    h.ctx.PROJECTS[key]={id:key,workspaceId:key,city,kb:[{t:'原有材料',known:Array.from({length:count},(_,i)=>city+'原文'+i)}]};
    h.ctx.PROJECTS[key+'_old']={city,kb:[]};
    h.ctx.PROJECTS[key+'_demand']={city,workspaceId:key,isDemand:true,topic:'原有招商诉求',kb:[],clues:[{name:'原有企业'}]};
  }
  h.ctx.PROJECTS.mh_with_material={city:'闵行区',workspaceId:'mh',isDemand:true,kb:[{known:Array(207).fill('项目自有资料')}],topic:'原有项目'};
  h.ctx.PROJECTS.parented={city:'闵行区',parentKey:'mh',kb:[{known:['子项目资料']} ]};
  h.ctx.DOCK_LOGS={mh_demand:[{note:'原有跟进'}]};
  const before=JSON.stringify([h.ctx.PROJECTS,h.ctx.DOCK_LOGS,h.ctx.CITY_WORKSPACES,h.ctx.USER_PROFILES,h.ctx.INVITE_CODES]);
  const calls=h.calls.length;
  h.ctx.ragCity='sz_demand';
  assert.equal(h.ctx.ragProjKey(),'sz');
  const html=h.ctx.ragCityOptions();
  assert.equal((html.match(/<option /g)||[]).length,4);
  for(const [key,city,count] of cities)assert.match(html,new RegExp('value="'+key+'"[^>]*>'+city+' · 地区主工作区 · '+count+' 条材料'));
  assert.doesNotMatch(html,/_old|_demand|mh_with_material|parented/);
  h.ctx.ragOverviewOpen=true;
  const overview=h.ctx.ragWorkspaceOverview('sz');
  assert.match(overview,/4 个城市 · 4 个工作区/);
  assert.doesNotMatch(overview,/旧工作区|原有项目/);
  assert.equal(JSON.stringify([h.ctx.PROJECTS,h.ctx.DOCK_LOGS,h.ctx.CITY_WORKSPACES,h.ctx.USER_PROFILES,h.ctx.INVITE_CODES]),before);
  assert.equal(h.calls.length,calls);
});

test('RAG retains historic material and unparsed originals but excludes deleted-file-only empty entries',async()=>{
  const h=await boot();h.admin();seedCity(h);
  h.ctx.PROJECTS.uploaded={city:'闵行区',kb:[]};
  h.ctx.PROJECTS.removed_file={city:'闵行区',kb:[]};
  h.ctx.UPLOADS={uploaded:[{name:'待解析原件.pdf',parseFailed:true,ts:1}],removed_file:[{name:'已删.pdf',ts:1}]};
  h.ctx.UPLOAD_TOMBS={'removed_file::已删.pdf':2};
  h.ctx.ragCity='old';assert.equal(h.ctx.ragProjKey(),'main');
  const html=h.ctx.ragCityOptions();
  assert.match(html,/value="main"/);assert.match(html,/value="report_legacy"/);assert.match(html,/value="uploaded"/);
  assert.doesNotMatch(html,/value="old"|value="removed_file"/);
  h.ctx.ragCity='uploaded';assert.equal(h.ctx.ragProjKey(),'uploaded');
  assert.equal(h.ctx.UPLOADS.uploaded[0].name,'待解析原件.pdf');
});

test('published reports use workspace labels and keep report identifiers out of recipient account labels', async () => {
  const h = await boot(); h.admin(); seedCity(h);
  h.ctx.REPORT_REQUESTS = [{id: 'new', city: '闵行区', projectKey: 'main', account: 'main', status: 'done', pushed: true,
    autoPublish: true, scheduledMonth: '2026-10', ts: 1},
    {id: 'old', city: '闵行区', account: 'report_legacy', status: 'done', pushed: true, ts: 2}];
  const html = h.ctx.rrPanel();
  assert.match(html, /已发布至地区主工作区/); assert.match(html, /已发布 · 历史报告基础库/);
  assert.match(html, /2026-10 月度更新/); assert.doesNotMatch(html, /账号 main|账号 report_legacy/);
  h.ctx.REPORT_REQUESTS = [{id: 'superseded', city: '闵行区', projectKey: 'main', engine: 'full-v1', status: 'done',
    publicationSkipped: 'newer-report-already-published', ts: 3}];
  const superseded = h.ctx.rrPanel();
  assert.match(superseded, /已有更新版本/); assert.doesNotMatch(superseded, /pushReportToRag\(/);
});

test('canonical owner labels are escaped and registry secrets are removed from both cache shapes and logout memory', async () => {
  const h = await boot(); h.admin(); const entry = seedCity(h);
  entry.ownerUser = '<img src=x onerror=alert(1)>'; entry.province = '<script>bad</script>';
  let html = h.ctx.opsInviteResults(); assert.doesNotMatch(html, /<img|<script>/); assert.match(html, /&lt;img/);
  const snapshot = h.ctx._safeSyncSnapshot({CITY_WORKSPACES: h.ctx.CITY_WORKSPACES,
    huixiaozhao_kb_v1: {CITY_WORKSPACES: h.ctx.CITY_WORKSPACES}, PROJECTS: {}});
  assert.equal(snapshot.CITY_WORKSPACES, undefined); assert.equal(snapshot.huixiaozhao_kb_v1.CITY_WORKSPACES, undefined);
  h.ctx._authResetView(); assert.deepEqual(Object.keys(h.ctx.CITY_WORKSPACES), []);
});


test('same-city monthly controls and receipts stay on the clicked institution', async () => {
  const h=await boot();h.admin();const old=seedCity(h),park=seedOrg(h),other=seedOrg(h,'next','新园区');
  h.ctx.toast=()=>{};h.ctx.render=()=>{};
  h.ctx.openMonthlyReportModal('闵行区');assert.equal(h.modals.length,0);
  const html=h.ctx.opsMonthlyOverview();
  assert.match(html,/闵行区 · 新园区 · next/);assert.match(html,/闵行区 · 独立产业园 · park/);
  const actions=handlers(html).filter(item=>item.startsWith('openMonthlyReportModal('));
  assert.equal(actions.length,3);
  vm.runInContext(actions.find(item=>item.includes('"park"')),h.ctx);
  assert.match(h.modals.at(-1).body,/独立产业园/);
  h.ctx.fetch=async(url,options)=>{
    const body=JSON.parse(options.body);assert.equal(body.projectKey,'park');
    assert.equal(body.expectedMonthlyEnabled,false);assert.equal(body.monthlyEnabled,true);
    return response(200,{ok:true,changed:true,city:park.city,projectKey:'park',cityWorkspace:{...park,monthlyEnabled:true,nextReportAt:120}});
  };
  assert.equal(await h.ctx.saveMonthlyReportSettings(),true);
  assert.equal(h.ctx.ORG_WORKSPACES.park.monthlyEnabled,true);
  assert.equal(h.ctx.ORG_WORKSPACES.next,other);assert.equal(h.ctx.CITY_WORKSPACES['闵行区'],old);
});

test('manual report creation requires a registered institution and deduplicates only within that workspace', async () => {
  const h=await boot();h.admin();seedOrg(h);
  const toasts=[];h.ctx.toast=message=>toasts.push(message);h.ctx.render=()=>{};
  h.input('rrCity','闵行区');h.input('rrProv','上海');const picker=h.input('rrWorkspace','');
  h.ctx._rrFlushOutbox=()=>{};
  h.ctx.submitReportRequest();
  assert.equal(Object.keys(h.ctx._rrOutbox).length,0);assert.match(toasts.at(-1),/明确选择/);
  seedCity(h);seedOrg(h,'next','新园区');
  const html=h.ctx.rrPanel();
  assert.match(html,/id="rrWorkspace"/);assert.match(html,/独立产业园 · park/);assert.match(html,/新园区 · next/);
  h.ctx.REPORT_REQUESTS=[{id:'rr-old',city:'闵行区',projectKey:'main',status:'running'},
    {id:'rr-next',city:'闵行区',targetWorkspaceKey:'next',status:'running'}];
  picker.value='next';h.ctx.rrSelectWorkspace('next');h.ctx.submitReportRequest();
  assert.match(toasts.at(-1),/已有进行中的申请/);
  picker.value='park';h.ctx.rrSelectWorkspace('park');assert.equal(h.nodes.rrProv.value,'上海市');
  h.nodes.rrCity.value='另一个城市';h.ctx.submitReportRequest();assert.equal(Object.keys(h.ctx._rrOutbox).length,0);
  h.ctx.rrSelectWorkspace('park');h.ctx.submitReportRequest();h.ctx.submitReportRequest();
  const pending=Object.values(h.ctx._rrOutbox);
  assert.equal(pending.length,1);assert.equal(pending[0].request.projectKey,'park');
  assert.equal(Object.hasOwn(pending[0].request,'targetWorkspaceKey'),false);
  assert.match(h.ctx.rrPanel({query:'独立产业园'}),/1 条报告记录/);
  picker.value='';h.nodes.rrCity.value='未开通市';h.ctx.submitReportRequest();
  assert.equal(Object.values(h.ctx._rrOutbox).length,2);
});

test('a report receipt for another workspace cannot confirm the selected institution', async () => {
  const h=await boot();h.admin();seedOrg(h);seedCity(h);h.ctx.toast=()=>{};h.ctx.render=()=>{};
  h.input('rrCity','闵行区');h.input('rrProv','上海市');h.input('rrWorkspace','park');
  h.ctx.fetch=async()=>response(200,{ok:true,requests:[{...Object.values(h.ctx._rrOutbox)[0].request,projectKey:'main'}]});
  await h.ctx.submitReportRequest();
  assert.equal(h.ctx.REPORT_REQUESTS.length,0);assert.equal(Object.values(h.ctx._rrOutbox)[0].blocked,true);
});

test('same-city material readers, question answers and profiles remain on separate roots',async()=>{
  const h=await boot();h.admin();seedCity(h);seedOrg(h);seedOrg(h,'next','新园区');
  h.ctx.CITY_BASE_PACKAGES={'闵行区':'main'};
  for(const key of ['main','park']){
    const p=h.ctx.PROJECTS[key];
    p.kb=[{t:'园区与承载条件',known:[{nature:'base',text:key+'自有材料'}]}];
    p.onboarding={industry:[key+'自有问卷']};
  }
  assert.match(h.ctx.ragCityOptions(),/独立产业园/);assert.match(h.ctx.ragCityOptions(),/新园区/);
  assert.equal(h.ctx.getCityBasePackage('闵行区','next').length,0);
  h.ctx.cur='next';assert.equal(h.ctx.generateKbConclusions('闵行区').park.known.length,0);
  assert.equal(h.ctx.getCityBasePackage('闵行区','park')[0].known[0].text,'park自有材料');
  assert.equal(h.ctx.getCityBasePackage('闵行区','main')[0].known[0].text,'main自有材料');
  h.ctx.PROJECTS.standalone={city:'闵行区',workspaceId:'standalone',kb:[]};
  assert.equal(h.ctx.getCityBasePackage('闵行区','standalone').length,0);
  assert.equal(h.ctx.getCityBasePackage('闵行区',null),null);
  assert.equal(h.ctx.getCityBasePackage('其他市','main'),null);
  h.ctx.cpCity='park';assert.equal(h.ctx.cpProjKey(),'park');
  assert.match(h.ctx.cpCityOptions(),/独立产业园/);
  assert.equal(h.ctx.cpOnboarding('park').industry[0],'park自有问卷');
  assert.deepEqual(Array.from(h.ctx.cpCorpus('park'),item=>item.text),['park自有材料']);
  h.ctx.PROJECTS.child={city:'闵行区',workspaceId:'park',isDemand:true,kb:[]};
  h.ctx.ragCity='child';assert.equal(h.ctx.ragProjKey(),'park');
});

test('admin demand groups and uploads never combine two organizations in the same city',async()=>{
  const h=await boot();h.admin();seedCity(h);seedOrg(h);h.ctx.DEMANDS=[];
  for(const key of ['main','park']){
    const child='d-'+key;
    h.ctx.PROJECTS[child]={city:'闵行区',workspaceId:key,isDemand:true,topic:'电子材料',stage:1,kb:[],clues:[]};
    h.ctx.DEMANDS.push({projKey:child});h.ctx.UPLOADS[key]=[{name:key+'.pdf'}];
  }
  h.ctx.resourceReviewChooseProject(['resource']);
  assert.match(h.modals.at(-1).body,/独立产业园 \/ 电子材料/);assert.match(h.modals.at(-1).body,/地区主工作区 \/ 电子材料/);
  h.ctx.OPS_UI.demands.query='独立产业园';const html=h.ctx.opsDemandResults();
  assert.match(html,/1 个城市 · 1 个项目/);assert.match(html,/上传材料 1 份/);
  const action=handlers(html).find(item=>item.includes('opsViewCityUploads('));
  vm.runInContext(action.slice(action.indexOf('opsViewCityUploads(')),h.ctx);
  assert.match(h.modals.at(-1).body,/park\.pdf/);assert.doesNotMatch(h.modals.at(-1).body,/main\.pdf/);
});

test('institution registry stays server-owned and a wrong invite receipt changes no workspace',async()=>{
  const h=await boot();h.admin();seedCity(h);seedOrg(h);h.ctx.toast=()=>{};
  const before=JSON.stringify([h.ctx.PROJECTS,h.ctx.ORG_WORKSPACES,h.ctx.CITY_WORKSPACES,h.ctx.INVITE_CODES]);
  h.input('invWorkspaceInput','park');
  h.ctx.fetch=async()=>response(200,{ok:true,invite:{code:'CURRENT',city:'闵行区',projKey:'main'},project:h.ctx.PROJECTS.main,cityWorkspace:h.ctx.CITY_WORKSPACES['闵行区']});
  assert.equal(await h.ctx.doGenerateInviteCode(),false);
  assert.equal(JSON.stringify([h.ctx.PROJECTS,h.ctx.ORG_WORKSPACES,h.ctx.CITY_WORKSPACES,h.ctx.INVITE_CODES]),before);
  const raw={ORG_WORKSPACES:h.ctx.ORG_WORKSPACES},safe=h.ctx._safeSyncSnapshot({...raw,huixiaozhao_kb_v1:raw});
  assert.equal(safe.ORG_WORKSPACES,undefined);assert.equal(safe.huixiaozhao_kb_v1.ORG_WORKSPACES,undefined);
  h.ctx._authResetView();assert.deepEqual(Object.keys(h.ctx.ORG_WORKSPACES),[]);
});

test('legacy unbound or stale demand IDs cannot match by a city and topic alone',async()=>{
  const h=await boot();h.admin();seedCity(h);seedOrg(h);
  h.ctx.PROJECTS.park.topic='材料';h.ctx.PROJECTS.main.topic='园区';
  h.ctx.DOCK_ITEMS=[{projKey:'park',city:'闵行区',topic:'材料',stage:'待处理'}];
  h.ctx.NOTIFS=[];h.ctx.RESOURCES=[{alias:'目标企业'}];h.ctx.toast=()=>{};
  for(const key of [null,'deleted']){
    const demand={id:'legacy',city:'闵行区',topic:'材料',gov:'招商',projKey:key};
    h.ctx.matchDemand=()=>demand;h.ctx.DEMANDS=[demand];h.ctx.doVerify(0);h.ctx.doArrangeDock('legacy');
    assert.equal(h.ctx.NOTIFS.length,0);assert.equal(h.ctx.DOCK_ITEMS[0].stage,'待处理');
    assert.equal(h.ctx.DOCK_ITEMS.length,1);assert.equal(demand.arranged,undefined);
  }
});

const packInfo = (extra = {}) => ({
  id:'a'.repeat(32), province:'浙江省', city:'湖州市', version:2, status:'ready',
  createdAt:123456, updatedAt:234567, deliveries:[], progress:'待管理员查看并分发',
  stats:{documents:2,verified:1,pending:1,conflict:1,queries:5,reused:1,modelCalls:4,failedQueries:1,gaps:['空间载体']},
  ...extra,
});

async function cityPackScreen() {
  const h=await boot();h.admin();
  const requests=[],replies=[],messages=[],sync=[];
  h.ctx.opsTab='reports';h.ctx.bind=()=>{};h.ctx.toast=value=>messages.push(value);
  h.ctx.opsSyncPoll=forced=>sync.push(forced);
  h.ctx.fetch=async (url,options)=>{
    requests.push({url,body:JSON.parse(options.body),method:options.method,credentials:options.credentials});
    const data=await replies.shift();
    return response(data.ok===false?409:200,{ok:true,...data});
  };
  h.ctx.renderOpsV2();
  return {...h,api:h.ctx.opsCityPacks,requests,replies,messages,sync};
}

test('city pack entry is admin-only, lazy and reversible with legacy report controls intact',async()=>{
  const h=await cityPackScreen();
  assert.match(h.root.innerHTML,/opsReportSearch/);
  const open=handlers(h.root.innerHTML).find(v=>v==='opsCityPacks.open(true)');
  assert.ok(open);assert.equal(h.requests.length,0);
  h.ctx.AUTH.scope='gov';assert.equal(h.api.nav(),'');
  await vm.runInContext(open,h.ctx);assert.equal(h.requests.length,0);
  h.ctx.AUTH.scope='admin';h.replies.push({packs:[],workspaces:[]});
  await vm.runInContext(open,h.ctx);
  assert.deepEqual(h.requests,[{url:'/api/city-packs',method:'POST',credentials:'same-origin',body:{action:'list'}}]);
  assert.match(h.root.innerHTML,/暂无城市包/);assert.doesNotMatch(h.root.innerHTML,/opsReportSearch/);
  h.api.open(false);assert.match(h.root.innerHTML,/opsReportSearch/);assert.equal(h.api.isOpen(),false);
});

test('city packs need only province and city, poll progress and retry the latest failed edition',async()=>{
  const h=await cityPackScreen(),old=packInfo({version:1,id:'b'.repeat(32),status:'failed'});
  const queued=packInfo({status:'queued',progress:'等待公开资料采集'}),failed=packInfo({status:'failed',error:'采集失败'});
  h.replies.push({packs:[old],workspaces:[]},{pack:queued},{packs:[failed,old],workspaces:[]},{pack:queued});
  await h.api.open(true);
  const province=h.input('packProvince',''),city=h.input('packCity',' 湖州市 ');
  await h.api.create();assert.equal(h.requests.length,1);assert.match(h.messages[0],/省级地区/);
  province.value=' 浙江省 ';
  await Promise.all([h.api.create(),h.api.create()]);
  assert.deepEqual(h.requests[1].body,{action:'create',province:'浙江省',city:'湖州市'});
  assert.match(h.root.innerHTML,/等待公开资料采集/);
  const poll=h.timeouts.findLast(t=>t.ms===6000);
  poll.fn();await flush();assert.match(h.root.innerHTML,/采集失败/);
  assert.deepEqual(handlers(h.api.view()).filter(v=>v.includes('retry(')),['opsCityPacks.retry("'+failed.id+'")']);
  await h.api.retry(old.id);assert.equal(h.requests.length,3);
  await h.api.retry(failed.id);assert.deepEqual(h.requests.at(-1).body,{action:'retry',id:failed.id});
  assert.match(h.root.innerHTML,/已提交重试/);
  h.api.open(false);h.timeouts.findLast(t=>t.ms===6000).fn();await flush();
  assert.equal(h.requests.length,4);assert.equal(city.value,' 湖州市 ');
});

test('repaired credentials clear current warning and retain previous attempt count',async()=>{
  const h=await cityPackScreen(),pack=packInfo({metrics:{searchReceipts:[
    {id:'a',tier:'high',httpStatus:401},{id:'a',tier:'high',documents:['approved']},
  ]}});
  h.replies.push({packs:[pack],workspaces:[]},{pack});await h.api.open(true);
  await h.api.choose(pack.id);
  assert.match(h.api.view(),/DeepSeek High 2 次（取得原文 1，失败 1）/);
  assert.doesNotMatch(h.api.view(),/配置异常/);
});

test('city pack detail counts attempts by tier without exposing receipt contents',async()=>{
  const h=await cityPackScreen(),pack=packInfo({metrics:{
    searchReceipts:[
      {tier:'high',number:1,error:'timeout',documents:[]},
      {tier:'high',number:1,documents:['private-id','second-id'],candidateIds:['first'],query:'private-query'},
      {tier:'high',number:2,candidateIds:['private-candidate'],documents:[],error:'fetch_timeout'},
      {tier:'max',httpStatus:401,error:'private-error'},
      {tier:'gpt',httpStatus:403,error:'private-error'},
      {tier:'gpt',documents:['private-id'],model:'private-model'},
      {tier:'<script>private</script>',httpStatus:401},null
    ],
    modelReceipts:[{tier:'gpt',stage:'review'}],cost:{estimatedCNY:12.3456,unmetered:2}
  }});
  h.replies.push({packs:[pack],workspaces:[]},{pack});
  await h.api.open(true);
  assert.doesNotMatch(h.api.view(),/DeepSeek|联网检索|估算费用/);
  await h.api.choose(pack.id);
  const html=h.api.view();
  assert.match(html,/DeepSeek High 3 次（取得原文 1，仅有链接 1，失败 1）/);
  assert.match(html,/DeepSeek Max 1 次（取得原文 0，失败 1）/);
  assert.match(html,/GPT 2 次（取得原文 1，失败 1）/);
  assert.match(html,/DeepSeek Max、GPT 配置异常/);
  assert.match(html,/估算费用 ¥12\.35 · 未计量 2 次/);
  assert.doesNotMatch(html,/private|<script>|401|403|second-id|fetch_timeout/);
});

test('old packs and malformed metrics do not invent a three-tier run or disclose arbitrary cost fields',async()=>{
  const h=await cityPackScreen(),pack=packInfo();
  h.replies.push({packs:[pack],workspaces:[]},{pack});
  await h.api.open(true);await h.api.choose(pack.id);
  const before=h.api.view();
  assert.doesNotMatch(before,/联网检索|估算费用|未计量/);
  for(const searchReceipts of [[],{},[null,{tier:'other'}]]){
    h.replies.push({pack:packInfo({metrics:{searchReceipts,cost:{estimatedCNY:0,unmetered:0}}})});
    await h.api.refresh();assert.equal(h.api.view(),before);
  }
  const searchReceipts=[{tier:'high',documents:['ok']}];
  for(const cost of [null,{estimatedCNY:'<img>',unmetered:0},{estimatedCNY:-2,unmetered:1},
      {estimatedCNY:1,unmetered:1.2},{estimatedCNY:3}]){
    h.replies.push({pack:packInfo({metrics:{searchReceipts,cost}})});await h.api.refresh();
    assert.match(h.api.view(),/DeepSeek Max 0 次/);
    assert.doesNotMatch(h.api.view(),/估算费用|未计量|<img>|配置异常/);
  }
});

test('city pack detail distinguishes name-only and truncated sources, separates verdicts, and escapes all evidence',async()=>{
  const h=await cityPackScreen(),pack=packInfo({report:'研究正文\n<iframe>',facts:[
    {subject:'甲',predicate:'营业额',value:'1万元',status:'verified',kind:'stat',location_basis:'name_only',location:'湖州市',
      evidence:[{title:'原文标题',quote:'<script>原文</script>',scope:'first_20_pages',url:'https://example.org/filing.pdf'}]},
    {subject:'待核事实',reason:'待核原因',status:'pending',evidence:[{title:'<img>',quote:'第二条',url:'javascript:alert(1)'}]},
    {subject:'冲突事实',reason:'口径冲突',status:'conflict'},
  ]});
  h.replies.push({packs:[packInfo()],workspaces:[]},{pack});
  await h.api.open(true);await h.api.choose(pack.id);
  assert.deepEqual(h.requests.at(-1).body,{action:'detail',id:pack.id});
  const html=h.api.view();
  assert.match(html,/4 次模型调用/);assert.match(html,/1 项采集未完成/);assert.match(html,/空间载体/);
  assert.match(html,/实际所在地待核/);assert.match(html,/仅核对前 20 页/);
  assert.ok(html.includes('href="https://example.org/filing.pdf"'));assert.match(html,/&lt;script&gt;原文/);
  assert.doesNotMatch(html,/<script>|<img>|javascript:/);
  assert.match(html,/没有省市信息匹配/);assert.doesNotMatch(html,/确认发布/);
  vm.runInContext(handlers(html).find(v=>v==='opsCityPacks.filter("pending")'),h.ctx);
  assert.match(h.api.view(),/待核原因/);assert.doesNotMatch(h.api.view(),/口径冲突|营业额/);
  h.api.filter('conflict');assert.match(h.api.view(),/口径冲突/);assert.doesNotMatch(h.api.view(),/待核原因/);
  h.api.filter('report');assert.match(h.api.view(),/研究正文\n&lt;iframe&gt;/);assert.doesNotMatch(h.api.view(),/口径冲突/);
});

test('only a manually selected exact workspace can receive a pack and a mismatched receipt never signals success',async()=>{
  const h=await cityPackScreen(),pack=packInfo();
  const park=(key,province='浙江',city='湖州')=>({key,province,city,orgName:'园区'+key});
  const workspaces=[park('A'),park('B','浙江省','湖州市'),park('C','江苏省'),park('D','','湖州市'),
    park('E','浙江','湖州新区'),park('F'),park('F','其他省')];
  h.replies.push({packs:[pack],workspaces},{pack},
    {pack:packInfo({deliveries:[{key:'A',ts:123}]})},{pack:packInfo({deliveries:[{key:'B',ts:456}]})});
  await h.api.open(true);await h.api.choose(pack.id);
  const html=h.api.view();
  assert.match(html,/<option value="">请选择同省市的园区/);
  assert.match(html,/园区A/);assert.match(html,/园区B/);assert.doesNotMatch(html,/ selected|园区[CDEF]/);
  const prompts=[];let proceed=false;
  h.ctx.confirm=text=>{prompts.push(text);return proceed;};
  const select=h.input('opsPackTarget','A',{tagName:'SELECT'});
  await h.api.publish();
  for(const key of ['','C','D','E','F']){select.value=key;h.api.select(key);await h.api.publish();}
  assert.equal(prompts.length,0);assert.equal(h.requests.length,2);
  select.value='B';h.api.select('B');await h.api.publish();
  assert.match(prompts[0],/V2.*园区B/);assert.match(prompts[0],/替换当前版本.*私有资料和原报告历史将保留/);
  assert.equal(h.requests.length,2);
  proceed=true;assert.equal(await h.api.publish(),false);
  assert.match(h.api.view(),/尚未确认发布结果/);assert.deepEqual(h.sync,[]);
  assert.equal(await h.api.publish(),true);
  assert.deepEqual(h.requests.at(-1).body,{action:'publish',projectKey:'B',id:pack.id});
  assert.match(h.api.view(),/已发布到 园区B/);assert.match(h.api.view(),/发布记录（1）/);assert.deepEqual(h.sync,[true]);
  assert.doesNotMatch(h.api.view(),/ selected/);
  await h.api.publish();assert.equal(h.requests.length,4);
});

test('city pack errors are readable and a response after logout cannot restore the admin panel',async()=>{
  const h=await cityPackScreen();
  h.replies.push({ok:false,error:'storage_unavailable',message:'暂时无法读取 <材料>'});
  await h.api.open(true);assert.match(h.api.view(),/暂时无法读取 &lt;材料&gt;/);
  let resolve;
  h.replies.push(new Promise(done=>{resolve=done;}));
  const pending=h.api.refresh();
  h.ctx._authResetView();h.ctx.AUTH=null;
  resolve({packs:[packInfo()],workspaces:[]});await pending;
  assert.equal(h.api.view(),'');assert.equal(h.api.isOpen(),false);
});
