'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = file => fs.readFileSync(path.join(__dirname, '..', 'frontend', file), 'utf8');
const section = source('ops/script-03-sections/17.js');
const scanner = section.slice(section.lastIndexOf('function opsEntDomains('), section.lastIndexOf('function opsEntPushModal('));
function setup(entity, projects) {
  const ctx = {PROJECTS:projects, REPORTSTATE:{}, OPS_ENT:[entity], document:{getElementById:()=>null},
    persist(){}, renderOpsV2(){}, toast(){}, ragItemText:item=>item.text};
  vm.createContext(ctx);
  vm.runInContext(source('shared/industry-demands.js') + '\n' + scanner, ctx);
  return ctx;
}

function direct(title='生物制药滤器企业招引', description='希望对接工厂核查交付能力。') {
  return {demandContract:'industry-demand-v1', demandOrigin:'direct', isDemand:true, city:'甲区',
    demandTitle:title, topic:title, demandSpec:{title,description}, clues:[]};
}
function report(focus) {
  return {...direct(), demandOrigin:'report', selectedPriority:{focus}, sourcePriorityKey:'priority-' + focus};
}
function keys(e) {return Array.from(e.matches, m=>m.projKey);}

test('same literal tag finds the direct and selected-report requests, never their sibling or a new clue', () => {
  const e = {name:'示例企业', tags:['生物制药滤器','色谱填料']};
  const ctx = setup(e, {title:direct(), description:direct('制药设备招引','需要生物制药滤器及色谱填料。'),
    report:report('生物制药滤器'), unrelated:report('实验室离心机'), workspace:{...direct(),isDemand:false}});
  const before = JSON.stringify(ctx.PROJECTS);
  ctx.opsEntScanAll();
  assert.deepEqual(keys(e), ['title','description','report']);
  assert.equal(e.matches[0].matchBasis, 'direct_demand_literal');
  assert.equal(e.matches[0].matchTerm, '生物制药滤器');
  assert.equal(e.matches[2].matchBasis, 'selected_demand_literal');
  assert.ok(e.matches.every(m=>m.verificationStatus==='pending' && m.pushed===false));
  assert.equal(JSON.stringify(ctx.PROJECTS), before);
});

test('only explicit saved title or description counts, never conditions, report, inherited knowledge or contacts', () => {
  const e = {tags:['生物制药滤器']};
  const unrelated = direct('色谱原料', '寻找色谱填料。');
  Object.assign(unrelated.demandSpec, {conditions:'生物制药滤器', contactName:'生物制药滤器'});
  unrelated.kb = [{known:[{text:'缺失生物制药滤器'}]}];
  const ctx = setup(e, {unrelated, emptyTitle:direct('','需要生物制药滤器'), emptyBody:direct('生物制药滤器','  '),
    malformed:{...direct(),demandSpec:null}, invalidContract:{...unrelated,demandContract:''}});
  ctx.REPORTSTATE.unrelated = {text:'缺失生物制药滤器'};
  ctx.opsEntScanOne(0, true);
  assert.deepEqual(keys(e), []);
});

test('direct candidate terms can come from a specific business, product direction, or tag', () => {
  for (const e of [{kind:'生产生物制药滤器'}, {gap:'制药行业·生物制药滤器'}, {tags:['生物制药滤器']}]) {
    const ctx = setup(e, {a:direct(), unrelated:direct('生物医药产业', '寻找生物制药工厂。')});
    ctx.opsEntScanOne(0, true);
    assert.deepEqual(keys(e), ['a']);
  }
});

