/* A funnel is a candidate list. Only an actual delivery in this demand can
   inherit a verification decision. A matching name alone is not a receipt. */
function opsFunnelName(value){
  return String(value||'').normalize('NFKC').toLowerCase().replace(new RegExp('[^\\p{L}\\p{N}]','gu'),'');
}
function opsDemandClues(key,project){
  return (Array.isArray(project.clues)?project.clues:[]).filter(function(clue){
    return clue&&clue.status!=='ai_scan'&&!/^脱敏企业/.test(clue.name||'')&&
      (typeof isClueDeleted!=='function'||!isClueDeleted(key,clue));
  });
}
function opsFunnelLinkedClue(key,project,company,clues){
  var fn=project.funnel||{},name=opsFunnelName(company.name);
  if(!name||company.skipReason||(fn.projectKey&&fn.projectKey!==key)||(fn.topic&&fn.topic!==project.topic))return null;
  if(fn.sourcePriorityKey&&project.sourcePriorityKey&&!funnelReviewSamePriorityKey(fn.sourcePriorityKey,project.sourcePriorityKey))return null;
  function matches(clue){
    return clue.status==='ops_rec'&&!clue.sourceResourceId&&!dockingIsManualClue(clue)&&
      (!clue.projectKey||clue.projectKey===key)&&clue.name===company.name&&
      (!clue.sourcePriorityKey||!project.sourcePriorityKey||funnelReviewSamePriorityKey(clue.sourcePriorityKey,project.sourcePriorityKey))&&
      (clue.reportRequestId||'')===(fn.reportRequestId||'');
  }
  if(company.deliveredClueId){
    var exact=clues.filter(function(c){return c.id===company.deliveredClueId;});
    return exact.length===1&&matches(exact[0])?exact[0]:null;
  }
  // Legacy deliveries predate deliveredClueId. Require the server-issued review
  // record, original push list and the exact selected evidence on both sides.
  if(!Array.isArray(fn.pushedNames)||!fn.pushedNames.some(function(n){return opsFunnelName(n)===name;}))return null;
  var linked=clues.filter(function(clue){
    var review=clue.review||{},product=review.product;
    if(!matches(clue)||!/^f_review_[0-9a-f]{20}$/.test(clue.id)||review.scope!=='human_match_review_pending'||
        !review.actor||!review.at||!review.demand||!review.demand.anchorId||!review.demand.quote||
        !product||!product.evidenceId||typeof product.quote!=='string'||product.quote.indexOf(clue.name)<0||
        !Array.isArray(product.urls)||!product.urls.length)return false;
    function hasProduct(item){
      return Array.isArray(item.evidence)&&item.evidence.some(function(row){
        return row&&row.id===product.evidenceId&&row.quote===product.quote&&Array.isArray(row.urls)&&
          row.urls.length===product.urls.length&&product.urls.every(function(url,i){return typeof url==='string'&&url&&row.urls[i]===url;});
      });
    }
    return hasProduct(clue)&&hasProduct(company);
  });
  return linked.length===1&&clues.filter(function(c){return c.id===linked[0].id;}).length===1?linked[0]:null;
}
function opsFunnelProgress(key,project){
  var fn=project.funnel||{},clues=opsDemandClues(key,project);
  var totals={delivered:0,unrequested:0,processing:0,completed:0};
  var companies=Array.isArray(fn.companies)?fn.companies:[];
  var rows=companies.map(function(company){
    if(company.skipReason==='duplicate')return {label:'同名已跳过 · 未推送',tone:'submitted'};
    if(company.skipReason==='removed')return {label:'已移除 · 未推送',tone:'submitted'};
    var clue=opsFunnelLinkedClue(key,project,company,clues);
    if(!clue){
      if(company.deliveredClueId||(Array.isArray(fn.pushedNames)&&fn.pushedNames.indexOf(company.name)>=0))
        return {label:'推送记录待核对',tone:'submitted'};
      if(clues.some(function(row){return opsFunnelName(row.name)===opsFunnelName(company.name);}))
        return {label:'已有同名线索 · 未关联推送',tone:'submitted'};
      return {label:'未推送',tone:'submitted'};
    }
    totals.delivered++;
    var request=clue.verificationRequest;
    if(!request||request.contract!=='docking-action-v1'||typeof request.id!=='string'||!request.id){
      totals.unrequested++;
      return {label:'已推送 · 未申请核验',tone:'processing'};
    }
    if(request.status==='completed'){
      totals.completed++;
      var outcome={further_contact:'具备进一步对接条件',not_suitable:'暂不适配本条需求',insufficient:'现有材料无法形成结论'};
      return {label:'已推送 · 核验完成 · '+(outcome[request.outcome]||'结论待核对'),tone:request.outcome==='further_contact'?'feedback':'needs_info'};
    }
    totals.processing++;
    return {label:'已推送 · '+({requested:'已申请核验',processing:'核验中',needs_info:'核验待补充'}[request.status]||'核验状态待核对'),tone:request.status==='needs_info'?'needs_info':'processing'};
  });
  return {rows:rows,totals:totals};
}
function opsFunnelBadge(row){
  return '<span class="ops-receiving-badge is-'+row.tone+'" style="white-space:normal;max-width:100%">'+_authEscape(row.label)+'</span>';
}
function opsFunnelSummary(progress){
  var n=progress.totals;
  if(!n.delivered)return '<p class="ops-receiving-help">当前清单暂无可核对的推送记录。投资意向仍需独立核实。</p>';
  return '<p class="ops-receiving-help">已推送 '+n.delivered+' 家 · 未申请核验 '+n.unrequested+' 家 · 核验待处理 '+n.processing+' 家 · 核验完成 '+n.completed+' 家。推送和核验进度仅对应本条需求，投资意向仍需独立核实。</p>';
}
function opsFunnelPushMessage(data){
  var parts=[data.added.length?'本次已推送 '+data.added.length+' 家，投资意向仍待核实':'本次未新增推送'];
  var counts={duplicate:0,removed:0,delivered:0,other:0};
  data.skipped.forEach(function(name){
    var reason=(data.skipReasons||{})[name];
    if(reason==='duplicate'||reason==='removed')counts[reason]++;
    else if((data.deliveredClueIds||{})[name])counts.delivered++;
    else counts.other++;
  });
  if(counts.duplicate)parts.push('同名跳过 '+counts.duplicate+' 家');
  if(counts.removed)parts.push('已移除 '+counts.removed+' 家');
  if(counts.delivered)parts.push('此前已推送 '+counts.delivered+' 家');
  if(counts.other)parts.push('跳过 '+counts.other+' 家');
  return parts.join('，');
}
