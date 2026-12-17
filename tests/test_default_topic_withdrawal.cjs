'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {fn} = require('./chain_v2_fixture.cjs');
const read = path => fs.readFileSync(require('node:path').join(__dirname, '..', 'frontend', path), 'utf8');
const tail = read('index/script-02-sections/12-tail.js');
const code = ['escapeChainText', 'demandSubmissionState', 'isMainProject', 'confirmDeleteProject', 'doDeleteProject']
  .map(name => fn(tail, name)).concat(read('shared/industry-demands.js'), read('index/docking-workspace.js')).join('\n');
function boot(origin) {
  const city = '湖州市', topic = city + '主导产业补链招引';
  const root = {id:'root', workspaceId:'root', city, topic, kb:['智库原件']};
  const child = {id:'child', city, topic, workspaceId:'root', parentProjectKey:'root',
    demandContract:'industry-demand-v1', isDemand:true, submissionState:'submitted',
    demandOrigin:origin, demandTitle:origin==='direct' ? topic : '材料验证合作'};
  if(origin==='report') child.sourceProjectKey = 'root';
  const c = {PROJECTS:{root,child}, REPORTSTATE:{root:{text:'母报告'},child:{text:'子快照'}},
    DOCK_LOGS:{child:[]}, DEMANDS:[{id:'receipt',projKey:'child'}], cur:'child', view:'home',
    cityKeys:()=>Object.keys(c.PROJECTS), writes:0, persist(){c.writes++}, render(){},
    openModal(title,body){c.dialog=body}, closeModal(){}, toast(msg){c.msg=msg}};
  c.window=c;
  vm.runInNewContext(code,c);
  return c;
}
for(const origin of ['direct','report']) test('default topic: withdraw only the submitted '+origin+' child',()=>{
  const c=boot(origin), child=c.PROJECTS.child;
  assert.equal(c.isMainProject('child'),false);
  assert.match(c.dockingDemandRemovalHtml('child',child),/撤回需求/);
  c.confirmDeleteProject('child');
  assert.ok(c.dialog.includes(child.demandTitle));
  assert.match(c.dialog,/保留/);
  assert.equal(c.writes,0);
  c.doDeleteProject('child');
  assert.deepEqual(Object.keys(c.PROJECTS),['root']);
  assert.equal(c.REPORTSTATE.root.text,'母报告');
  assert.equal(c.REPORTSTATE.child,undefined);
  assert.equal(c.DEMANDS.length,0);
  assert.equal(c.writes,1);
  assert.equal(c.cur,'root');
  assert.deepEqual(Array.from(c.DELETED_PROJECTS),['child']);
});
test('an explicit workspace root stays protected even after a topic change',()=>{
  const c=boot('report');
  c.PROJECTS.root.topic='半导体电子材料补链';
  assert.equal(c.isMainProject('root'),true);
  c.doDeleteProject('root');
  assert.equal(c.writes,0);
  assert.deepEqual(c.PROJECTS.root.kb,['智库原件']);
});
test('default title alone never exempts a legacy city anchor or an unbound record from protection',()=>{
  const c=boot('direct');
  for(const patch of [{isDemand:false},{parentProjectKey:'other'},{workspaceId:'child'},{id:'湖州市'},{submissionState:'pending'}]){
    const row={...c.PROJECTS.child,...patch};
    c.PROJECTS.child=row;
    assert.equal(c.isMainProject('child'),true);
    c.PROJECTS.child=boot('direct').PROJECTS.child;
  }
  delete c.PROJECTS.root;
  assert.equal(c.isMainProject('child'),true);
});
