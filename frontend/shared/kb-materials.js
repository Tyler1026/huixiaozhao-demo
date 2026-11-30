/* Shared source-bound material projection. Both workspaces use this exact view. */
function materialValueEqual(a,b){
  if(a===b)return true;
  if(a===null||b===null||typeof a!==typeof b||typeof a!=='object')return false;
  if(Array.isArray(a)!==Array.isArray(b))return false;
  var ak=Object.keys(a).sort(),bk=Object.keys(b).sort();
  if(ak.length!==bk.length)return false;
  if(Array.isArray(a)&&a.length!==b.length)return false;
  for(var i=0;i<ak.length;i++)if(ak[i]!==bk[i]||!materialValueEqual(a[ak[i]],b[bk[i]]))return false;
  return true;
}
function materialEditRecords(key){
  var map=typeof KB_EDITS!=='undefined'&&KB_EDITS&&KB_EDITS[key];
  if(!map||typeof map!=='object'||Array.isArray(map))return [];
  function index(value){return Number.isInteger(value)&&value>=0;}
  return Object.keys(map).map(function(id){return map[id];}).filter(function(record){
    if(!record||typeof record!=='object'||Array.isArray(record)||typeof record.id!=='string'||!record.id||
        !Object.prototype.hasOwnProperty.call(map,record.id)||map[record.id]!==record||
        !index(record.sectionIndex)||typeof record.sectionTitle!=='string'||!record.sectionTitle.trim()||
        typeof record.text!=='string'||!record.text.trim()||Array.from(record.text).length>200000||
        !index(record.revision)||record.revision===0||typeof record.ts!=='number'||!isFinite(record.ts)||record.ts<0||
        typeof record.account!=='string'||record.status!=='edited'||
        (Object.prototype.hasOwnProperty.call(record,'deleted')&&typeof record.deleted!=='boolean')||
        !['sourceIndex','sourceItem','baseReportVersion'].every(function(field){return Object.prototype.hasOwnProperty.call(record,field);}))return false;
    if(record.sourceIndex===null)return record.sourceItem===null&&record.baseReportVersion===null;
    return index(record.sourceIndex)&&(typeof record.sourceItem==='string'||
      record.sourceItem!==null&&typeof record.sourceItem==='object'&&!Array.isArray(record.sourceItem));
  }).sort(function(a,b){return a.ts-b.ts||(a.id<b.id?-1:a.id>b.id?1:0);});
}
function materialEditRecord(key,item){
  var id=item&&typeof item==='object'&&item._kbEditId;
  if(typeof id!=='string')return null;
  var records=materialEditRecords(key);
  for(var i=0;i<records.length;i++)if(records[i].id===id&&!records[i].deleted)return records[i];
  return null;
}
function materialSourceEdit(project,sectionIndex,sourceIndex,key){
  var section=project&&Array.isArray(project.kb)&&project.kb[sectionIndex];
  if(!section||!Number.isInteger(sectionIndex)||!Number.isInteger(sourceIndex)||
      !Array.isArray(section.known)||sourceIndex<0||sourceIndex>=section.known.length)return null;
  var version=project.baseReportVersion===undefined?null:project.baseReportVersion,matches=[];
  materialEditRecords(key===undefined?(typeof cur==='undefined'?'':cur):key).forEach(function(record){
    if(record.sectionIndex===sectionIndex&&record.sectionTitle===section.t&&record.sourceIndex===sourceIndex&&
        materialValueEqual(record.sourceItem,section.known[sourceIndex])&&materialValueEqual(record.baseReportVersion,version))matches.push(record);
  });
  var live=matches.filter(function(record){return !record.deleted;});
  // Ambiguous duplicated source revisions must fail closed in both the UI and AI projection.
  if(live.length>1)return null;
  return live.length===1?live[0]:matches.length?matches[matches.length-1]:null;
}
function materialSourceCurrent(record,project,section,index){
  if(!section||record.sectionTitle!==section.t)return false;
  if(record.sourceIndex===null)return project.kb.filter(function(item){return item&&item.t===record.sectionTitle;}).length===1;
  return record.sectionIndex===index&&Array.isArray(section.known)&&record.sourceIndex<section.known.length&&materialValueEqual(record.sourceItem,section.known[record.sourceIndex])&&materialValueEqual(record.baseReportVersion,project.baseReportVersion===undefined?null:project.baseReportVersion);
}
function materialProjectedEdit(record,original,needsReview,reason){
  var item=original&&typeof original==='object'&&!Array.isArray(original)?Object.assign({},original):{};
  var source=record.sourceItem,sourceText=typeof source==='string'?source:source&&source.text||'';
  item.text=record.text.replace(/^\s*\u2705\s*/,'');item.origin='user';item.nature='fix';item._kbUserEdited=true;
  item._kbEditId=record.id;item._kbRevision=record.revision;item.ts=record.ts;item.account=record.account;
  item._kbEditStatus=needsReview?'needs_review':'active';item.verificationStatus='user_stated';
  if(record.sourceIndex!==null){
    item.correction={editId:record.id,revision:record.revision,status:item._kbEditStatus,sourceText:typeof sourceText==='string'?sourceText:'',sourceVersion:record.baseReportVersion,sectionTitle:record.sectionTitle,sourceIndex:record.sourceIndex};
    if(reason)item.correction.reason=reason;
  }
  return item;
}
function materialRetainedCorrections(project,key){
  if(!project)return [];
  return materialEditRecords(key).filter(function(record){
    return !record.deleted&&record.sourceIndex!==null&&!materialSourceCurrent(record,project,(project.kb||[])[record.sectionIndex],record.sectionIndex);
  }).map(function(record){
    var reason=materialValueEqual(record.baseReportVersion,project.baseReportVersion===undefined?null:project.baseReportVersion)?'source_changed':'base_version_changed';
    return materialProjectedEdit(record,record.sourceItem,true,reason);
  });
}
function materialEffectiveKnown(project,sectionIndex,key){
  var section=project&&Array.isArray(project.kb)&&project.kb[sectionIndex];
  if(!section||!Number.isInteger(sectionIndex)||!Array.isArray(section.known))return [];
  key=key===undefined?(typeof cur==='undefined'?'':cur):key;
  var result=section.known.map(function(raw,index){
    var record=materialSourceEdit(project,sectionIndex,index,key);
    return record&&!record.deleted?materialProjectedEdit(record,raw,false):raw;
  });
  var uniqueTitle=project.kb.filter(function(candidate){return candidate&&candidate.t===section.t;}).length===1;
  if(uniqueTitle)materialEditRecords(key).forEach(function(record){
    if(!record.deleted&&record.sourceIndex===null&&record.sourceItem===null&&record.baseReportVersion===null&&record.sectionTitle===section.t)result.push(materialProjectedEdit(record,null,false));
  });
  materialRetainedCorrections(project,key).forEach(function(item){
    var matching=project.kb.findIndex(function(candidate){return candidate&&candidate.t===item.correction.sectionTitle;});
    var target=matching>=0?matching:project.kb.findIndex(function(candidate){return candidate&&Array.isArray(candidate.known);});
    if(target===sectionIndex)result.push(item);
  });
  return result;
}
function materialKnownChunk(item,topic,index){
  var structured=item&&typeof item==='object'?item:null;
  var value=structured?structured.text:item;
  var text=typeof value==='string'?value:typeof value==='number'||typeof value==='boolean'?String(value):'';
  var chunk={id:topic+':'+index,topic:topic,tags:typeof topicTags==='function'?topicTags(topic):[],text:text,cite:topic,
    origin:structured?(structured.origin||'ai'):'ai',nature:structured?(structured.nature||'base'):'base'};
  ['src','source','sourceFile','sources','url','urls','quote','account','ts','originalId','originalSha256','materialId','_kbEditId','_kbRevision','_kbEditStatus','correction','relatedSource','verificationStatus'].forEach(function(field){if(structured&&structured[field]!==undefined)chunk[field]=structured[field];});
  if(structured&&structured.correction&&typeof structured.correction.sourceText==='string')chunk.tags=chunk.tags.concat([structured.correction.sourceText]);
  chunk.item=item;
  return chunk;
}
function knowledgeMaterialCorpus(key,project){
  if(!key||!project||!Array.isArray(project.kb))return [];
  var chunks=[];
  project.kb.forEach(function(section,index){
    if(!section)return;
    materialEffectiveKnown(project,index,key).forEach(function(item,i){
      var chunk=materialKnownChunk(item,section.t||'',i);if(chunk.text.trim())chunks.push(chunk);
      (item&&Array.isArray(item.annotations)?item.annotations:[]).forEach(function(annotation,ai){
        var value=Object.assign({},annotation),context={sourceText:typeof item.text==='string'?item.text:'',sourceVersion:project.baseReportVersion||null,sectionTitle:section.t||''};
        if(value.nature==='fix'){value.correction=Object.assign({status:'needs_review',reason:'legacy_annotation'},context);value._kbEditStatus='needs_review';}
        else value.relatedSource=context;
        var extra=materialKnownChunk(value,section.t||'',i+':annotation:'+ai);extra._materialAnnotation=true;if(extra.text.trim())chunks.push(extra);
      });
    });
  });
  materialRetainedCorrections(project,key).forEach(function(item){if(!chunks.some(function(chunk){return chunk._kbEditId===item._kbEditId;}))chunks.push(materialKnownChunk(item,item.correction.sectionTitle,'retained:'+item._kbEditId));});
  var files=typeof KB_FILE_CHUNKS!=='undefined'&&KB_FILE_CHUNKS&&KB_FILE_CHUNKS[key];
  var tombs=typeof UPLOAD_TOMBS!=='undefined'&&UPLOAD_TOMBS||{};
  var receipts=typeof UPLOADS!=='undefined'&&UPLOADS&&UPLOADS[key];
  (Array.isArray(files)?files:[]).forEach(function(file){
    if(!file||typeof file.text!=='string'||!file.text.trim()||file.deleted||file.pending||file.parseFailed)return;
    var tomb=tombs[key+'::'+(file.cite||file.filename||'')];if(tomb&&(!file.ts||file.ts<=tomb))return;
    var receipt=file.originalId&&Array.isArray(receipts)?receipts.find(function(row){return row.originalId===file.originalId&&!row.deleted&&!row.pending&&!row.parseFailed&&!tombs[key+'::'+row.name];}):null;
    if(file.originalId&&typeof UPLOADS!=='undefined'&&!receipt)return;
    var item=Object.assign({},file);if(!item.topic)item.topic='上传材料';if(!item.cite)item.cite=file.filename||'上传材料';
    if(receipt){item.sourceFile=receipt.name;item.cite=receipt.name;item.account=item.account||receipt.account;item.ts=item.ts||receipt.ts;}
    item.origin=item.origin||'user';item.nature=item.nature||'support';item._independentMaterial=true;chunks.push(item);
  });
  function source(item){return item.src||item.source||item.cite||'';}
  function sameRecord(a,b){return a.text.trim()===b.text.trim()&&((a.originalId&&a.originalId===b.originalId)||(a.materialId&&a.materialId===b.materialId)||(source(a)&&source(a)===source(b)));}
  return chunks.filter(function(chunk){
    if(chunk._kbEditId||chunk._independentMaterial)return true;
    return !chunks.some(function(other){return other._independentMaterial&&((chunk.originalId&&chunk.originalId===other.originalId)||(chunk.materialId&&chunk.materialId===other.materialId)||(chunk._materialAnnotation&&sameRecord(chunk,other)));});
  }).map(function(chunk){delete chunk._materialAnnotation;delete chunk._independentMaterial;return chunk;});
}

