'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const srcDir=path.join(__dirname,'../frontend');
function context(side){
  const code=fs.readFileSync(path.join(srcDir,side,side==='index'?'script-02-sections':'script-03-sections','12-tail.js'),'utf8');
  const c={URL};vm.createContext(c);
  vm.runInContext(code.slice(code.indexOf('function escapeChainText('),code.indexOf('function chainMapHtml(')),c);
  return c;
}
function value(overrides){
  return {contract:'chain-assessment-v1',state:'ready',judgment:{contract:'chain-judgment-v3',level:'unknown',status:'unavailable',
    reason:'未取得足以比较本环节实际能力与需求的证据。',action:'补查实际供给、交付状态和具体约束。',confidence:'low',...overrides}};
}
function entry(name){
  return {name,sources:[{id:'S',url:'https://fixture.example/item',quote:'原文提到'+name+'。'}],development_analysis:{grade:'P'},assessment:value()};
}
for(const side of ['index','ops']){
  test(side+' pending-only graph keeps the 1/17/8 grouping, with a single summary and horizontal headings',()=>{
    const c=context(side),groups=['上游','中游','下游'].map((seg,i)=>({seg,nodes:Array.from({length:[1,17,8][i]},(_,k)=>entry('材料'+i+'-'+k))}));
    const evidence={assessment:value({status:'summary'})},before=JSON.stringify(groups);
    const html=c.chainExplorerHtml('电子材料',groups,null,{},[],'partial',evidence);
    assert.equal((html.match(/class="chain-assessment-heading"/g)||[]).length,3);
    for(const group of groups)assert.ok(html.includes('<span>'+group.seg+'</span><small>'+group.nodes.length+' 项</small>'));
    assert.doesNotMatch(html,/vertical-rl|industry-chain-label|实际评价 · 较低把握/);
    assert.match(html,/历史图谱保留/);assert.match(html,/26 个材料节点均未形成强弱结论/);
    assert.match(html,/尚不能评价 <b[^>]*>26<\/b>/);assert.match(html,/补查材料并更新评价/);
    assert.equal((html.match(/class="chain-check-label"/g)||[]).length,26);
    assert.equal((html.match(/data-chain-rating="unknown"/g)||[]).length,26);
    assert.doesNotMatch(html,/data-chain-rating="(weak|mid|strong)"|待评环节：材料/);
    for(const label of ['供货待核','产能待核','需求待核'])assert.ok(html.includes(label));
    assert.equal(JSON.stringify(groups),before);
  });
  test(side+' keeps details and escapes specific missing evidence while hiding repeated placeholder copy',()=>{
    const c=context(side),n=entry('碳化硅衬底');
    n.assessment.judgment.missing=['原文事实','产地和交付记录<img src=a>'];
    const html=c.chainNodeCardHtml(n,'中游',true),main=html.split('<details')[0];
    assert.match(main,/待核实项 · 产地和交付记录&lt;img/);assert.doesNotMatch(html,/<img/);
    assert.doesNotMatch(main,/较低把握|未取得足以比较|补查实际供给/);
    assert.match(html,/研判依据/);assert.match(html,/查看原文与来源/);assert.match(html,/原文提到碳化硅衬底/);
  });
  test(side+' flags forms and generic names, separates missing originals, incomplete review and unverified risk',()=>{
    const c=context(side),tag=n=>c.chainPendingCheck(n,'中游')[0],n=entry('材料甲');
    assert.equal(tag(entry('集成电路企业产品需求信息表')),'表单待核');
    assert.equal(tag(entry('解决方案')),'需细分产品');
    for(const name of ['集成电路企业产品需求信息表','解决方案','终端应用']){
      const form=entry(name);form.status='planned';
      form.assessment.judgment.missing=['已提交的需求明细'];
      const main=c.chainNodeCardHtml(form,'下游',true).split('<details')[0];
      assert.doesNotMatch(main,/已有产品资料|规划培育材料|已提交的需求明细/);
      assert.match(main,/表单资料|泛称待细分/);
    }
    n.development_analysis.delivery_risk=true;
    assert.equal(tag(n),'履约待核');assert.equal(tag({...n,sources:[]}),'原文待补');
    n.development_analysis={evidence_state:'industry_background'};
    assert.equal(tag(n),'行业背景');
    n.assessment.judgment.evaluation_state='review_incomplete';assert.equal(tag(n),'评价未完成');
    n.assessment.judgment.evaluation_state='review_rejected';assert.equal(tag(n),'依据未通过核验');
  });
  test(side+' mixed and empty graphs retain their rating boundaries',()=>{
    const c=context(side),n=entry('材料甲'),rated=entry('材料乙');
    rated.assessment=value({level:'mid',status:'assessed',reason:'有具体约束'});
    const html=c._renderRichChain('电子材料',[{seg:'中游',nodes:[n,rated]}],null,{},[],'partial',{assessment:value({status:'summary'})});
    assert.match(html,/存在短板/);assert.match(html,/chain-unrated-label">尚不能评价/);assert.doesNotMatch(html,/均未形成强弱结论/);
    assert.equal(c.chainAllUnrated([]),false);
    assert.equal(c.chainAllUnrated([{name:'旧材料'}]),false);
  });
}
test('assessment grid keeps the label beside cards and collapses unused columns',()=>{
  const css=fs.readFileSync(path.join(srcDir,'shared/industry-chain.css'),'utf8');
  assert.match(css,/\.chain-assessment-lane\s*\{[^}]*display: grid;[^}]*grid-template-columns: max-content minmax\(0,\s*1fr\)/);
  assert.match(css,/\.chain-assessment-heading\s*\{[^}]*white-space: nowrap;/);
  assert.match(css,/data-chain-mode="assessment"\] \.industry-chain-nodes\s*\{[^}]*repeat\(auto-fit/);
  assert.doesNotMatch(css,/\.industry-chain-row\s*\{[^}]*display:\s*block\s*!important/);
});

