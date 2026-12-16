'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const {setup,gate,cache,clone,topic,fn}=require('./chain_v2_fixture.cjs');
const source=fs.readFileSync(path.join(__dirname,'../frontend/index/script-02-sections/12-tail.js'),'utf8');
const full=['一、基础','二、产业链','三、招引方向','四、企业画像','五、实施建议']
  .map(title=>title+'\n核对产品规格和生产进度，暂不判断当地供需强弱。').join('\n');
const turn=()=>new Promise(setImmediate);

function environment({phase=2,status='reviewed',finish='stop',failSave=false,holdSave=false}={}){
  const e=setup('index'),{c,events}=e,state=c.REPORTSTATE.p;
  const save=gate(),saving=gate(),transport=c.fetch,host={};
  const area={},body={},sequence=[];
  Object.assign(c,{PENDING_CONFIRMS:{},buildKBCorpus:()=>[],kbSearch:()=>[],curOnbPrefs:()=>({}),
    reportClientFingerprint:async()=> 'client-input-version',parsePendingItems:()=>[{text:'核实厂址',status:'pending'}],
    setReportAreaHtml(el,text){el.innerHTML=text;},
    document:{getElementById:id=>({industryRunHost:host,reportArea:area,reportContent:body})[id]||null}});
  for(const name of ['fullReportConfirmation','topicReportMarkup','reportMaterialIdentity','reportJobForTopic',
    'reportRunBanner','refreshReportRunUi','reportStreamMetadataEvent','reportStateStamp','reportTopicStamp',
    'topicOperationStamp','touchTopicPending','isCompleteTopicReport','updateReportBusy','triggerReport']){
    vm.runInContext(fn(source,name),c);
  }
  state.phaseByTopic={[topic]:1};
  state.pendingByTopic={[topic]:[{text:'确认方向',status:'edited',editedText:'限定项目范围'}]};
  c.fetch=async(url,init)=>{
    const request=JSON.parse(init.body);
    if(url==='/api/sync'){
      sequence.push('sync');
      if(events.posts.length===1){
        saving.resolve();
        if(holdSave)await save.promise;
        if(failSave)return {ok:false,status:503};
      }
      return transport(url,init);
    }
    sequence.push(request.purpose);
    if(request.purpose==='chain_map')return transport(url,init);
    assert.equal(request.purpose,phase===1?'topic_draft':'topic_full');
    const wire=[{type:'research.complete',analysis:{composition:{status}}},
      {choices:[{delta:{content:full}}]},{choices:[{delta:{},finish_reason:finish}]}];
    return {ok:true,text:async()=>wire.map(row=>'data: '+JSON.stringify(row)).join('\n\n')};
  };
  return {...e,sequence,save,saving,state,host};
}

for(const status of ['reviewed','limited'])test('confirmed '+status+' report starts one graph after the cloud save without blocking reading',async()=>{
  const e=environment({holdSave:true,status}),{c,state,events}=e,model=gate();e.setModelGate(model);
  const report=c.triggerReport(2);
  assert.match(c.reportRunBanner(c.P()),/自动生成产业链图谱/);
  await e.saving.promise;
  assert.equal(events.models,0);
  e.save.resolve();
  await report;
  await turn();
  assert.deepEqual(e.sequence,['sync','topic_full','sync','chain_map']);
  assert.equal(events.posts[1].REPORTSTATE.p.aiReportByTopic[topic],full);
  assert.equal(c.window._reportGenerating,false);
  assert.equal(state.aiReportByTopic[topic],full);
  assert.equal(events.requests[0].sourceIdentity,c.savedEvidenceIdentity('p',topic));
  assert.match(c.reportRunBanner(c.P()),/产业链图谱生成中/);
  assert.match(c.chainMapHtml(c.P()),/aria-busy="true"/);
  assert.equal(await c.requestChainGeneration(),false);
  assert.equal(events.models,1);
  model.resolve();await turn();
  assert.ok(c.currentEvidenceChain(topic));
  assert.equal(c.reportRunBanner(c.P()),'');
  for(let i=0;i<3;i++)assert.match(c.chainMapHtml(c.P()),/核级换热器/);
  assert.equal(events.models,1);
});

