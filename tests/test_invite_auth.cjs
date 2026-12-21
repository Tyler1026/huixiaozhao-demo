'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = (app, name) => fs.readFileSync(path.join(__dirname, '..', 'frontend', app, app === 'index' ? 'script-02-sections' : 'script-03-sections', name + '.js'), 'utf8');
const idx03 = read('index', '03');
const idx06 = read('index', '06');
const ops17 = read('ops', '17');
const response = (status, data) => ({status, ok: status >= 200 && status < 300, json: async () => data});
const auth = (overrides = {}) => ({user: 'member', scope: 'user', role: 'owner', city: '同名城市', projKey: 'team-a', projectKeys: ['team-a'], ...overrides});
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
function harness(app = 'index') {
  const nodes = {}, storage = new Map(), calls = [], queue = [], timers = new Map(), toasts = [];
  let nextTimer = 1, renders = 0, closed = 0, restored = 0;
  const ctx = {
    console, Promise, Date, Math, JSON, AbortController, Blob,
    PROJECTS: {}, USER_PROFILES: {}, INVITE_CODES: {}, REPORTSTATE: {}, REPORT_REQUESTS: [], KB_CHAT: {},
    KB_CHAT_TOMBS: {}, KB_CONFIRMS: {}, UPLOAD_TOMBS: {}, KB_UNLOCKED: {}, cur: null, view: 'login',
    document: {getElementById: id => nodes[id] || null},
    localStorage: {getItem: key => storage.get(key) || null, setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key)},
    setTimeout(fn, ms) {const id = nextTimer++; timers.set(id, {fn, ms}); return id;},
    clearTimeout(id) {timers.delete(id);}, setInterval() {return 1;},
    render() {renders++;}, toast(message) {toasts.push(message);},
    closeModal() {closed++;}, openModal() {},
    restoreFromServer(callback) {restored++; ctx.PROJECTS = {'team-a': {city: '同名城市'}, 'team-b': {city: '同名城市'}}; callback(true);},
    fetch(url, options) {calls.push({url, options}); assert.ok(queue.length, 'unexpected fetch: ' + url); const item = queue.shift(); return typeof item === 'function' ? item() : Promise.resolve(item);},
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/shared/sync-feedback.js'),'utf8'),ctx);
  if (app === 'index') {
    vm.runInContext(idx03.slice(idx03.indexOf('var AUTH=')).replace('\nloadAuth();', ''), ctx);
    vm.runInContext(idx06.slice(0, idx06.indexOf('/* 随州常驻')), ctx);
  } else {
    const preamble = ops17.slice(0, ops17.indexOf('\nrender();\n'));
    vm.runInContext(preamble, ctx);
    // Invitation rendering now shares the real workspace UI/filter helpers;
    // load those functions too instead of making the legacy alias self-contained.
    vm.runInContext(ops17.slice(ops17.indexOf('var opsTab ='), ops17.indexOf('/* ══ Tab: 城市智库 RAG')), ctx);
    vm.runInContext(ops17.slice(ops17.indexOf('var ragChatMsgs='), ops17.indexOf('/* 工作区总览与下拉框')), ctx);
    vm.runInContext(ops17.slice(ops17.indexOf('/* == 客户管理：'), ops17.indexOf('/* == Tab2: 企业资源库 == */')), ctx);
  }
  return {ctx, calls, queue, nodes, storage, timers, toasts,
    input(id, value = '') {return nodes[id] = {value, textContent: '', innerHTML: '', style: {}, focus() {}};},
    async timer(ms) {const found = [...timers].find(([, task]) => task.ms === ms); assert.ok(found, 'timer ' + ms); timers.delete(found[0]); found[1].fn(); await flush();},
    renders: () => renders, closed: () => closed, restored: () => restored};
}
function registration(h) {
  const data = {regInviteCode: 'SYNTHETIC_CODE', regUser: 'newuser', regPwd: '  valid password  ', regName: '测试用户', regPhone: '13800000000', regWechat: 'test-wechat', regOrg: '测试单位', regDept: '测试部门', regTitle: '测试职务'};
  for (const [id, value] of Object.entries(data)) h.input(id, value);
  h.input('regErr');
  return data;
}

test('login and registration explain one-time invitation use without public default credentials', () => {
  const h = harness();
  const html = h.ctx.loginPage();
  assert.match(html, /无需重复填写邀请码/);
  assert.match(html, /有邀请码，注册加入团队/);
  assert.doesNotMatch(html, /id="(?:regInviteCode|loginInviteCode)"/);
  assert.doesNotMatch(html, /admin\/admin|123456|演示账号|默认密码/);
  assert.match(h.ctx.registerPage(), /已有账号？返回登录/);
  assert.match(h.ctx.registerPage(), /以后直接用账号和密码登录/);
});

test('login error uses server message and preserves account/password; concurrent clicks send once', async () => {
  const h = harness();
  h.input('loginUser', ' Member '); h.input('loginPwd', 'typed password'); h.input('loginErr');
  let resolve;
  h.queue.push(() => new Promise(r => {resolve = r;}));
  const first = h.ctx.doLogin();
  assert.equal(h.ctx.doLogin(), first);
  assert.equal(h.calls.length, 1);
  assert.deepEqual(JSON.parse(h.calls[0].options.body), {username: 'member', password: 'typed password'});
  assert.equal(h.calls[0].options.credentials, 'same-origin');
  resolve(response(401, {ok: false, error: 'invalid_credentials', message: '账号或密码不正确'}));
  await first;
  assert.equal(h.ctx.AUTH, null);
  assert.equal(h.nodes.loginPwd.value, 'typed password');
  assert.equal(h.nodes.loginErr.textContent, '账号或密码不正确');
  assert.equal(h.toasts.length, 0);
});

