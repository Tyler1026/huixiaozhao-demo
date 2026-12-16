'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const {setup,topic,cache,fn}=require('./chain_v2_fixture.cjs');
const read=file=>fs.readFileSync(path.resolve(__dirname,'../frontend',file),'utf8');
const turn=()=>new Promise(setImmediate);

test('explicit draft supersedes stale failures and cached maps, including direct calls',async()=>{
  for(const flags of [{phaseByTopic:{[topic]:1},phase:2},{phaseByTopic:{[topic]:'1'}},{phase:1}]){
    const e=setup('index'),{c,events}=e,rs=c.REPORTSTATE.p;
    cache(e);Object.assign(rs,flags);
    assert.equal(c.currentEvidenceChain(topic),null);
    rs.chainStatusByTopic[topic]='failed';rs.chainErrorByTopic={[topic]:'旧报告失败'};
    const html=c.chainMapHtml(c.P());
    assert.match(html,/确认待办事项/);
    assert.doesNotMatch(html,/requestChainGeneration|旧报告失败/);
    assert.equal(await c.requestChainGeneration(),false);
    assert.equal(await c.generateChainFromReport(topic,null,c.P().city,true),false);
    assert.equal(events.posts.length,0);assert.equal(events.models,0);
  }
});

test('legacy reports have no phase and an explicit full phase overrides the active project phase',async()=>{
  for(const flags of [{},{phase:1,topic:'其他方向'},{phase:1,phaseByTopic:{[topic]:2}}]){
    const {c,events}=setup('index');
    Object.assign(c.REPORTSTATE.p,flags);
    assert.equal(await c.requestChainGeneration(),true);
    assert.equal(events.models,1);
  }
});

test('retry deadline aborts the pending input upload, releases progress and permits a fresh retry',async()=>{
  const {c,events}=setup('index'),transport=c.fetch;
  c.REPORTSTATE.p.phaseByTopic={[topic]:2};
  let expire,signal;
  c.setTimeout=(fn,ms)=>{if(ms===480000)expire=fn;return 1;};
  c.fetch=(url,init)=>{
    assert.equal(url,'/api/sync');
    signal=init.signal;
    return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));
  };
  const pending=c.requestChainGeneration();await turn();
  assert.equal(signal.aborted,false);
  expire();assert.equal(await pending,false);
  assert.equal(signal.aborted,true);assert.equal(events.models,0);
  assert.match(c.chainMapHtml(c.P()),/超时/);assert.doesNotMatch(c.chainMapHtml(c.P()),/aria-busy="true"/);
  c.fetch=transport;
  assert.equal(await c.requestChainGeneration(),true);assert.equal(events.models,1);
});

const full=['一、基础','二、产业链','三、招引方向','四、企业画像','五、实施建议']
  .map(title=>title+'\n核对产品规格和生产进度，暂不判断当地供需强弱。').join('\n');

function fullStorage(rejected){
  const e=setup('index'),{c,events}=e,state=c.REPORTSTATE.p;
  state.phaseByTopic={[topic]:1};
  state.pendingByTopic={[topic]:[{text:'核实厂址',status:'confirmed'}]};
  state.chainStatusByTopic={[topic]:'failed'};
  c.persist(); // The stale draft remains in storage after quota is exceeded.
  c.localStorage.setItem=()=>{throw new Error('QuotaExceededError');};
  Object.assign(c,{AUTH:{user:'test'},_authState:'ready',KB_UNLOCKED:{},DOCK_LOGS:[],KB_CHAT:{},
    KB_CHAT_TOMBS:{},REPORT_HISTORY:{},CITY_BASE_PACKAGES:{},RESET_GEN:0,_slimUploads:()=>({}),
    PENDING_CONFIRMS:{},buildKBCorpus:()=>[],kbSearch:()=>[],curOnbPrefs:()=>({}),
    reportClientFingerprint:async()=>'current',setReportAreaHtml(){},
    document:{getElementById:id=>id==='reportArea'?{}:null}});
  vm.runInContext(read('shared/sync-feedback.js'),c);
  vm.runInContext(fn(read('index/script-02-sections/14-part-00.js'),'persist'),c);
  const source=read('index/script-02-sections/12-tail.js');
  for(const name of ['fullReportConfirmation','topicReportMarkup','reportMaterialIdentity','reportJobForTopic',
    'reportRunBanner','refreshReportRunUi','reportStreamMetadataEvent','reportStateStamp','reportTopicStamp',
    'topicOperationStamp','touchTopicPending','isCompleteTopicReport','updateReportBusy','triggerReport']){
    vm.runInContext(fn(source,name),c);
  }
  const transport=c.fetch;
  c.fetch=async(url,init)=>{
    if(url==='/api/sync'&&events.posts.length===1&&rejected){
      events.posts.push(JSON.parse(init.body));return {ok:true,json:async()=>({ok:true,rejected:true})};
    }
    if(JSON.parse(init.body).purpose!=='topic_full')return transport(url,init);
    const wire=[{choices:[{delta:{content:full}}]},{choices:[{delta:{},finish_reason:'stop'}]}];
    return {ok:true,text:async()=>wire.map(row=>'data: '+JSON.stringify(row)).join('\n\n')};
  };
  return e;
}

for(const rejected of [false,true])test('full local storage uses latest report for sync, server rejected='+rejected,async()=>{
  const {c,events,storage}=fullStorage(rejected);
  await c.triggerReport(2);await turn();
  assert.equal(JSON.parse(storage.state).REPORTSTATE.p.phaseByTopic[topic],1);
  const posted=events.posts[1].REPORTSTATE.p;
  assert.equal(posted.aiReportByTopic[topic],full);assert.equal(posted.phaseByTopic[topic],2);
  assert.equal(posted.chainStatusByTopic,undefined);
  assert.equal(events.models,rejected?0:1);
  if(rejected){
    assert.match(events.toasts.at(-1),/仅在当前页面.*云端保存未确认/);
    assert.doesNotMatch(events.toasts.join(' '),/已保存在本机|产业研判报告已保存/);
    assert.equal(JSON.parse(c.WORKSPACE_SYNC.pending.body).REPORTSTATE.p.aiReportByTopic[topic],full);
  }else{
    assert.ok(events.toasts.includes('产业研判报告已保存'));
    assert.equal(c.REPORTSTATE.p.chainEvidenceByTopic[topic].reportText,full);
  }
});
