const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/ops/sync-poll.js'),'utf8');
function fixture({disk=new Map(),status='running',hidden=false}={}){
  const calls=[],timers=new Map(),events={};let tick=100000,renders=0,restores=0,merged=0,id=0;
  class Clock extends Date {static now(){return tick;}}
  const c={AUTH:{scope:'admin',user:'fixture-admin'},_authEpoch:1,_opsDataReady:true,_opsSyncVersion:'v1',
    RESET_GEN:'g1',REPORT_REQUESTS:[{id:'rrfixture',status}],opsTab:'reports',_rrEngineHealth:null,
    Date:Clock,Math,Promise,JSON,
    document:{hidden,addEventListener(name,fn){events[name]=fn;}},
    localStorage:{getItem:key=>disk.get(key)||null,setItem:(key,value)=>disk.set(key,value)},
    setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout(id){timers.delete(id);},
    addEventListener(name,fn){events[name]=fn;},
    renderOpsV2(){renders++;},_rrFlushOutbox(){},
    _rrMergeRequests(rows){merged++;return rows[0]?.done===2;},
    restoreFromServer(cb){restores++;c._opsSyncVersion='v2';cb(true);return Promise.resolve(true);},
    _authJson(url){calls.push(url);return Promise.resolve({ok:true,version:'v1',changed:false,requests:[{id:'rrfixture',status,done:2}],resetGen:'g1',engineConfigured:true});}};
  c.window=c;vm.createContext(c);vm.runInContext(source,c);
  return {c,calls,timers,events,disk,advance(ms){tick+=ms;},counts:()=>({renders,restores,merged})};
}
test('unchanged workspace fetches only small progress, keeps report execution untouched',async()=>{
  const h=fixture();await h.c.opsSyncPoll(true);
  assert.deepEqual(h.calls,['/api/admin/sync-status?since=v1']);
  assert.equal(h.counts().restores,0);assert.equal(h.counts().merged,1);
  assert.equal([...h.timers.values()].at(-1).ms,15000);
  assert.equal(h.c.REPORT_REQUESTS[0].status,'running');
});
test('paused/configuration/finished work uses slow checks, not extra full sync loops',async()=>{
  for(const status of ['paused','failed','done','cancelled']){
    const h=fixture({status});await h.c.opsSyncPoll(true);
    assert.equal([...h.timers.values()].at(-1).ms,60000);
    assert.equal(h.counts().restores,0);
  }
});
test('hidden page does not poll data; returning triggers immediate authenticated check',async()=>{
  const h=fixture({hidden:true});await h.c.opsSyncPoll(true);assert.equal(h.calls.length,0);
  h.c.document.hidden=false;h.events.visibilitychange();await h.c.OPS_SYNC.pending;
  assert.equal(h.calls.length,1);
});
test('version change refreshes one compact snapshot; same-version progress does not',async()=>{
  const h=fixture();h.c._authJson=url=>{h.calls.push(url);return Promise.resolve({ok:true,version:'v2',changed:true,requests:[],resetGen:'g1'});};
  await h.c.opsSyncPoll(true);assert.equal(h.counts().restores,1);
});
test('overlapping ticks share one request and stale response after account switch is ignored',async()=>{
  const h=fixture();let resolve;
  h.c._authJson=url=>{h.calls.push(url);return new Promise(r=>resolve=r);};
  const first=h.c.opsSyncPoll(true),second=h.c.opsSyncPoll(true);assert.equal(first,second);assert.equal(h.calls.length,1);
  h.c._authEpoch++;h.c.AUTH={scope:'admin',user:'other-admin'};h.c.opsSyncReset();
  resolve({ok:true,version:'v2',changed:true,requests:[],resetGen:'g1'});await first;
  assert.deepEqual(h.counts(),{renders:0,restores:0,merged:0});
});
test('transient errors preserve current data and back off before another request',async()=>{
  const h=fixture();h.c._authJson=()=>Promise.reject(new Error('offline'));
  await h.c.opsSyncPoll(true);assert.equal(h.c._opsDataReady,true);assert.equal(h.c.REPORT_REQUESTS[0].status,'running');
  assert.equal([...h.timers.values()].at(-1).ms,30000);
  await h.c.opsSyncPoll(true);assert.equal([...h.timers.values()].at(-1).ms,60000);
});

test('a failed changed-version download remains eligible for retry with backoff',async()=>{
  const h=fixture();h.c._authJson=()=>Promise.resolve({ok:true,version:'v2',changed:true,requests:[],resetGen:'g1'});
  h.c.restoreFromServer=cb=>{cb(false);return Promise.resolve(false);};
  await h.c.opsSyncPoll(true);
  assert.equal(h.c._opsDataReady,true);assert.equal(h.c._opsSyncVersion,'v1');
  assert.equal([...h.timers.values()].at(-1).ms,30000);
});
test('multiple tabs yield high frequency polling to a single lease owner',async()=>{
  const disk=new Map(),a=fixture({disk}),b=fixture({disk});
  await a.c.opsSyncPoll(true);await b.c.opsSyncPoll(true);
  a.calls.length=0;b.calls.length=0;a.advance(15000);b.advance(15000);
  await a.c.opsSyncPoll(false);await b.c.opsSyncPoll(false);
  assert.equal(a.calls.length+b.calls.length,1);
});
test('pending writes, anonymous and government sessions do not start admin polling',async()=>{
  const h=fixture();h.c.WORKSPACE_SYNC={pending:true};await h.c.opsSyncPoll(true);assert.equal(h.calls.length,0);
  h.c.WORKSPACE_SYNC.pending=false;h.c.AUTH=null;await h.c.opsSyncPoll(true);assert.equal(h.calls.length,0);
  h.c.AUTH={scope:'user',user:'member'};await h.c.opsSyncPoll(true);assert.equal(h.calls.length,0);
});