test('failed registration neither authenticates nor changes profiles/invites and preserves inputs', async () => {
  for (const failure of [response(409, {ok: false, error: 'username_exists', message: '账号已存在，请登录'}), () => Promise.reject(new Error('网络不可用'))]) {
    const h = harness(); const initial = registration(h);
    h.ctx.USER_PROFILES = {existing: {name: '原用户'}}; h.ctx.INVITE_CODES = {SYNTHETIC_CODE: {usedBy: []}};
    h.queue.push(failure);
    await h.ctx.doRegister();
    assert.equal(h.ctx.AUTH, null);
    assert.equal(h.ctx.USER_PROFILES.existing.name, '原用户');
    assert.equal(h.ctx.INVITE_CODES.SYNTHETIC_CODE.usedBy.length, 0);
    for (const [id, value] of Object.entries(initial)) assert.equal(h.nodes[id].value, value);
    assert.equal(h.toasts.length, 0);
    assert.match(h.nodes.regErr.textContent, /账号已存在|网络不可用/);
  }
});

test('successful registration trusts returned auth, preserves exact password, and never sends registry through sync', async () => {
  const h = harness(); registration(h);
  h.queue.push(response(200, {ok: true, auth: auth({user: 'newuser'}), profile: {name: '测试用户'}}));
  await h.ctx.doRegister();
  assert.equal(h.ctx.AUTH.user, 'newuser');
  assert.equal(h.ctx.AUTH.projKey, 'team-a');
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].url, '/api/auth/register');
  assert.equal(JSON.parse(h.calls[0].options.body).password, '  valid password  ');
  assert.equal(h.storage.has('hxz_auth'), false);
  assert.deepEqual(Object.keys(h.ctx.USER_PROFILES), []);
});

test('invitation validation only calls server and ignores stale responses', async () => {
  const h = harness(); h.input('regInviteCode', 'FIRST_SYNTHETIC'); h.input('regCity'); h.input('regInviteHint');
  let resolve;
  h.queue.push(() => new Promise(r => {resolve = r;}));
  h.ctx.onInviteCodeInput(); await h.timer(300);
  h.nodes.regInviteCode.value = 'SECOND_SYNTHETIC';
  h.ctx.onInviteCodeInput();
  resolve(response(200, {ok: true, city: '旧城市'})); await flush();
  assert.equal(h.nodes.regCity.value, '');
  h.queue.push(response(503, {ok: false, error: 'unavailable', message: '邀请码验证暂时不可用'}));
  await h.timer(300);
  assert.equal(h.nodes.regCity.value, '');
  assert.equal(h.nodes.regInviteHint.textContent, '邀请码验证暂时不可用');
  assert.equal(h.nodes.regInviteCode.value, 'SECOND_SYNTHETIC');
  assert.ok(h.calls.every(call => call.url === '/api/auth/invite/validate'));
  assert.deepEqual(JSON.parse(h.calls[0].options.body), {inviteCode: 'FIRST_SYNTHETIC'});
});

test('session restoration rejects forged local auth and clears all per-account state on 401', async () => {
  const h = harness();
  h.storage.set('hxz_auth', JSON.stringify(auth({scope: 'admin'})));
  h.storage.set('huixiaozhao_kb_v1', JSON.stringify({USER_PROFILES: {x: {pwd: 'secret'}}, PROJECTS: {other: {city: '其他城市'}}}));
  h.ctx.PROJECTS = {other: {}}; h.ctx.KB_CHAT = {'workspace:other': {sessions: [{id: 'old'}]}}; h.ctx.KB_CONFIRMS = {other: {}};
  h.queue.push(response(401, {ok: false, error: 'not_authenticated', message: '请登录'}));
  await h.ctx.loadAuth();
  assert.equal(h.ctx.AUTH, null); assert.equal(h.ctx._authState, 'anonymous');
  assert.deepEqual(Object.keys(h.ctx.PROJECTS), []); assert.deepEqual(Object.keys(h.ctx.KB_CHAT), []);
  assert.deepEqual(Object.keys(h.ctx.KB_CONFIRMS), []); assert.equal(h.storage.has('hxz_auth'), false);
  assert.equal(h.calls[0].url, '/api/auth/session');
});

test('session service outage does not unlock cached workspace, successful cookie restoration does', async () => {
  const h = harness(); h.ctx.AUTH = auth(); h.ctx.PROJECTS = {'team-a': {}};
  h.queue.push(response(503, {ok: false, error: 'unavailable', message: '认证服务暂时不可用'}));
  await h.ctx.loadAuth();
  assert.equal(h.ctx.AUTH, null); assert.equal(h.ctx._authState, 'unavailable');
  assert.deepEqual(Object.keys(h.ctx.PROJECTS), []);
  h.queue.push(response(200, {ok: true, authenticated: true, auth: auth()})); await h.ctx.loadAuth();
  assert.equal(h.ctx.AUTH.user, 'member'); assert.equal(h.ctx._authState, 'ready');
});

test('expired sync logs out before rendering and logout waits for server revocation', async () => {
  const h = harness(); h.ctx._authAccept(auth()); h.ctx.PROJECTS = {'team-a': {}};
  h.queue.push(response(401, {ok: false}));
  await assert.rejects(h.ctx._authReadSync(response(401, {})), /登录已过期/);
  assert.equal(h.ctx.AUTH, null);
  h.ctx._authAccept(auth());
  h.queue.push(response(503, {ok: false, error: 'unavailable', message: '退出服务暂时不可用'}));
  await h.ctx.logout(); assert.equal(h.ctx.AUTH.user, 'member');
  h.queue.push(response(200, {ok: true})); await h.ctx.logout(); assert.equal(h.ctx.AUTH, null);
  assert.equal(h.calls.at(-1).url, '/api/auth/logout');
});