function materialValidateEditReceipt(record,body){
  return record&&typeof record==='object'&&typeof record.id==='string'&&record.id&&
    Number.isInteger(record.revision)&&record.revision>body.expectedRevision&&
    record.status==='edited'&&typeof record.account==='string'&&typeof record.ts==='number'&&isFinite(record.ts)&&
    (body.sourceIndex===null||record.sectionIndex===body.sectionIndex)&&record.sectionTitle===body.sectionTitle&&record.sourceIndex===body.sourceIndex&&
    materialValueEqual(record.sourceItem,body.sourceItem)&&materialValueEqual(record.baseReportVersion,body.baseReportVersion)&&
    (body.editId===null||record.id===body.editId)&&
    (body.action==='delete'?record.deleted===true:record.text===body.text&&record.deleted!==true);
}
async function materialRequestEdit(body){
  var controller=typeof AbortController==='function'?new AbortController():null;
  var timer=controller?setTimeout(function(){controller.abort();},20000):null;
  try{
    var response=await fetch('/api/kb-edit',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:controller?controller.signal:undefined});
    var result=await response.json();
    if(!response.ok||!result||!result.ok)throw new Error(result&&result.message||'保存未完成，请重试。');
    if(!materialValidateEditReceipt(result.record,body))throw new Error('保存回执不完整，请刷新确认后重试。');
    return result.record;
  }catch(error){if(error&&error.name==='AbortError')throw new Error('保存响应超时，草稿已保留；请刷新确认云端结果后重试。');if(error&&error.name==='TypeError')throw new Error('连接中断，草稿已保留，请稍后重试。');throw error;}
  finally{if(timer!==null)clearTimeout(timer);}
}
function materialEditBody(key,sectionIndex,effectiveIndex,text){
  var project=PROJECTS[key],section=project&&project.kb&&project.kb[sectionIndex];
  if(!section||!Array.isArray(section.known))throw new Error('资料分区已变化，请刷新后重试。');
  var item=effectiveIndex===null?null:materialEffectiveKnown(project,sectionIndex,key)[effectiveIndex];
  var previous=item&&materialEditRecord(key,item);
  if(item&&item._kbEditStatus==='needs_review')throw new Error('原材料已更新，请选择当前原文重新核对后保存为新的纠正。');
  if(effectiveIndex!==null&&item===undefined)throw new Error('原资料已变化，请重新打开。');
  return {projectKey:key,sectionIndex:sectionIndex,sectionTitle:section.t,
    sourceIndex:previous?previous.sourceIndex:effectiveIndex,
    sourceItem:previous?previous.sourceItem:effectiveIndex===null?null:section.known[effectiveIndex],
    baseReportVersion:previous?previous.baseReportVersion:effectiveIndex===null?null:project.baseReportVersion===undefined?null:project.baseReportVersion,
    editId:previous?previous.id:null,expectedRevision:previous?previous.revision:0,
    text:text,resetGen:typeof RESET_GEN==='undefined'?null:RESET_GEN};
}
function materialApplyReceipt(key,record,epoch){
  if(epoch!==(typeof _authEpoch==='number'?_authEpoch:0))return false;
  if(typeof KB_EDITS==='undefined')return false;
  if(!KB_EDITS[key])KB_EDITS[key]={};KB_EDITS[key][record.id]=record;
  if(typeof window!=='undefined'){window._serverRestoreSeq=(window._serverRestoreSeq||0)+1;window._serverSyncLock=false;}
  return true;
}
function materialComparisonIssue(comparison){
  // Model wording is evidence to review, never permission to replace a different observation.
  if(!comparison||['name','fileVal','kbVal','raw'].some(function(k){return typeof comparison[k]!=='string'||!comparison[k].trim()||comparison[k].length>8000;}))return '对照信息不足，请人工核实后另行保存';
  if(/待确认|待核实|需核实|需人工|存疑|尚未核实|无法核验|不可比|不能判|不构成|无数据冲突|无冲突|不存在.*矛盾|并非不一致|不是不一致|不同年份|跨年|并非.*冲突|不应.*冲突|(?:年份|年度|主体|地区|区域|单位|口径|时期).{0,8}(?:不同|不一致|不明|不详|待|缺失)/.test(comparison.raw))return '年份、主体或统计口径尚未核实，保留原记录';
  function tokens(text,pattern){return Array.from(new Set(String(text).match(pattern)||[])).sort().join('|');}
  var name=comparison.name.replace(/GDP/ig,'地区生产总值'),left=comparison.fileVal,right=comparison.kbVal;
  var patterns=[
    [/(?:19|20)\d{2}(?=年|年度|\b)/g,'年份'],
    [/全年|上半年|下半年|\d{1,2}月(?:\d{1,2}日)?|一季度|二季度|三季度|四季度|第一季度|第二季度|第三季度|第四季度|[1-4]季度|截至\d{1,2}月|前\d{1,2}月/g,'统计时期'],
    [/万元\/人|元\/人|万亿元|亿元|万元|美元|人民币|万人次|万人|人次|万吨|万家|万户|万台|万元\/人|元\/人|平方公里|平方米|亿元|万元|元|吨|家|户|台|%|％/g,'单位'],
    [/全市|全区|全县|市辖区|财年|自然年|规模以上|规上|全口径|规下|规模以下|常住人口|户籍人口|同比|环比|累计|当期|不变价|现价/g,'统计口径']
  ];
  for(var i=0;i<patterns.length;i++){
    var pattern=patterns[i][0],a=tokens(left,pattern)||tokens(name,pattern),b=tokens(right,pattern)||tokens(name,pattern);
    a=a.replace(/规上/g,'规模以上').replace(/规下/g,'规模以下').replace(/％/g,'%');b=b.replace(/规上/g,'规模以上').replace(/规下/g,'规模以下').replace(/％/g,'%');
    var expected=tokens(name,pattern).replace(/规上/g,'规模以上').replace(/规下/g,'规模以下').replace(/％/g,'%');
    if(a!==b||expected&&a!==expected||i===0&&a.indexOf('|')>=0)return patterns[i][1]+'不同或信息不全，请分别保留并核实';
  }
  // Explicit region/company names must agree; bare values inherit the indicator's subject.
  var subject=/[\u4e00-\u9fff]{2,12}?(?:省|市|县|区)|[\u4e00-\u9fffA-Za-z]{2,24}(?:有限公司|集团公司)/g;
  function subjects(text){return tokens(text.replace(/(?:19|20)\d{2}年|地区生产总值|实现|完成|位于|来自|全市|全区|全县/g,''),subject);}
  var a=subjects(left)||subjects(name),b=subjects(right)||subjects(name);
  if(a&&b&&a!==b)return '主体或地区不同，请分别保留并核实';
  return '';
}
async function materialSaveText(key,sectionIndex,effectiveIndex,text,comparison){
  text=String(text||'').trim();if(!text)throw new Error('内容不能为空');
  var project=PROJECTS[key],epoch=typeof _authEpoch==='number'?_authEpoch:0;
  var body=materialEditBody(key,sectionIndex,effectiveIndex,text);
  if(comparison){var issue=materialComparisonIssue(comparison);if(issue)throw new Error(issue);body.verificationComparison=comparison;}
  if(effectiveIndex===null){
    var duplicate=materialEffectiveKnown(project,sectionIndex,key).find(function(item){return item&&item._kbEditId&&item.text===text;});
    if(duplicate)return materialEditRecord(key,duplicate);
  }
  var record=await materialRequestEdit(body);
  if(!materialApplyReceipt(key,record,epoch))throw new Error('登录状态已变化，保存结果未载入。');
  return record;
}
async function materialDeleteRevision(key,record){
  var epoch=typeof _authEpoch==='number'?_authEpoch:0;
  var sectionIndex=record.sectionIndex,project=PROJECTS[key];
  if(record.sourceIndex===null&&project&&Array.isArray(project.kb)){
    var indices=[];project.kb.forEach(function(section,index){if(section.t===record.sectionTitle)indices.push(index);});
    if(indices.length===1)sectionIndex=indices[0];
  }
  var body={projectKey:key,sectionIndex:sectionIndex,sectionTitle:record.sectionTitle,sourceIndex:record.sourceIndex,sourceItem:record.sourceItem,
    baseReportVersion:record.baseReportVersion,editId:record.id,expectedRevision:record.revision,action:'delete',resetGen:typeof RESET_GEN==='undefined'?null:RESET_GEN};
  var result=await materialRequestEdit(body);
  if(!materialApplyReceipt(key,result,epoch))throw new Error('登录状态已变化，保存结果未载入。');
  return result;
}
function materialEscape(value){return String(value==null?'':value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
var MATERIAL_DRAFT=null;
function materialResetSession(){
  MATERIAL_DRAFT=null;
  if(typeof kbEditSession!=='undefined')kbEditSession=null;
  if(typeof window!=='undefined'){window._pendingConflicts=null;window._opsKbEditContext=null;}
  if(typeof document==='undefined')return;
  ['kbEditorPanel','kbEditorDiscard','kbDetailModal','kbHistoryDrawer','conflictModal','ragCommitModal'].forEach(function(id){var node=document.getElementById(id);if(node&&typeof node.remove==='function')node.remove();});
  if(typeof document.querySelectorAll==='function')Array.from(document.querySelectorAll('.modal-layer')).forEach(function(node){if(typeof node.remove==='function')node.remove();});
}
function openLongTermMaterial(key,text){
  var project=PROJECTS[key];if(!project||!Array.isArray(project.kb)||!project.kb.length){toast('请先建立资料分区');return;}
  MATERIAL_DRAFT={key:key,epoch:typeof _authEpoch==='number'?_authEpoch:0,busy:false};
  openModal('保存为长期材料 · '+materialEscape(project.city),
    '<div id="materialSaveForm"><p>保存后可在新会话中检索，内容仍需核验。新年份、新主体或不同统计口径的数据，请追加保存；纠正原记录前，请确认属于同一数据项。</p>'+
    '<div class="material-save-fields"><div class="material-save-field"><label for="materialSection">资料分区</label><select id="materialSection" onchange="materialRefreshTargets()">'+project.kb.map(function(section,index){return '<option value="'+index+'">'+materialEscape(section.t)+'</option>';}).join('')+'</select></div>'+
    '<div class="material-save-field"><span id="materialTargetFieldLabel" class="material-save-label">保存方式</span><input type="hidden" id="materialTarget" value="-1">'+
    '<details id="materialTargetPicker" ontoggle="if(this.open)this.scrollIntoView({block:\'nearest\'})"><summary id="materialTargetSummary" aria-labelledby="materialTargetFieldLabel materialTargetLabel"><span id="materialTargetLabel">追加为独立补充材料</span><span aria-hidden="true">⌄</span></summary>'+
    '<div id="materialTargetPanel"><div class="material-target-search"><label for="materialTargetSearch">搜索当前分区的原记录</label><div class="material-target-search-controls">'+
    '<input id="materialTargetSearch" type="search" maxlength="120" placeholder="关键词或条目序号，如 #20" autocomplete="off" aria-controls="materialTargetOptions" aria-describedby="materialTargetCount" oninput="materialFilterTargets()">'+
    '<button type="button" class="material-target-clear" onclick="materialClearTargetSearch()">清空</button></div><p id="materialTargetCount" role="status" aria-live="polite"></p></div>'+
    '<fieldset id="materialTargetOptions" aria-label="选择保存方式"></fieldset><p id="materialTargetEmpty" hidden>未找到匹配的原记录，请更换关键词或切换资料分区。</p></div></details></div></div>'+
    '<section id="materialTargetPreview" hidden aria-live="polite"><strong>将纠正的原记录</strong><p id="materialTargetPreviewText"></p></section>'+
    '<div class="material-save-field"><label for="materialText">确认保存的原文</label><textarea id="materialText" rows="6">'+materialEscape(text)+'</textarea></div><p id="materialSaveError" role="alert"></p></div>',
    '<button class="secondary-button" onclick="closeModal()">取消</button><button id="materialSaveButton" class="primary-button" onclick="saveLongTermMaterial()">确认保存到云端</button>');
  var layer=document.getElementById('modalLayer');if(layer&&layer.classList)layer.classList.add('material-save-layer');
  materialRefreshTargets();
}
function materialRefreshTargets(){
  var draft=MATERIAL_DRAFT,sectionNode=document.getElementById('materialSection'),target=document.getElementById('materialTarget'),options=document.getElementById('materialTargetOptions');if(!draft||!sectionNode||!target||!options)return;
  var index=Number(sectionNode.value),project=PROJECTS[draft.key];
  draft.sectionIndex=index;draft.items=materialEffectiveKnown(project,index,draft.key);
  draft.searchKeys=draft.items.map(function(item,i){var text=item&&typeof item==='object'?item.text:item;return materialSearchValue('第'+(i+1)+'条原记录 '+String(text||''));});
  var search=document.getElementById('materialTargetSearch');if(search)search.value='';
  options.innerHTML='<label class="material-target-option" data-material-target="-1"><input type="radio" name="materialTargetChoice" value="-1" checked onchange="materialSelectTarget(this.value)"><span>追加为独立补充材料<small>保留已有记录，单独保存这次输入。</small></span></label>'+draft.items.map(function(item,i){var text=item&&typeof item==='object'?item.text:item,disabled=item&&item._kbEditStatus==='needs_review';return '<label class="material-target-option'+(disabled?' is-disabled':'')+'" data-material-target="'+i+'"><input type="radio" name="materialTargetChoice" value="'+i+'"'+(disabled?' disabled':'')+' onchange="materialSelectTarget(this.value)"><span>'+(disabled?'旧修订待复核（请另选当前原文）':'纠正第 '+(i+1)+' 条原记录')+'<small>'+materialEscape(String(text||''))+'</small></span></label>';}).join('');
  materialSelectTarget(-1,false);
}
function materialSearchValue(value){return String(value||'').normalize('NFKC').toLowerCase().replace(/\s+/g,' ').trim();}
function materialFilterTargets(){
  var draft=MATERIAL_DRAFT,search=document.getElementById('materialTargetSearch'),options=document.getElementById('materialTargetOptions');
  if(!draft||!search||!options||typeof options.querySelectorAll!=='function')return;
  var query=materialSearchValue(search.value),number=/^(?:#|第)(\d+)(?:条(?:原记录)?)?$/.exec(query.replace(/\s+/g,''));
  var terms=query.split(' ').filter(Boolean),total=draft.items.length,matches=0,visible=[];
  Array.from(options.querySelectorAll('[data-material-target]')).forEach(function(row){
    var index=Number(row.getAttribute('data-material-target'));
    if(index<0){row.hidden=false;return;}
    var key=draft.searchKeys[index]||'',found=number?index+1===Number(number[1]):terms.every(function(term){return key.indexOf(term)>=0;});
    row.hidden=!found;if(found){matches++;visible.push(index);}
  });
  var target=document.getElementById('materialTarget'),selected=target?Number(target.value):-1,count=document.getElementById('materialTargetCount'),empty=document.getElementById('materialTargetEmpty'),panel=document.getElementById('materialTargetPanel');
  if(count)count.textContent=(query?'匹配 '+matches+' / '+total+' 条原记录':'共 '+total+' 条原记录，多个关键词用空格分隔')+(selected>=0&&visible.indexOf(selected)<0?'；已选第 '+(selected+1)+' 条不匹配':'');
  if(empty){empty.hidden=matches!==0;empty.textContent=total?'未找到匹配的原记录，请更换关键词或切换资料分区。':'当前分区暂无原记录，可追加独立材料，或切换资料分区。';}if(panel)panel.scrollTop=0;
}
function materialClearTargetSearch(){
  var search=document.getElementById('materialTargetSearch');if(!search)return;search.value='';materialFilterTargets();if(search.focus)search.focus();
}
function materialSelectTarget(value,closePicker){
  var draft=MATERIAL_DRAFT,index=Number(value);if(!draft||draft.busy||!Number.isInteger(index)||index< -1||index>=draft.items.length)return false;
  if(index>=0&&draft.items[index]&&draft.items[index]._kbEditStatus==='needs_review')return false;
  var target=document.getElementById('materialTarget'),label=document.getElementById('materialTargetLabel'),preview=document.getElementById('materialTargetPreview'),text=document.getElementById('materialTargetPreviewText'),picker=document.getElementById('materialTargetPicker');
  if(!target)return false;target.value=String(index);
  if(label)label.textContent=index<0?'追加为独立补充材料':'纠正第 '+(index+1)+' 条原记录';
  if(preview)preview.hidden=index<0;
  var item=index>=0?draft.items[index]:null;
  if(text)text.textContent=index<0?'':String(item&&typeof item==='object'?item.text:item||'');
  materialFilterTargets();
  if(picker)picker.open=false;
  if(closePicker!==false){var summary=document.getElementById('materialTargetSummary');if(summary&&summary.focus)summary.focus();}
  return true;
}
async function saveLongTermMaterial(){
  var draft=MATERIAL_DRAFT;if(!draft||draft.busy)return;
  var errorNode=document.getElementById('materialSaveError'),button=document.getElementById('materialSaveButton');
  try{
    if(draft.epoch!==(typeof _authEpoch==='number'?_authEpoch:0))throw new Error('登录状态已变化，请重新打开保存。');
    var target=Number(document.getElementById('materialTarget').value),text=document.getElementById('materialText').value;
    var current=materialEffectiveKnown(PROJECTS[draft.key],draft.sectionIndex,draft.key);
    if(!Number.isInteger(target)||target< -1||target>=current.length||target>=0&&current[target]&&current[target]._kbEditStatus==='needs_review')throw new Error('请选择一条可纠正的当前原记录，或追加为独立补充材料。');
    if(target>=0&&!materialValueEqual(current[target],draft.items[target]))throw new Error('该资料已更新，请重新打开后再纠正。');
    draft.busy=true;if(button)button.disabled=true;
    await materialSaveText(draft.key,draft.sectionIndex,target<0?null:target,text);
    if(draft.epoch!==(typeof _authEpoch==='number'?_authEpoch:0)||MATERIAL_DRAFT!==draft)return;
    closeModal();MATERIAL_DRAFT=null;
    if(typeof AUTH!=='undefined'&&AUTH&&AUTH.scope==='admin'&&typeof renderOpsV2==='function')renderOpsV2();else if(typeof render==='function')render();
    toast('已保存到云端，新会话可检索这条材料；内容仍需核验。');
  }catch(error){if(errorNode)errorNode.textContent=error.message||'尚未保存，请重试';}
  finally{draft.busy=false;if(button)button.disabled=false;}
}
