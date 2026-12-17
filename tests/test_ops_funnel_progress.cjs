'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
const path=require('node:path');
const fs=require('node:fs');
const vm=require('node:vm');
const {fn}=require('./chain_v2_fixture.cjs');
const read=file=>fs.readFileSync(path.resolve(__dirname,'../frontend',file),'utf8');
const projectSource=read('ops/script-03-sections/17.js');
const funnelSource=read('ops/script-03-sections/12-tail.js');
const program=[
  ...['_authEscape','opsDemandResults','opsDemandSpecificationHtml','statCell'].map(n=>fn(projectSource,n)),
  ...['funnelReviewSamePriorityKey','showFunnelPyramid','_clueTombKey','isClueDeleted'].map(n=>fn(funnelSource,n)),
  read('shared/_clueNameKey.js'),read('shared/_isReusableClueId.js'),read('shared/docking-actions.js'),
  read('ops/funnel-progress.js'),read('ops/docking-receiving.js')
].join('\n');

function boot(){
  const name='甲材料',id='f_review_0123456789abcdef0123';
  const evidence=[{id:'s1',quote:'甲材料提供专用滤膜',urls:['https://example.org/doc']}];
  const company={name,deliveredClueId:id,evidence,ranking_score:82,fit_score:82,ranking_status:'ai_inference'};
  const clue={id,name,status:'ops_rec',sourceResourceId:null,evidence:structuredClone(evidence),
    review:{scope:'human_match_review_pending',actor:'tester',at:100,product:{evidenceId:'s1',quote:evidence[0].quote,urls:evidence[0].urls.slice()},
            demand:{anchorId:'d:1',quote:'需引入专用滤膜供应商'}}};
  const funnel={evidence_contract:'saved-excerpts-v1',companies:[company],projectKey:'p',topic:'材料供应商',pushedNames:[name],pushed:true};
  const p={id:'p',city:'湖州市',topic:funnel.topic,isDemand:true,submissionState:'submitted',clues:[clue],stage:4,funnel};
  const output={};
  const c={PROJECTS:{p},REPORTSTATE:{},DEMANDS:[],DOCK_LOGS:{},OPS_ENT:[],KB_CONFIRMS:{},PENDING_CONFIRMS:{},UPLOADS:{},
    OPS_UI:{demands:{city:'',query:'',status:'all'}},__opsProjOpen:{p:true},URL,
    demandDisplayProject:(_key,p)=>p,projStages:()=>[],stageNameOf:()=>'匹配中',stageOptions:()=>'',renderStageLog:()=>'',
    opsEmpty:()=>'<empty>',opsDate:()=>'',funnelEvidenceLinks:()=>'',openModal:(_title,body)=>{output.graph=body;},
    document:{getElementById:()=>null,createElement:()=>({}),body:{appendChild:node=>{output.graph=node.innerHTML;}},head:{appendChild(){}}},
    fetch:()=>assert.fail('render issued a request'),persist:()=>assert.fail('render saved state')};
  c.window=c;vm.createContext(c);vm.runInContext(program,c);
  return {c,p,clue,company,funnel,progress:()=>c.opsFunnelProgress('p',p),chart(){c.showFunnelPyramid('p');return output.graph;}};
}
const request=(status,outcome)=>({id:'v',contract:'docking-action-v1',status,outcome});
for(const [status,outcome,label,column] of [
  [null,null,'未申请核验','unrequested'],['requested',null,'已申请核验','processing'],
  ['processing',null,'核验中','processing'],['needs_info',null,'核验待补充','processing'],
  ['completed','further_contact','具备进一步对接条件','completed'],
  ['completed','not_suitable','暂不适配本条需求','completed'],
  ['completed','insufficient','现有材料无法形成结论','completed']
])test('demand and ranking detail share the saved status '+label,()=>{
  const {c,p,clue,progress,chart}=boot();
  if(status)clue.verificationRequest=request(status,outcome);
  const snapshot=JSON.stringify(p);
  const {totals,rows}=progress();
  assert.equal(totals.delivered,1);assert.equal(totals[column],1);
  assert.equal(totals.unrequested+totals.processing+totals.completed,1);
  assert.ok(rows[0].label.includes(label));
  for(const html of [c.opsDemandResults(),chart()]){
    assert.ok(html.includes(rows[0].label));assert.ok(html.includes('投资意向仍需独立核实'));
    assert.doesNotMatch(html,/待核候选|已确认投资意向<\/strong>|投资意向已确认/);
  }
  assert.equal(JSON.stringify(p),snapshot);
});