for (const app of ['index', 'ops']) {
  test(app + ': late unauthorized response cannot clear a new login, even for the same user', async () => {
    const h = harness(app); h.ctx._authAccept(auth());
    let finish; h.queue.push(() => new Promise(resolve => {finish = resolve;}));
    const request = h.ctx._authJson('/api/protected').catch(error => error);
    h.ctx._authAccept(auth());
    finish(response(401, {ok:false})); await request;
    assert.equal(h.ctx.AUTH.user, 'member'); assert.equal(h.calls.length, 1);
  });
  test(app + ': late session probe success or rejection cannot replace a new login', async () => {
    for (const status of [200, 401, 503]) {
      const h = harness(app); let finish;
      h.queue.push(() => new Promise(resolve => {finish = resolve;}));
      const request = h.ctx.loadAuth();
      h.ctx._authAccept(auth({user:'new-session'}));
      finish(response(status, {ok:status===200, authenticated:true, auth:auth({user:'old-session'})}));
      await request; assert.equal(h.ctx.AUTH.user, 'new-session'); assert.equal(h.ctx._authState, 'ready');
    }
  });
  test(app + ': one protected 401 rechecks the server without retrying a write or clearing live data', async () => {
    const h = harness(app); h.ctx._authAccept(auth()); h.ctx.PROJECTS = {saved:{}};
    h.queue.push(response(401, {ok:false}), response(200, {ok:true,authenticated:true,auth:auth()}));
    await assert.rejects(h.ctx._authJson('/api/protected', {value:'write'}));
    assert.equal(h.ctx.AUTH.user, 'member'); assert.ok(h.ctx.PROJECTS.saved);
    assert.deepEqual(h.calls.map(call=>call.url), ['/api/protected', '/api/auth/session']);
    assert.equal(h.calls[1].options.credentials, 'same-origin'); assert.equal(h.calls[1].options.cache, 'no-store');
    assert.equal(h.calls[1].options.method, undefined);
  });
  test(app + ': confirmed expiration and a different cookie identity clear the workspace', async () => {
    for (const probe of [response(401, {ok:false}), response(200, {ok:true,authenticated:false}), response(200, {ok:true,authenticated:true,auth:auth({user:'other'})})]) {
      const h = harness(app); h.ctx._authAccept(auth()); h.ctx.PROJECTS = {private:{}};
      h.queue.push(response(401, {ok:false}), probe);
      await assert.rejects(h.ctx._authJson('/api/protected'));
      assert.equal(h.ctx.AUTH, null); assert.deepEqual(Object.keys(h.ctx.PROJECTS), []);
    }
  });
  test(app + ': unverifiable authentication stays retryable and rejects the operation', async () => {
    for (const probe of [response(503, {ok:false}), () => Promise.reject(new Error('offline')), response(200, {ok:true})]) {
      const h = harness(app); h.ctx._authAccept(auth());
      h.queue.push(response(401, {ok:false}), probe);
      await assert.rejects(h.ctx._authJson('/api/protected'));
      assert.equal(h.ctx.AUTH.user, 'member');
    }
  });
  test(app + ': concurrent unauthorized responses share a single session recheck', async () => {
    const h = harness(app); h.ctx._authAccept(auth()); let finish;
    h.queue.push(response(401, {ok:false}), response(401, {ok:false}), () => new Promise(resolve=>{finish=resolve;}));
    const one=h.ctx._authJson('/api/one').catch(error=>error), two=h.ctx._authJson('/api/two').catch(error=>error);
    await flush(); assert.equal(h.calls.length, 3);
    h.ctx._authAccept(auth({user:'new-session'}));
    finish(response(401, {ok:false})); await Promise.all([one,two]);
    assert.equal(h.ctx.AUTH.user, 'new-session');
  });
  test(app + ': timed-out request ignores a late 401', async () => {
    const h = harness(app); h.ctx._authAccept(auth()); let finish;
    h.queue.push(() => new Promise(resolve=>{finish=resolve;}));
    const pending=h.ctx._authJson('/api/protected').catch(error=>error);
    await h.timer(20000); await pending;
    finish(response(401, {ok:false})); await flush();
    assert.equal(h.ctx.AUTH.user, 'member'); assert.equal(h.calls.length, 1);
  });
  test(app + ': sync 401 keeps a live session but never applies the rejected response', async () => {
    const h = harness(app); h.ctx._authAccept(auth());
    h.queue.push(response(200, {ok:true,authenticated:true,auth:auth()}));
    await assert.rejects(h.ctx._authReadSync(response(401, {})));
    assert.equal(h.ctx.AUTH.user, 'member'); assert.equal(h.calls.length, 1);
  });
  test(app + ': session verification times out without logging out or replaying the operation', async () => {
    const h = harness(app); h.ctx._authAccept(auth()); let finish;
    h.queue.push(response(401, {ok:false}), () => new Promise(resolve=>{finish=resolve;}));
    const pending=h.ctx._authJson('/api/protected', {write:true}).catch(error=>error);
    await flush(); await h.timer(8000); await pending;
    finish(response(401, {ok:false})); await flush();
    assert.equal(h.ctx.AUTH.user, 'member'); assert.equal(h.calls.length, 2);
  });
  test(app + ': stale successful business response is rejected after account change', async () => {
    const h = harness(app); h.ctx._authAccept(auth()); let finish;
    h.queue.push(() => new Promise(resolve=>{finish=resolve;}));
    const pending=h.ctx._authJson('/api/protected');
    h.ctx._authAccept(auth({user:'new-session'})); finish(response(200, {ok:true,private:'old'}));
    await assert.rejects(pending, /会话已变化/);
    assert.equal(h.ctx.AUTH.user, 'new-session');
  });
}

