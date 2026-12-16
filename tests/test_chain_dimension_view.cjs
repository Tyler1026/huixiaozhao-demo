'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const root=path.join(__dirname,'../frontend');
const labels=['产业基础','技术成熟度','商业交付','履约风险','供给充足度'];
const source=(id,quote,pdf_page)=>({id,quote,pdf_page,url:'https://fixture.example/annual.pdf',
  title:'年度报告',published_at:'2024-02-15'});
const identity=source('p1','甲公司与当地企业乙公司的业务关联。',3);
const product=source('p2','材料甲的产品交付披露，仍需核对后续进展。',27);
const assessment=(level='unknown')=>({contract:'chain-assessment-v1',state:'ready',judgment:{
  contract:'chain-judgment-v3',level,status:level==='unknown'?'pending':'assessed',evaluation_state:'review_rejected',
  scope:'local',evidence_ids:level==='unknown'?[]:['p2'],missing:['同口径的供需比较数据'],premises:level==='unknown'?[]:[
    {role:'operation',evidence_id:'p2',statement:product.quote,quote:product.quote,source:product}]}});
function sample(level){
  return {name:'材料甲',assessment:assessment(level),sources:[product],
    development_analysis:{evidence_state:'industry_background',reason:'仅有行业背景'},
    dimension_assessment:{contract:'chain-dimensions-v1',sources:[identity,product],rows:[
      {key:'enterprise',label:'产业基础',status:'lead',text:'有关联业务，实际厂址待核。',evidence_ids:['p1']},
      {key:'technology',label:'技术成熟度',status:'unknown',text:'无引文的虚假肯定',evidence_ids:[]},
      {key:'delivery',label:'商业交付',status:'supported',text:'披露过小批量交付，持续供货能力待核。',evidence_ids:['p1','p2']},
      {key:'risk',label:'履约风险',status:'risk',text:'请按披露时点核实履约风险。',evidence_ids:['p2']},
      {key:'supply',label:'供给充足度',status:'unknown',evidence_ids:[]}
    ]}};
}
function render(c,nodes){
  return c.chainExplorerHtml('方向',[{seg:'中游',nodes}],null,{},[],'partial',{assessment:assessment()});
}
for(const folder of ['index/script-02-sections','ops/script-03-sections']){
  const src=fs.readFileSync(path.join(root,folder,'12-tail.js'),'utf8'),c={URL};
  vm.createContext(c);
  vm.runInContext(src.slice(src.indexOf('function escapeChainText('),src.indexOf('function chainMapHtml(')),c);
  test(folder+' both cards prioritize qualified evidence, with five traceable dimensions in details',()=>{
    const n=sample(),before=JSON.stringify(n);
    const layout=c.chainLayoutNodeHtml(n,0,true,'中游'),card=c.chainNodeCardHtml(n,'中游',true),drawer=c.chainLayoutDetailHtml(n,0);
    for(const html of [layout,card.split('<details')[0],drawer]){
      for(const text of ['本地线索','有关联业务，实际厂址待核。','披露过小批量交付，持续供货能力待核。','请按披露时点核实履约风险。'])assert.ok(html.includes(text),text);
      assert.doesNotMatch(html,/仅有行业背景|依据未通过核验|无引文的虚假肯定/);
    }
    assert.doesNotMatch(layout,/<details|<a /);
    assert.match(layout,/data-chain-rating="unknown"/);assert.match(layout,/综合待核/);
    assert.match(card,/judgment-unknown/);assert.match(drawer,/chain-dimension-details" open/);
    for(const html of [card,drawer]){
      const section=html.match(/<details class="chain-dimension-details"[^>]*>([\s\S]*?)<\/details>/)[1];
      for(const text of [...labels,'原文 1、2','PDF 页码：3','PDF 页码：27',identity.quote,product.quote])assert.ok(section.includes(text),text);
      assert.equal((section.match(/<blockquote>/g)||[]).length,2);
      assert.equal((section.match(/href="https:\/\/fixture.example\/annual.pdf"/g)||[]).length,2);
    }
    assert.equal(JSON.stringify(n),before);
  });
  test(folder+' metrics count nodes separately from overall ratings, including nodes with only dimension sources',()=>{
    const unknown=sample(),rated=sample('weak'),empty=sample();
    unknown.sources=[];empty.dimension_assessment.sources=[];
    const html=render(c,[unknown,rated,empty]);
    assert.match(html,/>2<\/strong><span>分项有线索或依据/);
    assert.match(html,/>1<\/strong><span>已有综合评级/);
    assert.match(html,/>3<\/strong><span>有原文的节点/);
    assert.match(html,/综合 · 明显薄弱/);assert.match(html,/data-chain-rating="weak"/);
    assert.match(html,/judgment-weak/);
    assert.doesNotMatch(c.chainLayoutDetailHtml(unknown,0),/尚无同时包含有效链接/);
    assert.doesNotMatch(c.chainNodeCardHtml(unknown,'中游',true),/缺少可核查原文/);
    assert.equal(c.chainLayoutInfo(unknown).assessed,false);
  });
  test(folder+' missing links, partial citations, conflicting records and duplicate rows cannot support a claim',()=>{
    for(const change of [
      d=>d.sources.pop(), d=>d.sources[1]={...product,url:'javascript:alert(1)'},d=>d.sources[1]={...product,quote:'  '},
      d=>d.sources.push({...product,quote:'冲突文本'}),d=>d.rows[0].evidence_ids=[],d=>d.rows[0].status='unknown',
      d=>d.rows[0].label='产业基础',d=>d.rows.push({...d.rows[0]}),d=>d.rows[0].status='__proto__'
    ]){
      const n=sample(),d=n.dimension_assessment;
      d.rows=[d.rows[2]];change(d);
      const card=c.chainNodeCardHtml(n,'中游',true),drawer=c.chainLayoutDetailHtml(n,0);
      for(const html of [card,drawer,c.chainLayoutNodeHtml(n,0,true,'中游')]){
        assert.doesNotMatch(html,/小批量交付|javascript:|chain-dimension-details" open/);
      }
      assert.match(drawer,/五维核查 · 暂无可核查依据/);
      assert.equal(c.chainDimensionView(n).active.length,0);
      assert.match(render(c,[n]),/>0<\/strong><span>分项有线索或依据/);
    }
  });
  test(folder+' dimension excerpts, page labels, source titles and displayed explanations are escaped',()=>{
    const n=sample(),d=n.dimension_assessment;
    d.sources[0]={...identity,title:'<img src=x>',pdf_page:'<i>',quote:'<script>bad</script>'};
    d.rows[0].text='<svg onload=bad>';
    const html=render(c,[n]);
    assert.match(html,/&lt;svg/);assert.match(html,/&lt;script/);assert.match(html,/&lt;img/);assert.match(html,/&lt;i&gt;/);
    assert.doesNotMatch(html,/<img|<script|<svg|<i>/);
  });
  test(folder+' historical graphs keep their original layout without fabricated five-part summaries',()=>{
    const legacy=sample();delete legacy.dimension_assessment;
    const html=render(c,[legacy]);
    assert.doesNotMatch(html,/五维核查|分项有线索或依据|已有综合评级|chain-dimension-/);
    assert.match(html,/仅有行业背景/);
  });
}