for (const [name,mutate] of [
  ['same name in another demand',e=>{e.c.PROJECTS.other={clues:e.p.clues};e.p.clues=[];}],
  ['changed project binding',e=>{e.funnel.projectKey='other';}],
  ['changed priority',e=>{e.funnel.sourcePriorityKey='["industry","a"]';e.p.sourcePriorityKey='["industry","b"]';}],
  ['changed report',e=>{e.funnel.reportRequestId='a';e.clue.reportRequestId='b';}],
  ['same name owned by a resource',e=>{e.clue.sourceResourceId='ent';}],
  ['same name owned by a customer',e=>{e.clue.source='manual_entry';}],
  ['new delivery id missing from project',e=>{e.company.deliveredClueId='no-such-id';}],
  ['non-unique delivery id',e=>{e.p.clues.push({...e.clue});}],
  ['deleted clue',e=>{e.c.DELETED_CLUES=['p::@甲材料'];}],
  ['changed name with same id',e=>{e.clue.name='乙材料';}],
  ['old name-only receipt',e=>{delete e.company.deliveredClueId;delete e.clue.review;}],
  ['old candidate has a different quote',e=>{delete e.company.deliveredClueId;e.company.evidence[0].quote='甲材料其他产品';}],
  ['old candidate has a different URL',e=>{delete e.company.deliveredClueId;e.company.evidence[0].urls=['https://example.org/other'];}],
  ['old candidate has an extra URL',e=>{delete e.company.deliveredClueId;e.company.evidence[0].urls.push('https://example.org/extra');}],
  ['old review has no reviewer',e=>{delete e.company.deliveredClueId;delete e.clue.review.actor;}],
  ['old reference has no delivery list',e=>{delete e.company.deliveredClueId;delete e.funnel.pushedNames;}],
  ['old clue has no server review id',e=>{delete e.company.deliveredClueId;e.clue.id='clue_manual_1';}]
])test('does not copy a decision to the funnel for '+name,()=>{
  const e=boot();e.clue.verificationRequest=request('completed','further_contact');mutate(e);
  assert.equal(e.progress().totals.delivered,0);
  assert.doesNotMatch(e.chart(),/具备进一步对接条件|已推送 0 家|已推送 ·/);
});