test('join retains old memberships and refreshes the new active workspace only after confirmation', async () => {
  const h = harness(); h.ctx._authAccept(auth()); h.input('joinInviteCode', 'NEXT_SYNTHETIC'); h.input('joinInviteError');
  h.queue.push(response(200, {ok: true, auth: auth({projectKeys: ['team-a', 'team-b'], projKey: 'team-b'})}));
  await h.ctx.joinWorkspace();
  assert.deepEqual(Array.from(h.ctx.AUTH.projectKeys), ['team-a', 'team-b']);
  assert.equal(h.ctx.AUTH.projKey, 'team-b'); assert.equal(h.ctx.cur, 'team-b');
  assert.equal(h.restored(), 1); assert.equal(h.closed(), 1);
  assert.equal(h.calls[0].url, '/api/auth/join');
  h.input('joinInviteCode', 'BROKEN_SYNTHETIC');
  h.queue.push(response(200, {ok: true, auth: auth({projectKeys: ['team-c'], projKey: 'team-c'})}));
  await h.ctx.joinWorkspace();
  assert.equal(h.ctx.AUTH.projKey, 'team-b'); assert.equal(h.closed(), 1);
  assert.equal(h.nodes.joinInviteCode.value, 'BROKEN_SYNTHETIC');
  assert.match(h.nodes.joinInviteError.textContent, /授权响应不完整/);
});

test('workspace authorization and chat isolation use roots, never matching city labels', () => {
  const h = harness(); h.ctx._authAccept(auth());
  h.ctx.PROJECTS = {'team-a': {city: '同名城市'}, child: {city: '同名城市', workspaceId: 'team-a'}, stranger: {city: '同名城市', workspaceId: 'team-x'}};
  const tail = read('index', '14-tail');
  vm.runInContext(tail.slice(tail.indexOf('function _isAuthorizedChatKey('), tail.indexOf('function kbSessionStore(')), h.ctx);
  assert.deepEqual(Array.from(h.ctx.cityKeys()), ['team-a', 'child']);
  assert.equal(h.ctx.kbChatKey('child'), 'workspace:team-a'); assert.equal(h.ctx.kbChatKey('stranger'), null);
  assert.equal(h.ctx._isAuthorizedChatKey('city:同名城市'), false);
  assert.deepEqual(Object.keys(h.ctx._authFilterProjects(h.ctx.PROJECTS)), ['team-a', 'child']);
  const state = {sessions: [{id: 's1', messages: [{text: 'private'}]}]};
  h.ctx._mergeKbChat = (incoming, local) => ({...local, ...incoming});
  h.ctx.KB_CHAT = {'city:同名城市': state, stranger: state, child: state};
  h.ctx.migrateKbChatToCity();
  assert.deepEqual(Object.keys(h.ctx.KB_CHAT), ['workspace:team-a']);
});

test('sync snapshot strips accounts, credentials and invitation registry in both supported formats', () => {
  for (const app of ['index', 'ops']) {
    const h = harness(app);
    const forbidden = {USER_PROFILES: {x: {pwd: 'secret'}}, CITY_ACCOUNTS: {x: {pwd: 'secret'}}, INVITE_CODES: {SYNTHETIC: {}}, ACCOUNTS: {}, AUTH: {}, auth: {}, pwd: 'secret', password: 'secret', token: 'secret'};
    const safe = h.ctx._safeSyncSnapshot({...forbidden, PROJECTS: {a: {}}, huixiaozhao_kb_v1: {...forbidden, PROJECTS: {a: {}}}});
    for (const key of Object.keys(forbidden)) {assert.equal(safe[key], undefined); assert.equal(safe.huixiaozhao_kb_v1[key], undefined);}
    assert.ok(safe.PROJECTS.a); assert.ok(safe.huixiaozhao_kb_v1.PROJECTS.a);
    const profiles = h.ctx._safeProfiles({a: {name: 'safe', password: 'secret', pwd: 'secret', token: 'secret'}});
    assert.deepEqual(Object.keys(profiles.a), ['name']);
  }
});

test('admin gate requires cookie auth and denies ordinary users before syncing', async () => {
  const h = harness('ops'); h.input('root');
  h.storage.set('hxz_auth', JSON.stringify(auth({scope: 'admin'})));
  h.queue.push(response(401, {ok: false, error: 'not_authenticated', message: '请登录'}));
  await h.ctx.loadAuth();
  assert.match(h.nodes.root.innerHTML, /管理员账号和密码/); assert.equal(h.restored(), 0);
  h.ctx._authAccept(auth()); h.ctx.render();
  assert.match(h.nodes.root.innerHTML, /当前账号无管理权限/); assert.equal(h.restored(), 0);
  assert.doesNotMatch(h.ctx.opsLoginPage(), /admin\/admin|123456|默认密码/);
});

test('admin invitation save failure preserves form and maps; success uses server-created project', async () => {
  const h = harness('ops'); h.ctx._authAccept(auth({scope: 'admin', projectKeys: []}));
  h.ctx.crypto=require('node:crypto').webcrypto; h.ctx.ORG_WORKSPACES={}; h.input('invOrgInput','测试机构');
  h.input('invProvinceInput', '测试省'); h.input('invCityInput', '测试城市'); h.input('invEmailInput', 'test@example.invalid');
  h.queue.push(response(503, {ok: false, error: 'storage_unavailable', message: '保存失败，请重试'}));
  await h.ctx.doGenerateInviteCode();
  assert.deepEqual(Object.keys(h.ctx.INVITE_CODES), []); assert.deepEqual(Object.keys(h.ctx.PROJECTS), []);
  assert.equal(h.nodes.invCityInput.value, '测试城市'); assert.equal(h.closed(), 0);
  assert.equal(h.toasts.at(-1), '保存失败，请重试');
  const creationId=JSON.parse(h.calls.at(-1).options.body).creationId;
  assert.match(creationId,/^[a-zA-Z0-9_-]{8,96}$/);
  h.queue.push(response(200, {ok: true, cityWorkspace:{creationId,city:'测试城市',orgName:'测试机构',projectKey:'server-team',inviteCode:'SYNTHETIC_ONLY'}, invite: {code: 'SYNTHETIC_ONLY', city: '测试城市', projKey: 'server-team'}, project: {id: 'server-team', workspaceId: 'server-team', city: '测试城市'}}));
  await h.ctx.doGenerateInviteCode();
  assert.deepEqual(JSON.parse(h.calls.at(-1).options.body), {action: 'create', province: '测试省', city: '测试城市', orgName:'测试机构',creationId, monthlyEnabled:false, distributedEmail: 'test@example.invalid'});
  assert.equal(h.ctx.INVITE_CODES.SYNTHETIC_ONLY.projKey, 'server-team');
  assert.equal(h.ctx.PROJECTS['server-team'].workspaceId, 'server-team'); assert.equal(h.closed(), 1);
});

