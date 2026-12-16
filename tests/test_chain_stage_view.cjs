'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');

for(const view of ['index/script-02-sections','ops/script-03-sections']){
  const s=fs.readFileSync(path.join(__dirname,'../frontend',view,'12-tail.js'),'utf8');
  const c={URL};vm.createContext(c);
  vm.runInContext(s.slice(s.indexOf('function escapeChainText('),s.indexOf('function chainMapHtml(')),c);
  const record={id:'s',quote:'湖州市某厂的碳化硅衬底已正式量产。',url:'https://fixture.example/record'};
  function node(state){
    return {name:'碳化硅衬底',sources:[record],research_status:'ready',development_analysis:{
      status:'analyzed',grade:state==='supported'?'A':'P',evidence_ids:['s'],evidence_state:state,
      reason:'记录 <img onerror=alert(1)>',action:'核实交付进度'}};
  }

  test(view+' a supported stage does not upgrade the strength rating',()=>{
    const n=node('supported');n.development_analysis.delivery_risk=true;
    for(const html of [c.chainLayoutNodeHtml(n,0),c.chainLayoutDetailHtml(n,0)]){
      assert.match(html,/已有运行支撑/);assert.match(html,/履约风险待核/);
      assert.match(html,/专项补查完成/);assert.match(html,/尚不能评价/);
      assert.match(html,/&lt;img/);assert.doesNotMatch(html,/<img|暂定 A/);
    }
    n.development_analysis.evidence_ids=['other'];
    assert.doesNotMatch(c.chainLayoutNodeHtml(n,0),/已有运行支撑|核实交付进度/);
  });
  test(view+' unknown stage distinguishes local lead, background, incomplete work and failed review',()=>{
    for (const [key,label] of Object.entries({local_lead:'本地线索待核',industry_background:'仅有行业背景',
      review_failed:'阶段核验未通过',incomplete:'阶段分析未完成',missing:'缺少原文'})){
      const n=node(key);
      n.research_status='deferred';
      const html=c.chainLayoutNodeHtml(n,0);
      assert.ok(html.includes(label));assert.match(html,/未开展专项补查/);
      assert.doesNotMatch(html,/暂定 P|履约风险待核|补查完成/);
    }
    const old=node(undefined);
    assert.match(c.chainLayoutNodeHtml(old,0),/历史阶段待核/);
    assert.doesNotMatch(c.chainLayoutNodeHtml(old,0),/已正式量产.*建议核查/);
    assert.match(c.chainLayoutDetailHtml(old,0),/历史图谱/);
  });
  test(view+' overall retrieval and per-node checks are separately reported',()=>{
    const meta={researchStatus:'pending',publicResearch:{status:'city_package'},onlineSupplement:{status:'ready'},
      nodeResearch:{status:'partial',coverage:{total:6,completed:2,existing:1,deferred:1,incomplete:2}}};
    const html=c.chainLayoutMetaHtml(meta,'partial',6,0);
    for(const text of ['城市材料已读取','整体联网检索完成','补查完成 2 项','沿用依据 1 项','尚未补查 1 项','补查不完整 2 项'])assert.ok(html.includes(text));
    assert.doesNotMatch(html,/本轮检索不完整/);
  });
}
