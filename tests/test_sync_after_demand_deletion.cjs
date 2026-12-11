'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function boot({server={PROJECTS:{root:{kb:['original']}}},readOk=true,status=403}={}){
 const calls=[],cached={clientUser:'huzhou',DELETED_PROJECTS:['qa'],PROJECTS:{root:{kb:['original'],deletedTopics:['QA']}}};
 const c={AUTH:{user:'huzhou',scope:'project',projKey:'root',projectKeys:['root']},_authEpoch:1,
  DELETED_PROJECTS:['qa'],LS_KEY:'test',localStorage:{getItem:()=>JSON.stringify(cached),setItem:(_k,v)=>Object.assign(cached,JSON.parse(v))},
  setTimeout:()=>1,clearTimeout(){},fetch:async(_url,options)=>{
   calls.push(options.method==='POST'?JSON.parse(options.body):'GET');
   if(options.method!=='POST')return {ok:readOk,status:readOk?200:403,json:async()=>server};
   const body=JSON.parse(options.body),ok=!body.DELETED_PROJECTS.length;
   return {ok,status:ok?200:status,json:async()=>ok?{ok:true}:{ok:false,message:'没有该工作区的访问权限'}};
  }};
 c.window=c;vm.createContext(c);vm.runInContext(fs.readFileSync('frontend/shared/sync-feedback.js','utf8'),c);
 c.workspaceSyncNotice=()=>{};
 return {c,calls,cached,record:c.workspaceSyncPrepare(cached)};
}
test('already deleted child does not block the next topic cleanup or restore removed data',async()=>{
 const h=boot();assert.equal(await h.c.workspaceSyncSend(h.record),true);
 assert.equal(h.calls.length,3);assert.equal(h.calls[1],'GET');
 assert.deepEqual(h.calls[2].DELETED_PROJECTS,[]);
 assert.deepEqual(h.calls[2].PROJECTS,{root:{kb:['original'],deletedTopics:['QA']}});
 assert.deepEqual(Array.from(h.c.DELETED_PROJECTS),[]);
 assert.deepEqual(h.cached.DELETED_PROJECTS,[]);assert.equal(h.c.WORKSPACE_SYNC.pending,null);
});
test('a child still present on the server keeps its deletion command and pending edits',async()=>{
 const h=boot({server:{PROJECTS:{root:{},qa:{workspaceId:'root'}}}});
 assert.equal(await h.c.workspaceSyncSend(h.record),false);assert.equal(h.calls.length,2);
 assert.deepEqual(Array.from(h.c.DELETED_PROJECTS),['qa']);assert.equal(h.c.WORKSPACE_SYNC.pending,h.record);
});
test('failed read or revoked workspace cannot discard deletion commands',async()=>{
 for(const options of [{readOk:false},{server:{PROJECTS:{foreign:{}}}}]){
  const h=boot(options);assert.equal(await h.c.workspaceSyncSend(h.record),false);
  assert.equal(h.calls.length,2);assert.deepEqual(Array.from(h.c.DELETED_PROJECTS),['qa']);
 }
});
test('foreign project data and other HTTP errors cannot be hidden by this retry',async()=>{
 const h=boot();let data=JSON.parse(h.record.body);data.PROJECTS.qa={workspaceId:'foreign'};h.record.body=JSON.stringify(data);
 assert.equal(await h.c.workspaceSyncSend(h.record),false);assert.equal(h.calls.length,2);
 const other=boot({status:500});assert.equal(await other.c.workspaceSyncSend(other.record),false);assert.equal(other.calls.length,1);
});
test('an account change while reading never retries or alters current session state',async()=>{
 const h=boot();const fetch=h.c.fetch;h.c.fetch=async(url,options)=>{const response=await fetch(url,options);if(options.method!=='POST')h.c._authEpoch++;return response;};
 assert.equal(await h.c.workspaceSyncSend(h.record),false);assert.equal(h.calls.length,2);
 assert.deepEqual(Array.from(h.c.DELETED_PROJECTS),['qa']);
});