test('admin invitation fields render escaped and distribution failure never updates cards', async () => {
  const h = harness('ops'); h.ctx._authAccept(auth({scope: 'admin', projectKeys: []}));
  h.ctx.INVITE_CODES = {SYNTHETIC_ONLY: {city: '<img src=x>', projKey: 'team-"bad', distributed: true, distributedEmail: '<script>x</script>', usedBy: []}};
  const html = h.ctx.inviteCodeSection();
  assert.doesNotMatch(html, /<img src=x>|<script>x<\/script>/); assert.match(html, /&lt;img/); assert.match(html, /&lt;script/);
  h.input('distEmailInput', 'new@example.invalid');
  h.queue.push(response(409, {ok: false, error: 'conflict', message: '邀请码状态已变化'}));
  await h.ctx.doMarkDistributed('SYNTHETIC_ONLY');
  assert.equal(h.ctx.INVITE_CODES.SYNTHETIC_ONLY.distributedEmail, '<script>x</script>');
  assert.equal(h.nodes.distEmailInput.value, 'new@example.invalid'); assert.equal(h.closed(), 0);
});

async function bootPage(name, session, serverState = {PROJECTS: {}}) {
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '../frontend/manifest.json'), 'utf8'));
  const html = manifest[name].parts.map(file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8')).join('');
  const root = {innerHTML: '', style: {}}, calls = [], disk = new Map(), timers = [], events = {};
  const append = {appendChild() {}, removeChild() {}};
  const bodyClasses = new Set();
  const body = {...append, classList: {toggle(name, force) {const on = force === undefined ? !bodyClasses.has(name) : !!force; if (on) bodyClasses.add(name); else bodyClasses.delete(name); return on;}, contains(name) {return bodyClasses.has(name);}}};
  const ctx = {console: {log() {}, warn() {}}, Date, Math, Promise, JSON, AbortController, TextEncoder, URL, Uint8Array, Blob,
    location: {origin: 'http://localhost', search: '', href: 'http://localhost/'}, navigator: {}, performance: {now: () => Date.now()},
    localStorage: {getItem: key => disk.get(key) || null, setItem: (key, value) => disk.set(key, value), removeItem: key => disk.delete(key)},
    document: {getElementById: id => id === 'root' ? root : null, querySelector: selector => selector === '#root' ? root : null,
      querySelectorAll: () => [], addEventListener() {}, documentElement: {style: {}}, head: append, body: body,
      createElement: () => ({style: {}, classList: {add() {}, remove() {}}, appendChild() {}, setAttribute() {}})},
    setInterval() {}, setTimeout(fn, ms) {timers.push({fn, ms}); return timers.length;}, clearTimeout() {},
    addEventListener(name, fn) {(events[name] ||= []).push(fn);},
    fetch: async (url, options = {}) => {calls.push({url, options}); return url === '/api/auth/session' ? session : options.method === 'POST' ? response(200, {ok: true}) : response(200, serverState);},
  };
  ctx.window = ctx; ctx.globalThis = ctx; vm.createContext(ctx);
  for (const file of ['frontend/shared/kb-materials.js','frontend/shared/sync-feedback.js']) {
    if (!manifest[name].parts.includes(file)) vm.runInContext(fs.readFileSync(path.join(__dirname,'..',file),'utf8'),ctx);
  }
  for (const match of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    if (!/\bsrc=/.test(match[1])) vm.runInContext(match[2], ctx, {filename: name});
  }
  for (let i = 0; i < 40; i++) await Promise.resolve();
  return {ctx, root, calls, disk, timers, events};
}

test('both complete page scripts boot with only a session check, no unauthenticated sync', async () => {
  for (const name of ['index.html', 'ops.html']) {
    const h = await bootPage(name, response(401, {ok: false, error: 'not_authenticated', message: '请登录'}));
    assert.equal(h.ctx._authState, 'anonymous');
    assert.deepEqual(h.calls.map(c => c.url), ['/api/auth/session']);
    assert.match(h.root.innerHTML, name === 'ops.html' ? /管理端登录/ : /有邀请码，注册加入团队/);
  }
});