for(const side of ['index','ops']){
  const delivery='供货、交付和签收记录',sourcing='供应商分布及采购来源',production='投产时间、实际产量和良率记录',orders='采购方、订单和实际用量';
  function industry(name,missing){
    const n=entry(name);
    n.development_analysis={evidence_state:'industry_background'};
    n.assessment.judgment.missing=missing;
    return n;
  }
  test(side+' 22 pending nodes show lane-specific checks and only prioritize requests already recorded for the node',()=>{
    const c=context(side),evidence={assessment:value({status:'summary'})};
    const groups=['上游','中游','下游'].map((seg,i)=>({seg,nodes:Array.from({length:[3,12,7][i]},(_,k)=>
      industry('材料'+i+'-'+k,[delivery,sourcing,production,orders]))}));
    groups[1].nodes[0].assessment.judgment.missing=[delivery,'产品规格和验证记录'];
    groups[2].nodes[0].assessment.judgment.missing=[delivery];
    groups[2].nodes[1].assessment.judgment.missing=['自定义核查项',orders];
    groups[0].nodes[0].development_analysis={evidence_state:'local_lead'};
    groups[0].nodes[0].assessment.judgment.missing=['生产主体和实际厂址'];
    const before=JSON.stringify(groups);
    const html=c.chainExplorerHtml('电子材料',groups,null,{},[],'partial',evidence);
    const gaps=[...html.matchAll(/class="chain-pending-gap">待核实项 · ([^<]*)</g)].map(m=>m[1]);
    assert.deepEqual(gaps,['生产主体和实际厂址',sourcing,sourcing,'产品规格和验证记录',...Array(11).fill(production),
      delivery,'自定义核查项',...Array(5).fill(orders)]);
    for(const label of ['核对供应商','核对生产','核对采购'])assert.ok(html.includes('class="chain-layout-rating">'+label+'</span>'));
    for(const action of ['查找本地供应商','核实本地生产主体','查找本地采购方'])assert.ok(html.includes(action));
    assert.equal((html.match(/class="chain-check-label">行业背景/g)||[]).length,21);
    assert.equal((html.match(/data-chain-rating="unknown"/g)||[]).length,22);
    assert.match(html,/仅有行业背景/);assert.match(html,/均未形成强弱结论/);
    assert.ok(html.includes([delivery,sourcing,production,orders].join('；')));
    assert.equal(JSON.stringify(groups),before);
  });
  test(side+' ties, small sets, mixed assessments, delivery risks and unspecified lanes keep the original request',()=>{
    const c=context(side),rows=Array.from({length:3},(_,i)=>industry('材料'+i,[delivery,production]));
    assert.equal(c.chainRepeatedGap(rows.slice(1)),undefined);
    assert.equal(c.chainRepeatedGap(rows.concat(rows.map(n=>industry(n.name,[orders])))),undefined);
    assert.equal(c.chainPendingGap(rows[0],'',delivery),delivery);
    rows[0].development_analysis.delivery_risk=true;
    assert.equal(c.chainPendingGap(rows[0],'中游',delivery),delivery);
    const rated=entry('材料乙');rated.assessment=value({level:'mid',status:'assessed',reason:'有具体约束'});
    const html=c._renderRichChain('方向',[{seg:'中游',nodes:rows.concat(rated)}],null,{},[],'partial',{assessment:value({status:'summary'})});
    assert.equal((html.match(/待核实项 · 供货、交付和签收记录/g)||[]).length,3);
  });
  test(side+' supplement errors are counted by text and escaped without implying 26 distinct failures',()=>{
    const c=context(side),timeout='公开检索达到时间预算，未完成的部分保留待核';
    const errors=Array.from({length:24},(_,i)=>({code:'timeout-'+i,message:timeout})).concat('未取得原文',{message:'未取得原文'});
    const before=JSON.stringify(errors),render=errors=>c.chainLayoutMetaHtml({nodeResearch:{status:'partial',errors}},'partial',22,0);
    const html=render(errors);
    assert.match(html,/错误记录 26 条/);assert.match(html,/同文合并，原始记录 26 条/);
    assert.equal((html.match(/<li>/g)||[]).length,2);
    assert.ok(html.includes(timeout+' · 出现 24 次'));assert.ok(html.includes('未取得原文 · 出现 2 次'));
    assert.equal(JSON.stringify(errors),before);
    const extra=render(['<svg>','<svg>',{code:'__proto__'},null]);
    assert.match(extra,/&lt;svg&gt; · 出现 2 次/);assert.doesNotMatch(extra,/<svg>/);
    assert.match(extra,/__proto__ · 出现 1 次/);assert.match(extra,/未提供错误说明 · 出现 1 次/);
  });
  test(side+' new original and city-related counts preserve explicit zero and suppress inconsistent totals',()=>{
    const c=context(side);
    const render=coverage=>c.chainLayoutMetaHtml({nodeResearch:{status:'partial',coverage:{total:22,...coverage}}},'partial',22,0);
    for(const [new_originals,city_related_originals] of [[0,0],[17,0],[22,8]]){
      const html=render({new_originals,city_related_originals});
      assert.ok(html.includes('命中新原文 '+new_originals+' 项 · 其中含本地线索 '+city_related_originals+' 项'));
      assert.match(html,/本地关联不代表实际供货/);
    }
    for(const wrong of [{},{total:23,new_originals:6},{new_originals:23},{new_originals:-1},{new_originals:1.5},{new_originals:'2'}]){
      assert.doesNotMatch(render(wrong),/命中新原文|其中含本地线索/);
    }
    for(const city_related_originals of [undefined,-1,1.5,3,'2']){
      assert.doesNotMatch(render({new_originals:2,city_related_originals}),/其中含本地线索/);
    }
  });
}
