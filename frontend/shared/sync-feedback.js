/* A visible, retryable receipt for generic workspace snapshots. */
var WORKSPACE_SYNC={pending:null,sequence:0};
function workspaceSyncCurrent(record){
  return !!record&&typeof AUTH!=='undefined'&&AUTH&&record.user===AUTH.user&&record.epoch===(typeof _authEpoch==='number'?_authEpoch:0);
}
function workspaceSyncNotice(message,failed){
  if(typeof document==='undefined'||!document.body)return;
  var box=document.getElementById('workspaceSyncStatus');
  if(!message){if(box)box.remove();return;}
  if(!box){box=document.createElement('div');box.id='workspaceSyncStatus';box.setAttribute('role','status');document.body.appendChild(box);}
  box.style.cssText='position:fixed;left:20px;bottom:20px;z-index:10050;max-width:420px;padding:10px 14px;border:1px solid '+(failed?'#f1b6b6':'#cbd5e1')+';border-radius:9px;background:'+(failed?'#fff1f2':'#f8fafc')+';color:#334155;font-size:13px;box-shadow:0 4px 16px #0001';
  box.textContent=message;
  if(failed){var retry=document.createElement('button');retry.type='button';retry.textContent='重试保存';retry.style.cssText='margin-left:10px;padding:3px 8px;cursor:pointer';retry.onclick=function(){workspaceSyncSend(WORKSPACE_SYNC.pending);};box.appendChild(retry);}
}
function workspaceSyncPrepare(data){
  if(typeof AUTH==='undefined'||!AUTH)return null;
  var record={id:++WORKSPACE_SYNC.sequence,user:AUTH.user,epoch:typeof _authEpoch==='number'?_authEpoch:0,body:JSON.stringify(data)};
  WORKSPACE_SYNC.pending=record;workspaceSyncNotice('更改待同步到云端…',false);return record;
}
async function workspaceSyncReconcileProjectTombs(record,signal){
  if(!workspaceSyncCurrent(record)||AUTH.scope!=='project')return false;
  var data;try{data=JSON.parse(record.body);}catch(_){return false;}
  if(!Array.isArray(data.DELETED_PROJECTS)||!data.DELETED_PROJECTS.length)return false;
  var response=await fetch('/api/sync',{credentials:'same-origin',cache:'no-store',headers:{'X-HXZ-Report-Client':'website'},signal:signal});
  if(!response.ok)return false;
  var raw=await response.json(),server=raw&&raw.huixiaozhao_kb_v1||raw;
  if(!workspaceSyncCurrent(record)||!server||!server.PROJECTS||typeof server.PROJECTS!=='object'||Array.isArray(server.PROJECTS))return false;
  var roots=Array.isArray(AUTH.projectKeys)?AUTH.projectKeys.slice():[];if(AUTH.projKey)roots.push(AUTH.projKey);
  if(!roots.some(function(key){return Object.prototype.hasOwnProperty.call(server.PROJECTS,key);}))return false;
  var applied=data.DELETED_PROJECTS.filter(function(key){return typeof key==='string'&&
    !Object.prototype.hasOwnProperty.call(server.PROJECTS,key)&&!Object.prototype.hasOwnProperty.call(data.PROJECTS||{},key);});
  if(!applied.length)return false;
  data.DELETED_PROJECTS=data.DELETED_PROJECTS.filter(function(key){return applied.indexOf(key)<0;});record.body=JSON.stringify(data);
  if(typeof window!=='undefined'&&Array.isArray(window.DELETED_PROJECTS))window.DELETED_PROJECTS=window.DELETED_PROJECTS.filter(function(key){return applied.indexOf(key)<0;});
  try{
    if(typeof localStorage!=='undefined'&&typeof LS_KEY!=='undefined'){
      var cached=JSON.parse(localStorage.getItem(LS_KEY)||'null');
      if(cached&&cached.clientUser===record.user&&Array.isArray(cached.DELETED_PROJECTS)){
        cached.DELETED_PROJECTS=cached.DELETED_PROJECTS.filter(function(key){return applied.indexOf(key)<0;});
        localStorage.setItem(LS_KEY,JSON.stringify(cached));
      }
    }
  }catch(_){}
  return true;
}
async function workspaceSyncSend(record){
  record=record||WORKSPACE_SYNC.pending;if(!workspaceSyncCurrent(record))return false;
  if(record.request)return record.request;
  record.request=(async function(){
    var controller=typeof AbortController==='function'?new AbortController():null;
    var timer=controller?setTimeout(function(){controller.abort();},20000):null;
    try{
      var options={method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:record.body,signal:controller?controller.signal:undefined};
      var response=await fetch('/api/sync',options),result=await response.json();
      // A member cannot re-authorize an already removed child. Confirm its
      // absence in the authenticated snapshot before retrying the other edits.
      if(response.status===403&&await workspaceSyncReconcileProjectTombs(record,options.signal)){
        if(!workspaceSyncCurrent(record))return false;
        options.body=record.body;response=await fetch('/api/sync',options);result=await response.json();
      }
      if(!response.ok||!result||result.ok!==true||result.rejected){
        var reason=result&&typeof result.message==='string'?result.message.slice(0,160):result&&result.rejected?'数据版本已变化，请刷新后重试':'服务未确认保存，请重试';
        var failure=new Error(reason);failure.saveReason=reason;failure.status=response.status;throw failure;
      }
      if(workspaceSyncCurrent(record)&&WORKSPACE_SYNC.pending===record){WORKSPACE_SYNC.pending=null;workspaceSyncNotice('',false);}
      return true;
    }catch(error){
      if(workspaceSyncCurrent(record)&&WORKSPACE_SYNC.pending===record){
        var detail=error&&error.name==='AbortError'?'同步请求超时，请检查网络后重试。':error&&error.saveReason?error.saveReason+(error.status?'（HTTP '+error.status+'）':''):'网络连接或服务响应异常，请重试。';
        workspaceSyncNotice('尚未保存到云端；刷新可能丢失本次更改。'+detail,true);
      }
      return false;
    }finally{if(timer!==null)clearTimeout(timer);record.request=null;}
  })();
  return record.request;
}
function workspaceSyncReset(){WORKSPACE_SYNC.pending=null;workspaceSyncNotice('',false);}