test('real admin restore and persist keep registry only in memory, never in cache or generic writes', async () => {
  const h = await bootPage('ops.html', response(200, {ok: true, authenticated: true, auth: auth({scope: 'admin', projectKeys: []})}), {
    PROJECTS: {}, USER_PROFILES: {member: {name: '测试', pwd: 'legacy-secret'}}, CITY_ACCOUNTS: {old: {pwd: 'legacy-secret'}},
    INVITE_CODES: {SYNTHETIC_ONLY: {code: 'SYNTHETIC_ONLY', city: '测试', usedBy: []}},
  });
  assert.equal(h.ctx._opsDataReady, true);
  assert.equal(h.ctx.INVITE_CODES.SYNTHETIC_ONLY.city, '测试');
  assert.deepEqual(Object.keys(h.ctx.USER_PROFILES.member), ['name']);
  const cached = JSON.parse(h.disk.get('huixiaozhao_kb_v1'));
  for (const key of ['USER_PROFILES', 'CITY_ACCOUNTS', 'INVITE_CODES']) assert.equal(cached[key], undefined);
  h.ctx.persist(); await flush();
  const writes = h.calls.filter(call => call.options.method === 'POST');
  assert.ok(writes.length);
  for (const call of writes) {
    const body = JSON.parse(call.options.body);
    for (const key of ['USER_PROFILES', 'CITY_ACCOUNTS', 'INVITE_CODES']) assert.equal(body[key], undefined);
    assert.doesNotMatch(call.options.body, /legacy-secret|SYNTHETIC_ONLY/);
  }
});

test('late join response after logout never re-authenticates or changes the active workspace', async () => {
  const h = harness(); h.ctx._authAccept(auth()); h.input('joinInviteCode', 'LATE_SYNTHETIC'); h.input('joinInviteError');
  let resolve; h.queue.push(() => new Promise(r => {resolve = r;}));
  const pending = h.ctx.joinWorkspace(); h.ctx._authForget();
  resolve(response(200, {ok: true, auth: auth({projectKeys: ['team-a', 'team-b'], projKey: 'team-b'})}));
  await pending;
  assert.equal(h.ctx.AUTH, null); assert.equal(h.restored(), 0); assert.equal(h.closed(), 0);
});

test('settings main column exposes joining/switching and escapes authenticated profile labels', async () => {
  const h = await bootPage('index.html', response(401, {ok: false, error: 'not_authenticated', message: '请登录'}));
  h.ctx._authAccept(auth({projectKeys: ['team-a', 'team-b']}));
  h.ctx.PROJECTS = {'team-a': {city: '<City A>'}, 'team-b': {city: '<City A>'}};
  const html = h.ctx.settingsPage({org: '"><script>org</script>', who: '<user>', city: '<City A>'});
  assert.match(html, /通过邀请码加入工作区/); assert.match(html, /切换工作区/);
  assert.match(html, /team-a/); assert.match(html, /team-b/);
  assert.doesNotMatch(html, /<script>org|<user>|<City A>/);
  assert.match(html, /&lt;City A&gt;/);
});

test('member removal uses its authorized API and preserves members if server rejects', async () => {
  const h = harness(); vm.runInContext(read('index', '13'), h.ctx);
  h.ctx._authAccept(auth()); h.ctx.confirm = () => true;
  h.ctx.USER_PROFILES = {peer: {name: '<Peer>', projectKeys: ['team-a'], role: 'member'}, stranger: {name: 'Other', projectKeys: ['team-b']}};
  const html = h.ctx.orgMembersBlock(); assert.match(html, /&lt;Peer&gt;/); assert.doesNotMatch(html, /Other/);
  h.queue.push(response(403, {ok: false, error: 'forbidden', message: '没有移除成员权限'}));
  await h.ctx.removeOrgMember('peer');
  assert.ok(h.ctx.USER_PROFILES.peer);
  assert.equal(h.calls[0].url, '/api/auth/members');
  assert.deepEqual(JSON.parse(h.calls[0].options.body), {action: 'remove', user: 'peer', projKey: 'team-a'});
  assert.equal(h.restored(), 0);
});

function workspaceFixture(h, admin = false) {
  h.ctx._authAccept(auth(admin ? {scope: 'admin', projectKeys: [], projKey: null} : {}));
  h.ctx.PROJECTS = {'team-a': {id: 'team-a', workspaceId: 'team-a', city: '同名城市', org: '单位', who: '用户', topic: '原方向', kb: [], clues: [], stage: 2},
    'team-b': {id: 'team-b', workspaceId: 'team-b', city: '同名城市', org: '其他单位', who: '其他用户', topic: '原方向', kb: [], clues: [], stage: 2}};
  h.ctx.cur = 'team-a'; h.ctx.view = 'knowledge'; h.ctx.toast = () => {};
  h.ctx.render._routed = true; h.ctx.render._serverSynced = true;
}

test('new government direction inherits the root and actual rendering keeps cur on the child', async () => {
  const h = await bootPage('index.html', response(401, {ok: false, message: '请登录'})); workspaceFixture(h);
  h.ctx.doCreateProj();
  const child = h.ctx.cur;
  assert.notEqual(child, 'team-a');
  assert.equal(h.ctx.PROJECTS[child].workspaceId, 'team-a');
  assert.equal(h.ctx._authWorkspaceOf(child), 'team-a');
  h.ctx.render(); assert.equal(h.ctx.cur, child);
  assert.ok(h.ctx.cityKeys().includes(child));
  h.ctx.AUTH.projectKeys.push('team-b'); h.ctx.cur = child;
  assert.equal(h.ctx._projectWorkspaceId(child), 'team-a');
});

test('legacy whole-topic actions never create demands or merge same-city workspaces', async () => {
  for (const action of ['import', 'submit']) {
    const h = await bootPage('index.html', response(401, {ok: false, message: '请登录'})); workspaceFixture(h);
    h.ctx.AUTH.projectKeys.push('team-b');
    h.ctx.PROJECTS.foreign = {id: 'foreign', workspaceId: 'team-b', city: '同名城市', topic: '原方向', isDemand: true};
    h.ctx.REPORTSTATE['team-a'] = {text: '已完成的研判报告', topic: '原方向', phase: 2};
    const before = JSON.stringify(h.ctx.PROJECTS);
    if (action === 'import') h.ctx.importToProject('原方向', '同名城市', '原方向');
    else await h.ctx.submitDemand();
    assert.equal(JSON.stringify(h.ctx.PROJECTS), before, action + ' cannot submit an entire direction');
    assert.equal(h.ctx.cur, 'team-a');
    assert.equal(h.ctx._findExistingDemand('同名城市', '原方向'), null, 'foreign workspace is not reused');
    h.ctx._dedupeDemands(); assert.equal(JSON.stringify(h.ctx.PROJECTS), before, 'history is never deleted by a name heuristic');
  }
});

