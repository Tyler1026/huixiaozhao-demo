const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
function harness(){
  const c={AUTH:{scope:'admin'},Date,Math,Promise,Number,JSON,window:{},setInterval(){},setTimeout,clearTimeout,
    localStorage:{getItem:()=>null,setItem(){}},toast(){},render(){},rrStatusBadge:()=>'',
    openModal:(title,body,footer)=>{c.modal={title,body,footer};},closeModal(){c.modal=null;}};
  c.window=c;vm.createContext(c);
  for(const name of ['03.js','05.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../frontend/ops/script-03-sections',name),'utf8'),c);
  c.REPORT_REQUESTS=[{id:'rrold',engine:'full-v1',province:'浙江省',city:'湖州市',ts:10,status:'draft_ready'},
    {id:'rrkeep',engine:'full-v1',province:'浙江省',city:'湖州市',ts:20,status:'done',files:[{kind:'full'}]}];
  return c;
}
test('default list hides archived tasks and exposes recovery with no generation controls',()=>{
  const c=harness();c.REPORT_REQUESTS[0].archived=true;c.REPORT_REQUESTS[0].archiveVersion=1;
  let html=c.rrPanel();assert.ok(!html.includes('data-report-id="rrold"'));assert.ok(html.includes('data-report-id="rrkeep"'));
  c._rrShowArchived=true;html=c.rrPanel();assert.ok(html.includes('恢复任务'));assert.ok(!html.includes('补全未完成章节'));assert.ok(!html.includes('data-report-id="rrkeep"'));
});
test('modal captures exact identity and state and refuses completed reports',async()=>{
  const c=harness();c.openReportArchive('rrkeep');assert.equal(c.modal,undefined);
  c.openReportArchive('rrold');assert.ok(c.modal.body.includes('湖州市'));assert.ok(c.modal.body.includes('rrold'));
  let sent;c.fetch=async(url,o)=>{sent={url,body:JSON.parse(o.body)};return {ok:true,json:async()=>({ok:true,requests:[{...c.REPORT_REQUESTS[0],archived:true,archiveVersion:1}]})};};
  await c.submitReportArchive({disabled:false});assert.equal(sent.url,'/api/report-archive');
  assert.equal(sent.body.items[0].city,'湖州市');assert.equal(sent.body.items[0].ts,10);assert.equal(sent.body.items[0].version,0);
  assert.equal(c.REPORT_REQUESTS[0].archived,true);assert.equal(c.modal,null);
  c._rrMergeRequests([{...c.REPORT_REQUESTS[0],archived:false,archiveVersion:0}]);assert.equal(c.REPORT_REQUESTS[0].archived,true);
  c._rrMergeRequests([{...c.REPORT_REQUESTS[0],archived:false,archiveVersion:2}]);assert.equal(c.REPORT_REQUESTS[0].archived,false);
});
test('failed operation never optimistically hides a report',async()=>{
  const c=harness();c.openReportArchive('rrold');c.fetch=async()=>({ok:false,json:async()=>({ok:false,message:'stale'})});
  await c.submitReportArchive({disabled:false});assert.equal(c.REPORT_REQUESTS[0].archived,undefined);assert.ok(c.modal);
});