test('legacy delivery requires a reviewed product original and receipt',()=>{
  const {company,clue,chart}=boot();delete company.deliveredClueId;
  clue.verificationRequest=request('completed','insufficient');assert.match(chart(),/核验完成 · 现有材料无法形成结论/);
  delete company.ranking_status;company.fit_score=null;assert.match(chart(),/核验完成 · 现有材料无法形成结论/);
  company.fit_score=70;assert.match(chart(),/核验完成 · 现有材料无法形成结论/);
});
test('skip reasons survive the graph and the actual push confirmation text',()=>{
  const {company,chart,c}=boot();
  for(const [reason,label] of [['duplicate','同名已跳过'],['removed','已移除']]){
    company.skipReason=reason;
    assert.ok(chart().includes(label+' · 未推送'));assert.doesNotMatch(chart(),/已推送 0 家/);
  }
  const message=c.opsFunnelPushMessage({added:[],skipped:['a','b','c'],skipReasons:{a:'duplicate',b:'removed'},deliveredClueIds:{c:'id'}});
  assert.match(message,/本次未新增推送，同名跳过 1 家，已移除 1 家，此前已推送 1 家/);
  assert.doesNotMatch(message,/已推送 0 家/);
});
test('customer entry before and after requesting verification keeps provenance and safe source',()=>{
  const {c,p}=boot();
  const entry={id:'clue_manual_01',name:'乙材料',kind:'晶圆 <x>',region:'湖州',reason:'客户说明 <img>',source:'manual_entry',sourceURL:'https://example.org/abc?a=1&b=2'};
  p.clues.push(entry);
  c.OPS_UI.demands.query='乙材料';
  const before=c.opsDemandResults();
  assert.match(before,/客户手工录入 · 未申请核验/);
  assert.doesNotMatch(before,/verification-status-p-clue_manual_01/);
  entry.verificationRequest=request('requested');
  const after=c.opsDemandResults();
  assert.doesNotMatch(after,/客户手工录入 · 未申请核验/);
  assert.match(after,/verification-status-p-clue_manual_01/);
  for(const html of [before,after]){
    assert.match(html,/晶圆 &lt;x&gt;/);assert.match(html,/区域　湖州/);assert.match(html,/客户说明 &lt;img&gt;/);
    assert.match(html,/rel="noopener noreferrer" href="https:\/\/example.org\/abc\?a=1&amp;b=2"/);
    assert.equal(html.split('查看客户提供的来源').length-1,1);
  }
  for(const url of ['javascript:alert(1)','data:text/html,abc','https://name:secret@example.org','file:///tmp/x','relative']){
    entry.sourceURL=url;assert.match(c.opsDemandResults(),/来源链接不可用/);assert.ok(!c.opsDemandResults().includes(url));
  }
});
test('project search includes a folded AI candidate and excludes unsubmitted or hidden clues',()=>{
  const {c,p,funnel}=boot();
  c.PROJECTS.other={...p,id:'other',funnel:null,clues:[]};
  for(let i=2;i<=10;i++)funnel.companies.push({name:'厂家'+i,fit:'具体业务'+i});
  assert.doesNotMatch(c.opsDemandResults(),/具体业务10/);
  c.OPS_UI.demands.query='厂家10';
  const result=c.opsDemandResults();
  assert.match(result,/data-demand-project-key="p"/);assert.match(result,/具体业务10/);
  assert.doesNotMatch(result,/data-demand-project-key="other"/);
  p.submissionState='pending';assert.equal(c.opsDemandResults(),'<empty>');
  p.submissionState='submitted';c.OPS_UI.demands.query='隐藏';
  p.clues.push({id:'shadow',name:'隐藏',status:'ai_scan'});assert.equal(c.opsDemandResults(),'<empty>');
});
test('AI candidates, resource matches and verification totals remain independent',()=>{
  const {c,p,clue}=boot();clue.verificationRequest=request('completed','not_suitable');
  const record={id:'ent',matches:[{projKey:'p',pushed:true}]};
  c.OPS_ENT=[record,{...record,id:'derived',linkedOnly:true}];
  const stats={};c.statCell=(name,total)=>{stats[name]=total;return '';};
  c.opsDemandResults();
  assert.equal(stats['已推送待核资源'],'1条');assert.equal(stats['候选待核'],'0条');
  assert.ok(Object.entries(stats).some(([key,n])=>key.includes('AI 漏斗候选')&&n==='1家'));
  record.matches[0].clueId=clue.id;c.opsDemandResults();
  assert.equal(stats['已推送待核资源'],'0条');
  record.matches[0].clueId='another';c.opsDemandResults();
  assert.equal(stats['已推送待核资源'],'1条');
  delete record.matches[0].clueId;
  p.clues.push({...clue,id:'resource',sourceResourceId:'ent'});c.opsDemandResults();
  assert.equal(stats['已推送待核资源'],'0条');
});