test('admin derived direction retains the selected workspace and new city root owns itself', async () => {
  const h = await bootPage('ops.html', response(401, {ok: false, message: '请登录'})); workspaceFixture(h, true);
  h.ctx.render = () => {}; h.ctx.renderOpsV2 = () => {}; h.ctx.persist = () => {};
  h.ctx.doCreateProj(); assert.equal(h.ctx.PROJECTS[h.ctx.cur].workspaceId, 'team-a');
  const grandchild = h.ctx.cur; h.ctx.doCreateProj(); assert.equal(h.ctx.PROJECTS[h.ctx.cur].workspaceId, 'team-a');
  assert.equal(h.ctx._projectWorkspaceId(grandchild), 'team-a');
  assert.equal(h.ctx._projectWorkspaceId('team-b'), 'team-b', 'admin does not fall back to null active auth key');
  const input = {value: '新城市'}; h.ctx.document.getElementById = id => id === 'setupCity' ? input : null;
  h.ctx.analysisPage = () => ''; h.ctx.runAnalysisAnim = () => {};
  h.ctx.createProject(); assert.equal(h.ctx.PROJECTS[h.ctx.cur].workspaceId, h.ctx.cur);
});

test('reset clears the actual report-history and tombstone keys on both pages', async () => {
  for (const name of ['index.html', 'ops.html']) {
    const h = await bootPage(name, response(401, {ok: false, message: '请登录'}));
    for (const key of ['hxz_rpt_history', 'HXZ_UPLOAD_TOMBS', 'HXZ_KBCHAT_TOMBS']) h.disk.set(key, 'private-old-data');
    h.ctx._authForget();
    for (const key of ['hxz_rpt_history', 'HXZ_UPLOAD_TOMBS', 'HXZ_KBCHAT_TOMBS']) assert.equal(h.disk.has(key), false, name + ': ' + key);
  }
});

test('government registration and existing-account join identify the invited institution before enabling submission', async () => {
  for (const joining of [false, true]) {
    const h = harness();
    if (joining) h.ctx._authAccept(auth());
    const input = h.input(joining ? 'joinInviteCode' : 'regInviteCode', 'INVITE_FIXTURE');
    const hint = h.input(joining ? 'joinInviteError' : 'regInviteHint');
    const submit = h.input(joining ? 'joinSubmit' : 'registerSubmit');
    h.queue.push(response(200, {ok:true, city:'同名城市', orgName:'<乙园>'}));
    h.ctx.onInviteCodeInput(joining);
    assert.equal(submit.disabled, true);
    await h.timer(300);
    assert.equal(hint.textContent, '邀请码有效，将加入「同名城市 · <乙园>」工作区');
    assert.equal(hint.innerHTML, '');
    assert.equal(submit.disabled, false);
    input.value = ''; h.ctx.onInviteCodeInput(joining);
    assert.equal(submit.disabled, true);
    assert.doesNotMatch(hint.textContent, /乙园/);
    input.value = 'LEGACY';
    h.queue.push(response(200, {ok:true, city:'同名城市'}));
    h.ctx.onInviteCodeInput(joining);
    await h.timer(300);
    assert.equal(hint.textContent, '邀请码有效，将加入「同名城市」原工作区');
    assert.equal(submit.disabled, false);
    assert.deepEqual(h.calls.map(call => call.url), ['/api/auth/invite/validate', '/api/auth/invite/validate']);
  }
});

