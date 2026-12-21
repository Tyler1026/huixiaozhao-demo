/* The resource belongs to the enterprise. The verdict and events belong to
   one exact demand/clue pair, never to an entire company or a name match. */
function opsEnterpriseLinks(entity){
  return (entity&&Array.isArray(entity.demandLinks)?entity.demandLinks:[]).filter(function(link){
    return link&&typeof link.projectKey==='string'&&typeof link.clueId==='string';
  });
}
function opsEnterpriseOrigin(link){
  return link.source==='manual_entry'?'客户录入':link.source==='ai_funnel'?'AI 候选推送':'资源库推送';
}
function opsEnterpriseVerdict(link){
  if(link.verificationStatus==='completed'){
    if(link.verificationOutcome==='further_contact')return '具备进一步对接条件';
    if(link.verificationOutcome==='not_suitable')return '暂不适配本条需求';
    if(link.verificationOutcome==='insufficient')return '现有材料无法形成结论';
    return '已反馈';
  }
  return ({requested:'待处理',processing:'核验中',needs_info:'待补充'})[link.verificationStatus]||'未申请核验';
}
function opsEnterpriseFilterMatches(entity,state){
  if(state==='unclaimed')return entity.linkedOnly===true;
  if(state==='delivered')return (entity.matches||[]).some(function(m){return m&&m.pushed===true;})||
    opsEnterpriseLinks(entity).some(function(l){return l.pushed===true;});
  if(!state||state==='all')return true;
  return opsEnterpriseLinks(entity).some(function(link){
    if(state==='active')return ['requested','processing','needs_info'].indexOf(link.verificationStatus)>=0;
    if(state==='completed')return link.verificationStatus==='completed';
    return state==='contacts'&&link.contactCount>0;
  });
}
function opsEnterpriseFilterBar(){
  var items=[['all','全部'],['unclaimed','待认领'],['delivered','已推送'],['active','待处理核验'],['completed','已反馈'],['contacts','有跟进']];
  return '<div class="ent-flow-filters" role="group" aria-label="企业流转筛选">'+items.map(function(pair){
    var count=OPS_ENT.filter(function(e){return opsEnterpriseFilterMatches(e,pair[0]);}).length;
    return '<button type="button" aria-pressed="'+((window._opsEntFlow||'all')===pair[0])+'" onclick="'+opsHandler('opsFilterEnterpriseFlow',pair[0])+'">'+pair[1]+' <b>'+count+'</b></button>';
  }).join('')+'</div>';
}
function opsFilterEnterpriseFlow(value){window._opsEntFlow=value;opsEntRefreshList();}
function opsEnterpriseSearchText(e){
  return opsEnterpriseLinks(e).map(function(l){
    return [l.city,l.demandTitle,l.stageName,l.clueName,l.owner,opsEnterpriseOrigin(l),opsEnterpriseVerdict(l)].join(' ');
  }).join(' ');
}
function opsEnterpriseEventHtml(event){
  var kind={verification_request:'客户申请核验',contact_log:'客户跟进',review_demand:'需求处理',review_verification:'企业核验反馈',advance_stage:'项目阶段更新',supplement_demand:'客户补充材料',manual_entry:'客户录入',delivery:'推送企业'};
  var label=kind[event.kind]||'企业关联';
  if(event.kind==='review_verification')label+=' · '+opsEnterpriseVerdict({verificationStatus:event.status,verificationOutcome:event.outcome});
  if(event.kind==='advance_stage'&&event.to)label+=' · 阶段 '+event.to;
  var actor=event.actor||(event.actorRole==='admin'?'运营端':'');
  return '<li><div><strong>'+_authEscape(label)+'</strong><span>'+_authEscape(actor)+' · '+_authEscape(opsDate(event.ts))+'</span></div>'+
    (event.note?'<p>'+_authEscape(event.note)+'</p>':'')+(event.evidence?'<p>核验依据　'+_authEscape(event.evidence)+'</p>':'')+'</li>';
}
function opsEnterpriseLinkHtml(link){
  var project=typeof PROJECTS!=='undefined'&&PROJECTS[link.projectKey];
  var park=project&&typeof opsOrgWorkspace==='function'&&opsOrgWorkspace(project.workspaceId||link.projectKey);
  var events=Array.isArray(link.events)?link.events.filter(Boolean):[];
  var meta=[opsEnterpriseOrigin(link),link.stageName,link.owner?'负责人 '+link.owner:'',Number(link.contactCount||0)+' 条跟进'].filter(Boolean);
  var status=link.verificationStatus==='completed'?'已反馈 · '+opsEnterpriseVerdict(link):opsEnterpriseVerdict(link);
  var action=_authEscape('opsEnterpriseOpenProject('+JSON.stringify(link.projectKey)+','+JSON.stringify(link.clueId)+')');
  return '<section class="ent-flow-link">'+
    '<div class="ent-flow-title"><strong>'+_authEscape([link.city,park&&park.orgName,link.demandTitle].filter(Boolean).join(' · '))+'</strong>'+
    '<button class="ent-flow-open" onclick="'+action+'">查看项目 ↗</button></div>'+
    '<div class="ent-flow-meta">'+_authEscape(meta.join(' · '))+'</div>'+
    '<span class="ent-flow-status'+(link.verificationStatus==='completed'?' is-complete':'')+'">'+_authEscape(status)+'</span>'+
    (link.verificationReply?'<p>核验回复　'+_authEscape(link.verificationReply)+'</p>':'')+
    (link.nextStep?'<p>下一步　'+_authEscape(link.nextStep)+'</p>':'')+
    (events.length?'<details><summary>流转记录 · '+events.length+' 条</summary><ol>'+events.map(opsEnterpriseEventHtml).join('')+'</ol></details>':'')+'</section>';
}
function opsEnterpriseFlowHtml(entity){
  var links=opsEnterpriseLinks(entity);
  if(!links.length)return '';
  return '<div class="ent-flow">'+links.map(opsEnterpriseLinkHtml).join('')+'</div>';
}
function opsEnterpriseOpenProject(key,clueId){
  var p=Object.prototype.hasOwnProperty.call(PROJECTS,key)?PROJECTS[key]:null;
  if(!p||!opsIsSubmittedDemand(key,p)||!(p.clues||[]).some(function(c){return c&&c.id===clueId;})){
    toast('这条企业关联已变化，请刷新企业资源库。');return false;
  }
  OPS_UI.demands.query=p.demandTitle||p.topic||'';OPS_UI.demands.city=p.city||'';OPS_UI.demands.status='all';
  if(!window.__opsProjOpen)window.__opsProjOpen=Object.create(null);
  if(!window.__opsCityOpen)window.__opsCityOpen=Object.create(null);
  window.__opsProjOpen[key]=true;window.__opsCityOpen[p.workspaceId||key]=true;opsGo('demands');
  var focus=document.getElementById('verification-status-'+key+'-'+clueId);
  if(!focus&&document.querySelectorAll)focus=Array.from(document.querySelectorAll('[data-demand-project-key]')).find(function(row){return row.getAttribute('data-demand-project-key')===key;});
  if(focus&&focus.scrollIntoView)focus.scrollIntoView({block:'center'});
  return true;
}