test('company name, notes, pending AI fields, broad sectors and separate field fragments do not create direct candidates', () => {
  const projects = {a:direct('生物医药产业补链', '寻找生物制药滤器企业，进行工程验证。')};
  for (const e of [
    {name:'生物制药滤器公司', note:'生物制药滤器', contact:'生物制药滤器'},
    {tags:['企业','生物医药','生物制药','工程验证','产业补链']},
    {kind:'生物制药滤器', aiEvidence:{kind:{status:'pending'}}},
    {tags:['生物制药滤器'], aiEvidence:{tags:{status:'pending'}}},
    {kind:'生物制药', gap:'滤器', tags:[null, {}, 0, '']},
  ]) {
    setup(e, projects).opsEntScanOne(0, true);
    assert.deepEqual(keys(e), []);
  }
});

test('explicit exclusions override the title, Latin acronyms do not match inside other identifiers', () => {
  const e = {tags:['生物制药滤器','PEM']};
  const ctx = setup(e, {excluded:direct('生物制药滤器领域','本轮不考虑生物制药滤器。'),
    similar:direct('PEMFC 系统'), exact:direct('制氢设备','寻找适合的 pem 供应商。')});
  ctx.opsEntScanOne(0, true);
  assert.deepEqual(keys(e), ['exact']);
});

test('manually added product tags remain usable alongside unverified AI tags', () => {
  const e = {tags:['生物制药滤器','色谱填料'], aiEvidence:{tags:{status:'pending',value:['生物制药滤器']}}};
  const ctx = setup(e, {suggested:direct(), manual:direct('色谱填料')});
  ctx.opsEntScanOne(0, true);
  assert.deepEqual(keys(e), ['manual']);
});

test('single and global scans leave linked-only files and their original project history untouched', () => {
  const e = {linkedOnly:true, tags:['生物制药滤器'], status:'manual', matches:[],
    demandLinks:[{source:'manual_entry',projectKey:'a',city:'甲区',verificationStatus:'requested'}]};
  const before = JSON.stringify(e);
  const ctx = setup(e, {a:direct(), b:direct(), otherCity:{...direct(),city:'乙区'}});
  ctx.opsEntScanOne(0);
  ctx.opsEntScanAll();
  assert.equal(JSON.stringify(e), before);
});

test('rescanning keeps authoritative delivery status and matches per exact project, including same-city siblings', () => {
  const m = {projKey:'a',city:'甲区',pushed:true,verificationStatus:'completed',verificationOutcome:'further_contact'};
  const demandLinks = ['a','b'].map(projectKey=>({projectKey,city:'甲区',source:'resource',pushed:true,
    verificationStatus:'completed',verificationOutcome:'further_contact'}));
  const e = {tags:['生物制药滤器'],matches:[m],demandLinks};
  const before = JSON.stringify([m,demandLinks]);
  const ctx = setup(e, {a:direct(), b:direct(), c:direct(), other:{...direct(),city:'乙区'}});
  let message;
  ctx.toast = value => {message = value;};
  ctx.opsEntScanAll();
  assert.match(message, /2 条待核需求线索/);
  ctx.opsEntScanOne(0, true);
  assert.deepEqual(keys(e), ['a','c','other']);
  assert.equal(JSON.stringify([e.matches[0],e.demandLinks]), before);
  assert.equal(e.status,'pushed');
  assert.deepEqual(Array.from(e.matches.slice(1), x=>[x.city,x.pushed]), [['甲区',false],['乙区',false]]);
});

test('claiming never uses the origin, city or existing manual project as a new opportunity', () => {
  const e = {name:'甲企业', region:'苏州市', tags:['客户录入','苏州市','光刻胶'],
    demandLinks:[{projectKey:'original',source:'manual_entry',pushed:false}]};
  const ctx = setup(e, {original:direct('光刻胶'), other:direct('光刻胶'), city:direct('苏州市客户录入'),
    archived:{...direct('光刻胶'),archived:true}, deleted:{...direct('光刻胶'),deleted:true},
    failed:{...direct('光刻胶'),submissionState:'failed'}, reportCity:report('苏州市')});
  ctx.opsEntScanOne(0,true);
  assert.deepEqual(keys(e), ['other']);
});