function dualAuth(active) {
  return auth({scope:'project', projKey:active, projectKeys:['a','b'], role:active==='a'?'owner':'member',
    workspaceLabels:{a:{city:'同名城市',orgName:'甲园'},b:{city:'同名城市',orgName:'<乙园>'}}});
}
function sameCityFixture() {
  const root = id => ({id,workspaceId:id,city:'同名城市',org:id==='a'?'甲园':'<乙园>',topic:'同方向',stage:1,kb:[],clues:[]});
  const a = root('a'), b = root('b');
  a.kb = [{t:'主导产业与产业链',known:[{nature:'base',text:'PRIVATE_A'}]}];
  return {cur:'a',PROJECTS:{a,b,childA:{...root('a'),id:'childA',isDemand:true},childB:{...root('b'),id:'childB',isDemand:true}},
    ORG_WORKSPACES:{b:{projectKey:'b',city:b.city,orgName:b.org}},CITY_BASE_PACKAGES:{'同名城市':'a'},
    KB_CHAT:{'workspace:a':{sessions:[{id:'PRIVATE_A',messages:[]}]},'workspace:b':{sessions:[]}},
    REPORTSTATE:{a:{text:'PRIVATE_A',topic:a.topic}},REPORT_HISTORY:{a:[{text:'PRIVATE_A'}]},UPLOADS:{a:[{name:'PRIVATE_A'}]},
    KB_FILE_CHUNKS:{a:{'PRIVATE_A':[]}},KB_CONFIRMS:{a:{'PRIVATE_A':{}}},PENDING_CONFIRMS:{a:[{text:'PRIVATE_A'}]},
    DEMANDS:[{id:'childA',projKey:'childA',topic:'PRIVATE_A'},{id:'childB',projKey:'childB',topic:'本园需求'}]};
}
test('same-city account keeps only active projects, materials, demands, chats and report data; old union responses remain switchable', async () => {
  const data = sameCityFixture();
  const h = await bootPage('index.html', response(200, {ok:true, authenticated:true, auth:dualAuth('b')}), data);
  const c=h.ctx;
  assert.equal(c.cur,'b');
  assert.deepEqual(Object.keys(c.PROJECTS),['b','childB']);
  assert.deepEqual(Array.from(c.DEMANDS,d=>d.id),['childB']);
  assert.equal(c.kbChatKey('a'),null);
  assert.equal(c.kbChatKey('b'),'workspace:b');
  assert.doesNotMatch(JSON.stringify([c.REPORTSTATE,c.UPLOADS,c.KB_CHAT,c.REPORT_HISTORY,c.KB_FILE_CHUNKS,c.KB_CONFIRMS,c.PENDING_CONFIRMS]),/PRIVATE_A/);
  const settings=c.authWorkspaceBlock();
  assert.match(settings,/甲园/);assert.match(settings,/&lt;乙园&gt;/);assert.doesNotMatch(settings,/<乙园>/);
  assert.match(c.topbar(c.PROJECTS.b),/&lt;乙园&gt;/);
  assert.equal(c.generateKbConclusions('同名城市').industry.known.length,0);
  const saved=c.persist();
  assert.ok(saved.record);
  assert.doesNotMatch(saved.record.body,/PRIVATE_A|ORG_WORKSPACES|CITY_BASE_PACKAGES|clientWorkspace/);
  const cached=JSON.parse(h.disk.get(c.LS_KEY));
  assert.equal(cached.clientWorkspace,'b');assert.doesNotMatch(JSON.stringify(cached),/PRIVATE_A/);
  // Simulate a legacy client which has both roots and a pointer to the wrong one.
  c.PROJECTS.a=data.PROJECTS.a;c.CITY_BASE_PACKAGES=data.CITY_BASE_PACKAGES;
  assert.equal(c.generateKbConclusions('同名城市').industry.known.length,0);
  delete c.PROJECTS.a;
  c.fetch=async (url,options)=>{
    if(url==='/api/auth/workspace'){
      assert.deepEqual(JSON.parse(options.body),{projKey:'a'});
      return response(200,{ok:true,auth:dualAuth('a')});
    }
    return options?.method==='POST'?response(200,{ok:true}):response(200,sameCityFixture());
  };
  assert.equal(await c.switchAuthWorkspace('a'),true);
  assert.equal(c.AUTH.role,'owner');assert.equal(c.cur,'a');
  assert.deepEqual(Object.keys(c.PROJECTS),['a','childA']);
  assert.equal(c.generateKbConclusions('同名城市').industry.known[0].text,'PRIVATE_A');
  assert.doesNotMatch(JSON.stringify(c.DEMANDS),/本园需求/);
});
test('a stale same-account tab cannot overwrite the selected workspace or resend the shared cache on exit', async () => {
  const h=await bootPage('index.html',response(200,{ok:true,authenticated:true,auth:dualAuth('b')}),sameCityFixture());
  const c=h.ctx;
  for(const tag of ['a',undefined]){
    const value=JSON.stringify({...sameCityFixture(),clientUser:c.AUTH.user,clientWorkspace:tag});
    h.disk.set(c.LS_KEY,value);
    for(const listener of h.events.storage||[])listener({key:c.LS_KEY,newValue:value});
    assert.equal(c.restore(),false);
    assert.equal(c.cur,'b');assert.equal(c.PROJECTS.a,undefined);
    assert.doesNotMatch(JSON.stringify([c.REPORTSTATE,c.UPLOADS,c.KB_CHAT,c.DEMANDS]),/PRIVATE_A/);
  }
  c.WORKSPACE_SYNC.pending=null;
  const calls=h.calls.length;
  for(const listener of h.events.pagehide||[])listener();
  assert.equal(h.calls.length,calls);
});
test('a failed pending save keeps the old workspace and its retryable changes', async () => {
  const h=harness();h.ctx._authAccept(dualAuth('a'));
  const pending=h.ctx.workspaceSyncPrepare({PROJECTS:{a:{topic:'未保存'}}});
  h.queue.push(response(503,{ok:false}));
  assert.equal(await h.ctx.switchAuthWorkspace('b'),false);
  assert.deepEqual(h.calls.map(call=>call.url),['/api/sync']);
  assert.equal(h.ctx.AUTH.projKey,'a');
  assert.equal(h.ctx.WORKSPACE_SYNC.pending,pending);
  assert.equal(h.restored(),0);
});

test('a different tab changing the cookie between session check and sync never populates the wrong workspace', async () => {
  const server=sameCityFixture();
  delete server.PROJECTS.b;delete server.PROJECTS.childB;
  const h=await bootPage('index.html', response(200, {ok:true,authenticated:true,auth:dualAuth('b')}),server);
  assert.equal(h.ctx.AUTH.projKey,'b');
  assert.deepEqual(Object.keys(h.ctx.PROJECTS),[]);
  assert.deepEqual(Object.keys(h.ctx.UPLOADS),[]);
  assert.match(h.root.innerHTML,/工作区暂未加载/);
  assert.doesNotMatch(JSON.stringify(Array.from(h.disk.values())),/PRIVATE_A/);
  assert.equal(h.calls.some(call=>call.options.method==='POST'),false);
});

test('the switcher keeps other membership labels when only the selected root is returned', async () => {
  const b=sameCityFixture().PROJECTS.b;
  const h=await bootPage('index.html', response(200,{ok:true,authenticated:true,auth:dualAuth('b')}),{PROJECTS:{b}});
  const html=h.ctx.authWorkspaceBlock();
  assert.match(html,/<option value="a">同名城市 · 甲园<\/option>/);
  assert.match(html,/<option value="b" selected>同名城市 · &lt;乙园&gt;<\/option>/);
  assert.equal(h.ctx.PROJECTS.a,undefined);
});
