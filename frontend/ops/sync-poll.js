/* One adaptive coordinator. Browser polling never controls server research. */
var OPS_SYNC={pending:null,timer:null,errors:0,lastAt:0,tab:Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)};
function opsSyncReset(){
  if(OPS_SYNC.timer)clearTimeout(OPS_SYNC.timer);
  OPS_SYNC.timer=null;OPS_SYNC.errors=0;OPS_SYNC.lastAt=0;
  // Old requests still settle, but cannot apply after the auth epoch changes.
  OPS_SYNC.pending=null;
}
function opsSyncVisible(){return typeof document.hidden==='undefined'||!document.hidden;}
function opsSyncActive(){
  return typeof opsTab!=='undefined'&&opsTab==='reports'&&(REPORT_REQUESTS||[]).some(function(r){
    return r&&['pending','running','pause_requested'].indexOf(r.status)>=0;
  });
}
function opsSyncBusy(){
  return (typeof opsEnterpriseWrite==='function'&&opsEnterpriseWrite.pending)||
    (typeof opsEntImportFiles!=='undefined'&&opsEntImportFiles.pending)||
    (typeof opsEntDelete!=='undefined'&&opsEntDelete.pending)||
    (typeof WORKSPACE_SYNC!=='undefined'&&WORKSPACE_SYNC.pending)||window._serverSyncLock;
}
function opsSyncLeader(force){
  try{
    var key='hxz_admin_poll_leader_v1:'+AUTH.user,now=Date.now();
    var lease=JSON.parse(localStorage.getItem(key)||'null');
    if(!force&&lease&&lease.tab!==OPS_SYNC.tab&&lease.until>now&&now-OPS_SYNC.lastAt<60000)return false;
    localStorage.setItem(key,JSON.stringify({tab:OPS_SYNC.tab,until:now+45000}));
  }catch(_){}
  return true;
}
function opsSyncSchedule(delay){
  if(OPS_SYNC.timer)clearTimeout(OPS_SYNC.timer);
  OPS_SYNC.timer=setTimeout(function(){OPS_SYNC.timer=null;opsSyncPoll(false);},delay);
}
function opsSyncPoll(force){
  if(OPS_SYNC.pending)return OPS_SYNC.pending;
  if(!AUTH||AUTH.scope!=='admin'||!window._opsDataReady){opsSyncSchedule(15000);return Promise.resolve(false);}
  // Unconfirmed user submissions keep their durable retry path, even if hidden.
  if(typeof _rrFlushOutbox==='function')_rrFlushOutbox();
  if(!opsSyncVisible()){opsSyncSchedule(60000);return Promise.resolve(false);}
  if(opsSyncBusy()){opsSyncSchedule(5000);return Promise.resolve(false);}
  if(!opsSyncLeader(!!force)){opsSyncSchedule(15000);return Promise.resolve(false);}
  var epoch=_authEpoch,user=AUTH.user,version=window._opsSyncVersion||'';
  OPS_SYNC.lastAt=Date.now();
  function current(){return epoch===_authEpoch&&AUTH&&AUTH.scope==='admin'&&AUTH.user===user;}
  var work=_authJson('/api/admin/sync-status?since='+encodeURIComponent(version)).then(function(data){
    if(!current())return false;
    if(typeof data.version!=='string'||!Array.isArray(data.requests)||typeof data.changed!=='boolean')throw new Error('同步响应不完整');
    OPS_SYNC.errors=0;
    var ready=typeof data.engineConfigured==='boolean'?{configured:data.engineConfigured}:null;
    var healthChanged=JSON.stringify(_rrEngineHealth)!==JSON.stringify(ready);
    _rrEngineHealth=ready;
    if(data.changed||!version||data.resetGen!==RESET_GEN){
      if(opsSyncBusy())return false;
      return restoreFromServer(function(ok){if(ok&&current())renderOpsV2();}).then(function(ok){
        if(!ok&&current())throw new Error('同步下载未完成');
        return ok;
      });
    }
    var changed=typeof _rrMergeRequests==='function'&&_rrMergeRequests(data.requests);
    if(changed||healthChanged)renderOpsV2();
    return true;
  }).catch(function(){
    // Keep the last good view on transient errors. Authentication handles 401.
    if(current())OPS_SYNC.errors=Math.min(OPS_SYNC.errors+1,4);
    return false;
  }).then(function(result){
    if(OPS_SYNC.pending===work)OPS_SYNC.pending=null;
    if(current())opsSyncSchedule(OPS_SYNC.errors?Math.min(120000,15000*Math.pow(2,OPS_SYNC.errors)):(opsSyncActive()?15000:60000));
    return result;
  });
  OPS_SYNC.pending=work;
  return work;
}
if(typeof document.addEventListener==='function')document.addEventListener('visibilitychange',function(){
  if(opsSyncVisible())opsSyncPoll(true);
  else if(OPS_SYNC.timer){clearTimeout(OPS_SYNC.timer);OPS_SYNC.timer=null;}
});
if(typeof window.addEventListener==='function')window.addEventListener('focus',function(){opsSyncPoll(true);});
opsSyncSchedule(15000);