/* Keep server-owned relations out of generic browser writes. They are
   reconstructed from the exact delivered clue and its workflow history. */
function opsEnterpriseInput(row){
  var input=Object.assign({},row);
  delete input.demandLinks;
  return input;
}
function opsEnterpriseReceipt(result){
  if(!AUTH||AUTH.scope!=='admin'||!Array.isArray(result.enterpriseUpdates))return;
  var updates=new Map();
  result.enterpriseUpdates.forEach(function(row){
    if(row&&row.id!=null&&opsEnterpriseLinks(row).some(function(link){return link.projectKey===result.projectKey;})){
      updates.set(String(row.id),row);
    }
  });
  if(!updates.size)return;
  OPS_ENT=OPS_ENT.map(function(row){
    var id=String(row.id),update=updates.get(id);
    if(!update)return row;
    updates.delete(id);
    // This receipt concerns workflow activity only. Never roll back a more
    // recent profile edit, or the result of another enterprise's action.
    if(row.entityRevision!=null&&update.entityRevision!==row.entityRevision)return row;
    return update;
  });
  updates.forEach(function(row,id){
    if((window.DELETED_OPS_ENT||[]).indexOf(id)<0)OPS_ENT.push(row);
  });
}
function opsEnterpriseClaim(idx){
  var e=OPS_ENT[idx];if(!e||!e.linkedOnly||!e.id)return;
  var target=enterpriseFillTarget(e);
  var ids=opsEnterpriseLinks(e).map(function(l){return l.projectKey;});
  var same=OPS_ENT.filter(function(other){
    return other.id!=null&&!other.linkedOnly&&String(other.name||'').trim()===String(e.name).trim()&&
      !opsEnterpriseLinks(other).some(function(l){return ids.indexOf(l.projectKey)>=0;});
  });
  var choice=same.length?'<label>归档方式<select id="entFlowChoice"><option value="">请选择核对结果</option>'+
    '<option value="new">独立建档，保留为另一家企业</option>'+same.map(function(other,i){
      return '<option value="'+i+'">关联现有档案 · '+_authEscape([other.name,other.region,other.kind,other.id].filter(Boolean).join(' / '))+'</option>';
    }).join('')+'</select></label>':'';
  var draft={target:target,same:same.map(function(other){return {id:String(other.id),revision:enterpriseFillRevision(other)};}),pending:false};
  window._opsEnterpriseClaim=draft;
  openModal('认领企业档案','<div class="ent-flow-review"><strong>'+_authEscape(e.name)+'</strong><p>'+
    _authEscape([e.kind,e.region].filter(Boolean).join(' · '))+'</p><p>标签　'+_authEscape((e.tags||[]).join('、')||'暂无')+'</p>'+choice+'</div>'+
    '<p>请先核对企业主体与标签。认领后可以参与其他项目的匹配，仍需逐项核实产品和意向。不会自动向客户推送。</p>'+
    (same.length?'<p>关联同名档案时保留已有资料，并将本条需求及流转记录关联到所选档案。</p>':'')+
    '<div role="alert" id="entFlowError" class="ent-flow-error"></div>',
    '<button class="secondary-button" onclick="closeModal()">取消</button>'+
    '<button class="primary-button" id="entFlowSave" onclick="opsConfirmEnterpriseClaim()">确认认领</button>',
    function(){if(window._opsEnterpriseClaim===draft)window._opsEnterpriseClaim=null;});
}
async function opsConfirmEnterpriseClaim(){
  var draft=window._opsEnterpriseClaim;
  if(!draft||draft.pending)return false;
  var e=currentEnterpriseFillTarget(draft.target),choice=document.getElementById('entFlowChoice');
  function fail(message){var box=document.getElementById('entFlowError');if(box)box.textContent=message;return false;}
  if(!e||!e.linkedOnly)return fail('档案已变化，请刷新再核对。');
  var selected=choice&&choice.value;
  if(draft.same.length&&!selected)return fail('请核对同名企业并选择归档方式。');
  var target=null;
  if(selected&&selected!=='new'){
    var expected=draft.same[Number(selected)];
    var matches=OPS_ENT.filter(function(other){return expected&&String(other.id)===expected.id;});
    target=matches[0];
    if(matches.length!==1||target.linkedOnly||enterpriseFillRevision(target)!==expected.revision)return fail('同名档案已变化，请重新核对。');
  }
  draft.pending=true;
  var input=Object.assign(opsEnterpriseInput(e),{linkedOnly:false,promoteConfirmed:true});
  if(target)input.promoteTargetId=String(target.id);
  try{
    return await opsEnterpriseWrite(input,target||e,draft,'企业已认领，可按具体需求匹配。');
  }finally{draft.pending=false;}
}
async function opsEnterpriseWrite(input,target,draft,message){
  if(!AUTH||AUTH.scope!=='admin'||!window._opsDataReady||opsEnterpriseWrite.pending)return false;
  if(typeof WORKSPACE_SYNC!=='undefined'&&WORKSPACE_SYNC.pending){toast('请先完成上一次同步再保存档案。');return false;}
  var epoch=_authEpoch,user=AUTH.user,button=document.getElementById(input.promoteConfirmed?'entFlowSave':'entEditSave');
  var links=opsEnterpriseLinks(OPS_ENT.find(function(e){return String(e.id)===String(input.id);}));
  var current=function(){return _authContextCurrent(epoch,user)&&AUTH&&AUTH.scope==='admin';};
  var active=function(){return draft===(input.promoteConfirmed?window._opsEnterpriseClaim:window._opsEnterpriseEdit);};
  var sequence=typeof WORKSPACE_SYNC!=='undefined'?WORKSPACE_SYNC.sequence:0;
  opsEnterpriseWrite.pending=true;if(button)button.disabled=true;
  window._serverRestoreSeq=(window._serverRestoreSeq||0)+1;
  try{
    var result=await _authJson('/api/sync',{OPS_ENT:[input],RESET_GEN:RESET_GEN});
    if(!current())return false;
    if(result.rejected)throw new Error('工作区版本已更新，请刷新后重试。');
    if(typeof WORKSPACE_SYNC!=='undefined'&&sequence!==WORKSPACE_SYNC.sequence)throw new Error('还有新的操作，请刷新核对保存结果。');
    if(!await restoreFromServer()||!current())throw new Error('暂时无法确认档案保存结果，请刷新核对。');
    var record=OPS_ENT.find(function(row){return String(row.id)===String(target.id);});
    var confirmed=record&&(input.promoteConfirmed?!record.linkedOnly&&links.length&&links.every(function(l){
      return opsEnterpriseLinks(record).some(function(r){return r.projectKey===l.projectKey&&r.clueId===l.clueId;});
    }):enterpriseFillRevision(record)===enterpriseFillRevision(input));
    if(!confirmed)throw new Error('未读到本次更改，请重新打开档案核对。');
    if(active())closeModal();
    if(input.promoteConfirmed&&window._opsEntFlow==='unclaimed')window._opsEntFlow='all';
    renderOpsV2();toast(message);return true;
  }catch(error){
    if(current()){
      var box=active()&&document.getElementById('entFlowError');
      if(box)box.textContent=error.message;else toast(error.message);
    }
    return false;
  }finally{opsEnterpriseWrite.pending=false;if(button)button.disabled=false;}
}
