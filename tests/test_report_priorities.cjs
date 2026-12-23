'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const context={URL};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/shared/report-priorities.js'),'utf8'),context);
const read=(state,topic='方向甲')=>JSON.parse(JSON.stringify(context.reportAnalyticalPriorities(state,topic)));
test('reviewed project followup renders with explicit boundary and can be selected',()=>{
  const data=fixture(),row=data.researchByTopic.方向甲.analysis.priorities[0];
  row.opportunity_type='project_followup';row.scope='project';
  const suggestion=read(data)[0];
  assert.equal(suggestion.opportunityLabel,'项目跟进');
  assert.match(suggestion.opportunityBoundary,/不表示已确认采购/);
  assert.equal(suggestion.scope,'project');assert.equal(suggestion.sources.length,1);
  row.state='pending_review';assert.equal(read(data).length,1);
});
function fixture(){
  const priority=(focus,ids)=>({focus,state:'reviewed_inference',scope:'industry',comparison:'全国行业口径，不能推断本地供应。',reason:'原文披露了实际需求与供给约束。',action:'核实当地采购需求和供应主体。',evidence_ids:ids,missing:['本地供需数据']});
  return {aiReportByTopic:{方向甲:'报告正文'},researchByTopic:{方向甲:{topic:'方向甲',reportText:'报告正文',analysis:{contract:'topic-report-analysis-v2',priorities:[priority('产品甲',['a']),priority('产品乙',['b','a'])]},sources:[{id:'a',url:'https://example.gov.cn/a',quote:'产品甲的实际原文。',title:'来源甲',archived:true,archive_retrieved_at:'2026-10-17',pdf_page:3},{id:'b',url:'https://example.gov.cn/b',quote:'产品乙的实际原文。'}]}}};
}
test('displays every reviewed priority from its exact report without inventing rank or score',()=>{
  const state=fixture(),before=JSON.stringify(state),rows=read(state);
  assert.deepEqual(rows.map(x=>x.focus),['产品甲','产品乙']);
  assert.equal(rows[0].scopeLabel,'行业共性，非本地缺失');
  assert.equal(rows[0].sources[0].pdf_page,3);assert.equal(rows[0].sources[0].archived,true);
  assert.equal(rows[0].sources[0].archive_retrieved_at,'2026-10-17');
  assert.equal(rows[0].score,undefined);assert.equal(rows[0].rank,undefined);
  assert.equal(JSON.stringify(state),before);
  rows[0].sources[0].quote='changed';assert.equal(read(state)[0].sources[0].quote,'产品甲的实际原文。');
});
test('no fixed maximum and no fallback to current topic, old action cards, or graph nodes',()=>{
  const state=fixture(),meta=state.researchByTopic.方向甲;
  meta.analysis.priorities.push(...Array.from({length:4},(_,i)=>({...meta.analysis.priorities[0],focus:'追加产品'+i})));
  assert.equal(read(state).length,6);
  meta.analysis.priorities=[];state.topic='方向甲';state.actionItemsByTopic={方向甲:[{gap:'无出处旧卡'}]};state.chainByTopic={方向甲:[{nodes:[{name:'无出处节点',level:'weak'}]}]};
  assert.deepEqual(read(state),[]);
});
test('a different topic or changed report cannot inherit stale analytical priorities',()=>{
  for(const change of [s=>s.researchByTopic.方向甲.topic='方向乙',s=>s.researchByTopic.方向甲.reportText='旧正文',s=>delete s.aiReportByTopic.方向甲,s=>delete s.researchByTopic]){
    const state=fixture();change(state);assert.deepEqual(read(state),[]);
  }
  assert.deepEqual(read(fixture(),'方向乙'),[]);
});
test('a proposal, unrecognized scope, unsupported contract, or incomplete argument is not promoted',()=>{
  for(const change of [r=>r.state='pending_review',r=>r.scope='unknown',r=>r.focus='',r=>r.action='',r=>r.comparison='',r=>r.reason='']){
    const state=fixture();change(state.researchByTopic.方向甲.analysis.priorities[0]);assert.deepEqual(read(state).map(x=>x.focus),['产品乙']);
  }
  const state=fixture();state.researchByTopic.方向甲.analysis.contract='legacy';assert.deepEqual(read(state),[]);
});
test('all cited evidence must resolve to a nonempty source with a safe URL',()=>{
  for(const sourceChange of [s=>s.quote='',s=>s.url='javascript:alert(1)',s=>s.url='https://user:pass@example.com',s=>s.id='other',s=>s.url='https://']){
    const state=fixture();sourceChange(state.researchByTopic.方向甲.sources[0]);assert.deepEqual(read(state),[]);
  }
  const state=fixture();state.researchByTopic.方向甲.analysis.priorities[0].evidence_ids=['a','missing'];assert.deepEqual(read(state).map(x=>x.focus),['产品乙']);
});
test('ambiguous source ids are rejected, repeated citation ids are counted once',()=>{
  const state=fixture(),meta=state.researchByTopic.方向甲;
  meta.analysis.priorities[0].evidence_ids=['a','a'];assert.equal(read(state)[0].sources.length,1);
  meta.sources.push({...meta.sources[0],quote:'冲突原文'});assert.deepEqual(read(state),[]);
});
test('planned development remains a distinct reviewed opportunity with the same source requirements',()=>{
  const state=fixture(),rows=state.researchByTopic.方向甲.analysis.priorities;rows[0].opportunity_type='planned_development';
  const before=JSON.stringify(state),result=read(state);
  assert.equal(result[0].opportunity_type,'planned_development');assert.equal(result[0].opportunityLabel,'规划培育');
  assert.equal(result[1].opportunity_type,'constraint');assert.equal(result[1].opportunityLabel,'约束补链');
  assert.equal(JSON.stringify(state),before);
  rows[0].state='pending_review';assert.equal(read(state).length,1);
  rows[0].state='reviewed_inference';rows[0].evidence_ids=['missing'];assert.equal(read(state).length,1);
});
test('all opportunity types retain their reviewed evidence requirements and distinct labels',()=>{
  const kinds={constraint:'约束补链',planned_development:'规划培育',capability_collaboration:'产业协作',validation_collaboration:'联合验证'};
  for(const [kind,label] of Object.entries(kinds)){
    const state=fixture(),row=state.researchByTopic.方向甲.analysis.priorities[0];row.opportunity_type=kind;
    assert.equal(read(state)[0].opportunityLabel,label);assert.equal(read(state)[0].opportunity_type,kind);
    if(kind!=='constraint')assert.match(read(state)[0].opportunityBoundary,/不表示/);
    row.evidence_ids=['missing'];assert.equal(read(state).some(value=>value.focus==='产品甲'),false);
    row.evidence_ids=['a'];row.state='pending_review';assert.equal(read(state).some(value=>value.focus==='产品甲'),false);
  }
});
test('legacy current-topic text is accepted only without a topic entry and with exact metadata text',()=>{
  const state=fixture();state.topic='方向甲';state.text='报告正文';delete state.aiReportByTopic.方向甲;
  assert.equal(read(state).length,2);
  state.aiReportByTopic.方向甲='';assert.equal(read(state).length,0);
  delete state.aiReportByTopic.方向甲;state.text='不同原文';assert.equal(read(state).length,0);
  state.text='报告正文';state.topic='方向乙';assert.equal(read(state).length,0);
});

test('a public invitation keeps its own basis and anonymous tasks never become cards',()=>{
  const state=fixture(),analysis=state.researchByTopic.方向甲.analysis;
  const row=analysis.priorities[0];
  Object.assign(row,{opportunity_type:'planned_development',basis_type:'public_direction'});
  row.public_references={[row.evidence_ids[0]]:{focus:row.focus.trim(),issuer:'市科技局',section:{quote:'  二、下一步工作举措'}}};
  analysis.technical_listings=[{...row,focus:'匿名项目',status:'pending_verification'}];
  const cards=read(state);
  assert.equal(cards[0].opportunityLabel,'公开招引方向');
  assert.equal(cards[0].basis_type,'public_direction');
  assert.equal(cards[0].publicContext,'市科技局 · 二、下一步工作举措');
  assert.match(cards[0].opportunityBoundary,/核实/);
  assert.doesNotMatch(cards[0].opportunityBoundary,/依据正式规划/);
  assert.ok(!cards.some(card=>card.focus==='匿名项目'));
});