test('a draft, missing confirmations, a truncated stream and a failed report sync never dispatch a graph',async()=>{
  const draft=environment({phase:1});
  await draft.c.triggerReport(1);
  assert.match(draft.c.chainMapHtml(draft.c.P()),/自动生成产业链图谱/);
  assert.doesNotMatch(draft.c.chainMapHtml(draft.c.P()),/requestChainGeneration/);
  await draft.c.triggerReport(2);await turn();
  assert.deepEqual(draft.sequence,['sync','topic_draft','sync']);
  for(const options of [{finish:'length'},{failSave:true}]){
    const e=environment(options);
    await e.c.triggerReport(2);await turn();
    assert.equal(e.events.models,0);
    assert.equal(e.c.reportRunBanner(e.c.P()),'');
  }
});

test('a graph failure keeps the accepted report and previous cache, displays no stale nodes and allows a manual retry',async()=>{
  const e=environment(),{c,state}=e,old=cache(e);
  e.setModelFailure({status:503,body:{}});
  await c.triggerReport(2);await turn();
  assert.equal(state.aiReportByTopic[topic],full);
  assert.equal(state.phaseByTopic[topic],2);
  assert.ok(!state.partialByTopic?.[topic]);
  assert.deepEqual(clone(state.chainByTopic),old);
  assert.equal(c.currentEvidenceChain(topic),null);
  assert.doesNotMatch(c.chainMapHtml(c.P()),/已有图谱/);
  assert.match(c.chainMapHtml(c.P()),/重试生成图谱/);
  e.setModelFailure(null);
  assert.equal(await c.requestChainGeneration(),true);
  assert.ok(c.currentEvidenceChain(topic));
  assert.equal(e.events.models,2);
});

test('switching workspace during save still dispatches only for the original saved report',async()=>{
  const e=environment({holdSave:true}),{c,events}=e;
  const report=c.triggerReport(2);await e.saving.promise;
  c.PROJECTS.other={city:'湖州市',topic:'其他方向'};c.REPORTSTATE.other={};c.cur='other';
  e.save.resolve();await report;await turn();
  assert.equal(events.models,1);
  assert.equal(events.requests[0].projectKey,'p');
  assert.equal(events.requests[0].topic,topic);
  assert.equal(events.requests[0].city,'闵行区');
  assert.ok(c.currentEvidenceChain(topic,'p'));
  assert.deepEqual(c.REPORTSTATE.other,{});
  assert.equal(c.reportRunBanner(c.P()),'');
});

test('account, report version or material changes before cloud acknowledgment cancel automatic dispatch',async()=>{
  for(const change of [c=>c._authEpoch++,c=>c.REPORTSTATE.p.tsByTopic[topic]++,c=>c.PROJECTS.p.kb.push({known:['新资料']})]){
    const e=environment({holdSave:true});
    const report=e.c.triggerReport(2);await e.saving.promise;
    change(e.c);e.save.resolve();await report;await turn();
    assert.equal(e.events.models,0);
  }
});

test('late graph results cannot overwrite a newer same-topic job or clear its progress',async()=>{
  const e=environment(),{c,state}=e,first=gate(),second=gate();
  state.phaseByTopic[topic]=2; // The earlier request is for a saved full report.
  e.setModelGate(first);
  const previous=c.requestChainGeneration();await turn();
  state.phaseByTopic[topic]=1; // A new confirmed draft supersedes that report.
  e.setModelGate(second);
  await c.triggerReport(2);await turn();
  assert.equal(e.events.models,2);
  first.resolve();assert.equal(await previous,false);
  assert.match(c.reportRunBanner(c.P()),/图谱生成中/);
  second.resolve();await turn();
  assert.equal(state.chainEvidenceByTopic[topic].reportText,full);
  assert.equal(c.reportRunBanner(c.P()),'');
});
