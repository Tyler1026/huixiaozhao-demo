/* ===== 每秒轻量刷新：只更新计时文字，不重绘整页 ===== */
setInterval(function(){
  if(!_rrAdminReady())return;
  var r=(REPORT_REQUESTS||[]).find(function(x){return x.status==='running';});
  if(!r) return;
  var el=document.getElementById('rrElapsed');
  if(el){
    // 正式运行时间 = 服务端累计 activeMs + 距最近一次上报的实时增量（仅当上报未断流时）
    var liveDelta=r.progressTs?Math.max(0,Math.min(Date.now()-r.progressTs,6*60000)):0;
    var ms=(r.activeMs!=null)?(r.activeMs+liveDelta):(Date.now()-(r.claimTs||r.ts));
    var s=Math.floor(ms/1000)%60,m=Math.floor(ms/60000)%60,h=Math.floor(ms/3600000);
    el.textContent=(r.engine==='full-v1'?'报告耗时 ':'有效运行 ')+(h?h+':':'')+('0'+m).slice(-2)+':'+('0'+s).slice(-2);
  }
  var up=document.getElementById('rrLastUpd');
  if(up&&r.progressTs){
    var sec=Math.floor((Date.now()-r.progressTs)/1000);
    up.textContent=(sec<60?sec+' 秒前更新':Math.floor(sec/60)+' 分钟前更新');
  }
},1000);
function rrHtml(value){return String(value==null?'':value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');}
function rrInlineString(value){return rrHtml(String(value==null?'':value).replace(/\\/g,'\\\\').replace(/'/g,"\\'").replace(/\r/g,'\\r').replace(/\n/g,'\\n').replace(/\u2028/g,'\\u2028').replace(/\u2029/g,'\\u2029'));}
function rrReportFileLink(r,kind,label,primary){
  if(!r||r.status!=='done'||!r.files||!r.files.length||['full','short','research'].indexOf(kind)<0)return '';
  var meta=r.files.filter(function(m){return m.kind===kind;})[0];
  var name=meta&&meta.name||(r.city+(kind==='research'?'_完整研究附件.zip':kind==='short'?'_招商报告_精简版.docx':'_招商报告.docx'));
  var href='/api/report-file?requestId='+encodeURIComponent(r.id)+'&city='+encodeURIComponent(r.city)+'&kind='+encodeURIComponent(kind)+'&downloadScope=admin';
  return '<a class="ops-ui-report-download" href="'+rrHtml(href)+'" download="'+rrHtml(name)+'" style="display:inline-flex;align-items:center;flex-shrink:0;padding:6px 12px;border:1.5px solid '+(primary?'#c7d2fe':'#dce4ef')+';border-radius:8px;background:'+(primary?'#eef2ff':'#f8fafc')+';color:'+(primary?'#4338ca':'#334155')+';font-size:12px;text-decoration:none;white-space:nowrap">'+rrHtml(label)+'</a>';
}
function rrElapsed(ms){
  var m=Math.floor(ms/60000);
  return m<1?'刚刚':m<60?m+' 分钟':Math.floor(m/60)+' 小时 '+(m%60)+' 分';
}
function rrTimeSplit(r){
  // 三口径：active=有效运行（产出在推进）/ stall=空转（在线但停滞）/ gap=断点（睡眠离线）
  var liveDelta=r.progressTs?Math.max(0,Math.min(Date.now()-r.progressTs,6*60000)):0;
  var act=(r.activeMs!=null)?(r.activeMs+(r.pendingIdleMs||0)+liveDelta):(Date.now()-(r.claimTs||r.ts));
  return {active:rrElapsed(act), activeMs:act,
          stall:(r.stallMs?rrElapsed(r.stallMs):null),
          gap:(r.gapMs?rrElapsed(r.gapMs):null), gapCount:r.gapCount||0};
}
function rrRunState(r,now){
  now=now||Date.now();
  var stale=r.progressTs?Math.max(0,Math.floor((now-r.progressTs)/60000)):null;
  var names={quality:'内容校验未通过',timeout:'上游请求超时',upstream:'上游服务暂时不可用',worker_crash:'执行器已重启',configuration:'服务配置待处理'};
  if(r.engineStatus==='retry_wait')return {text:(names[r.failureCode]||'本轮未完成')+'，已保留进度并等待自动重试',stale:stale,retrying:true};
  if(r.engineStatus==='queued'||r.status==='pending')return {text:'等待执行，尚未开始研究',stale:stale,retrying:false};
  if(stale!==null && stale>5)return {text:stale+' 分钟未产出新检查点，当前执行状态待确认',stale:stale,retrying:false};
  return {text:r.attempts>1?'当前步骤第 '+r.attempts+' 次尝试':'研究进行中',stale:stale,retrying:false};
}
// 专员归属阶段（按 activity.id 分组到 6 个研判阶段）
var RR_STAGE_OF={economic_profiler:0,population_profiler:0,transport_land_profiler:0,life_support_profiler:0,industry_analyst:0,competition_scout:0,policy_researcher:0,
  chain_mapper:1,enterprise_hunter_1:2,enterprise_hunter_2:2,enterprise_hunter_3:2,fact_checker:3,scoring_engine:4,action_planner:4,compact_writer:5};
function rrSpecialistCard(f){
  var st=f.state;
  var dot=st==='delivered'?'#0aa696':st==='working'?'#0757ad':st==='partial'?'#c85b09':'#b0bac7';
  var badge=st==='delivered'?'<span style="color:#0aa696">已交付</span>':
            st==='working'?'<span style="color:#0757ad">工作中<span class="rr-runner"></span></span>':
            st==='partial'?'<span style="color:#c85b09">补充中</span>':
            '<span style="color:#b0bac7">待命</span>';
  var pct=f.min?Math.min(100,Math.round((f.lines||0)/f.min*100)):0;
  var barCol=st==='delivered'?'#0aa696':st==='partial'?'#c85b09':'#0757ad';
  var mini=(st==='queued')?'':'<div style="height:3px;border-radius:2px;background:#eef1f5;margin-top:4px;overflow:hidden"><div class="'+(st==='working'?'rr-bar-live':'')+'" style="height:100%;width:'+pct+'%;background:'+barCol+'"></div></div>';
  // 数据来源 下拉框（点击浮出，按可靠度从高到低）
  var srcTab='';
  var srcs=f.sources||[];
  if(srcs.length){
    var ok='__rrSrc_'+f.id;
    var isOpen=window[ok];
    var menu=isOpen?('<div style="position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:50;'+
        'background:#fff;border:1px solid #cdd9e8;border-radius:9px;box-shadow:0 10px 28px rgba(11,31,65,.16);'+
        'padding:8px 10px;max-height:240px;overflow:auto">'+
        '<div style="font-size:10px;color:#8492a6;margin-bottom:6px">按数据可靠度从高到低</div>'+
        srcs.map(rrSrcRow).join('')+'</div>'):'';
    srcTab='<div style="margin-top:6px;border-top:1px dashed #edf1f6;padding-top:5px"><div style="position:relative">'+
      '<button onclick="event.stopPropagation();rrToggleSrc(\''+rrInlineString(f.id)+'\')" '+
        'style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:6px;'+
        'border:1px solid '+(isOpen?'#91b7e2':'#dce4ef')+';background:'+(isOpen?'#f3f8ff':'#fff')+';'+
        'border-radius:7px;color:#0757ad;font-size:10.5px;cursor:pointer;padding:5px 9px">'+
        '<span><span data-ops-icon="source"></span> 数据来源 · '+srcs.length+' 项</span><span style="color:#8aa0bd">'+(isOpen?'▲':'▼')+'</span></button>'+
      menu+'</div></div>';
  }
  return '<div style="padding:7px 9px;border:1px solid #eef2f7;border-radius:8px;background:'+(st==='working'?'#f6faff':'#fff')+'">'+
    '<div style="display:flex;align-items:center;gap:7px">'+
      '<span style="font-size:15px;position:relative">'+rrHtml(f.avatar)+'<span class="'+(st==='working'?'rr-dot-live':'')+'" style="position:absolute;right:-2px;bottom:-1px;width:6px;height:6px;border-radius:50%;background:'+dot+';border:1.5px solid #fff"></span></span>'+
      '<b style="font-size:12px;color:#0b183b">'+rrHtml(f.name)+'</b>'+
      '<span style="font-size:10.5px;margin-left:auto">'+badge+'</span></div>'+
    '<div style="font-size:11px;color:#667590;margin-top:3px;line-height:1.5">'+rrHtml(f.action)+'</div>'+mini+srcTab+'</div>';
}
function rrToggleSrc(id){
  var key='__rrSrc_'+id;
  var cur=window[key];
  Object.keys(window).forEach(function(k){ if(k.indexOf('__rrSrc_')===0) window[k]=false; });
  window[key]=!cur;
  render();
}
function rrSrcRow(s){
  var tierMap={1:['#0aa696','权威'],2:['#0757ad','官方'],3:['#c07a12','媒体'],4:['#8492a6','行业'],5:['#9aa5b5','其他']};
  var tm=tierMap[s.tier]||tierMap[5];
  var url=/^https?:\/\//i.test(String(s.url||''))?String(s.url):'';
  var name=url?('<a href="'+rrHtml(url)+'" target="_blank" rel="noopener noreferrer" style="color:#0757ad;text-decoration:none">'+rrHtml(s.name)+' ↗</a>'):rrHtml(s.name);
  return '<div style="display:flex;align-items:center;gap:8px;font-size:11px;padding:7px 8px;border-radius:7px;border-bottom:1px solid #f2f5f9" '+
    'onmouseover="this.style.background=\'#f6faff\'" onmouseout="this.style.background=\'transparent\'">'+
    '<span style="flex:0 0 auto;min-width:34px;text-align:center;padding:2px 7px;border-radius:9px;color:#fff;background:'+tm[0]+';font-size:9.5px;font-weight:600">'+tm[1]+'</span>'+
    '<span style="color:#7a8798;flex:0 0 auto;min-width:56px">'+rrHtml(s.type)+'</span>'+
    '<span style="color:#40506a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1">'+name+'</span></div>';
}
function rrWaveRows(r){
  if(!r.waves||!r.waves.length) return '';
  var open=window.__rrWaveOpen&&window.__rrWaveOpen[r.id];
  var act=r.activity||[];
  // 按阶段分组专员
  var byStage={};
  act.forEach(function(f){var s=RR_STAGE_OF[f.id];if(s==null)return;(byStage[s]=byStage[s]||[]).push(f);});
  var rows=r.waves.map(function(w,wi){
    var ic=w.state==='done'?'<span data-ops-icon="success" data-ops-icon-size="14"></span>':w.state==='running'?'<span class="rr-spin" style="width:11px;height:11px"></span>':'<span data-ops-icon="schedule" data-ops-icon-size="14"></span>';
    var col=w.state==='done'?'#0aa696':w.state==='running'?'#0757ad':'#9aa5b5';
    // 优先用专员卡片；无 activity 时回退到原章节芯片
    var body='';
    var specs=byStage[wi];
    if(specs&&specs.length){
      body='<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:6px;margin:6px 0 2px 24px">'+
        specs.map(rrSpecialistCard).join('')+'</div>';
    } else if(w.state!=='waiting'){
      body='<div style="display:flex;flex-wrap:wrap;gap:5px;margin:4px 0 2px 24px">'+
        w.files.map(function(f){
          var fs=f.fstate||(f.done?'done':'missing');
          var sty,mark;
          if(fs==='done'){sty='background:#e4f5f3;color:#006d70';mark='<span data-ops-icon="success" data-ops-icon-size="12"></span> ';}
          else if(fs==='partial'){sty='background:#fdeef0;color:#b0364a;cursor:help';mark='<span data-ops-icon="warning" data-ops-icon-size="12"></span> ';}
          else {sty='background:#eef1f5;color:#8492a6';mark='· ';}
          var tip=f.detail?' title="'+rrHtml(f.detail)+'"':'';
          return '<span'+tip+' style="font-size:10.5px;padding:2px 8px;border-radius:9px;'+sty+'">'+mark+rrHtml(f.n)+'</span>';
        }).join('')+'</div>';
    }
    return '<div style="padding:6px 0;border-bottom:1px dashed #e9eef5">'+
      '<div style="display:flex;align-items:center;gap:8px;font-size:12px;color:'+col+'">'+
      '<span style="display:inline-flex;align-items:center">'+ic+'</span><b>'+rrHtml(w.label)+'</b>'+
      '<span style="color:#8492a6;font-weight:400">'+rrHtml(w.done)+'/'+rrHtml(w.total)+'</span>'+
      (w.state==='running'?'<span style="color:#0757ad;font-size:11px">· 进行中<span class="rr-runner"></span></span>':w.state==='waiting'?'<span style="font-size:11px;color:#b0bac7">· 等待前序完成</span>':'')+'</div>'+body+'</div>';
  }).join('');
  var liveN=act.filter(function(f){return f.state==='working';}).length;
  var doneN=act.filter(function(f){return f.state==='delivered';}).length;
  var summary=act.length?('　<span style="font-size:11px;color:#8492a6">AI 招商团队 '+act.length+' 名专员 · '+doneN+' 已交付 · '+liveN+' 工作中</span>'):'';
  // 阶段进度条（第X/共6阶段），与政府端口径统一
  var stageBar='';
  var sTot=r.stageTotal||r.waves.length, sCur=r.stageCur||1, sDone=r.stageDone||0;
  if(sTot){
    var STLABEL=['基础数据采集','产业链测绘','目标企业挖掘','数据交叉核验','匹配评分与计划','决策报告生成'];
    stageBar='<div style="margin:8px 0 4px"><div style="display:flex;gap:4px">'+
      Array.from({length:sTot}).map(function(_,i){
        var st=i<sDone?'#0aa696':(i===sCur-1?'#0757ad':'#e0e7f0');
        return '<div style="flex:1;height:5px;border-radius:3px;background:'+st+'"></div>';
      }).join('')+'</div>'+
      '<div style="font-size:11px;color:#667590;margin-top:4px">第 '+rrHtml(sCur)+' / '+rrHtml(sTot)+' 阶段 · '+rrHtml(r.stageName||STLABEL[Math.min(sCur-1,STLABEL.length-1)]||'')+'</div></div>';
  }
  return '<div style="margin-top:8px">'+stageBar+
    '<button onclick="window.__rrWaveOpen=window.__rrWaveOpen||{};window.__rrWaveOpen[\''+rrInlineString(r.id)+'\']=!'+(open?'true':'false')+';render()" '+
      'style="border:0;background:transparent;color:#0757ad;font-size:11.5px;cursor:pointer;padding:0">'+
      (open?'▾ 收起 AI 团队工作台':'▸ 展开 AI 团队工作台（'+r.waves.length+' 阶段）')+'</button>'+summary+
    (open?'<div style="margin-top:6px;padding:8px 12px;background:#fafcff;border:1px solid #eaf0f7;border-radius:8px">'+rows+'</div>':'')+
  '</div>';
}
function rrProgress(r){
  if(r.status==='paused'||r.status==='pause_requested'){
    return '<div class="ops-ui-report-policy" style="margin-top:8px;padding:10px;border:1px solid #fde68a;border-radius:8px;background:#fffbeb">'+rrHtml(rrPolicyInfo(r))+'</div>';
  }
  if(r.status!=='running') return '';
  var ts=rrTimeSplit(r);
  var fd=r.filesDone||0, ft=r.filesTotal||16;
  var pct=Math.min(96, Math.round(fd/ft*100));
  var step=r.step||'AI 研判启动中…';
  var eta=(r.etaMin!=null)?('预计还需 '+r.etaMin+' 分钟'):'完成时间以实际研判进度为准';
  var runState=rrRunState(r),staleMin=runState.stale;
  var stale=staleMin!=null&&staleMin>5;
  var lastUpd=staleMin==null?'':staleMin<1?'刚更新':staleMin+' 分钟前更新';
  var gapBadge=ts.gap?('<span title="机器睡眠/离线导致的暂停时长（'+ts.gapCount+' 次断点），不计入有效运行时间" '+
    'style="margin-left:8px;font-size:10.5px;padding:1px 7px;border-radius:9px;background:#fff0de;color:#a34c09;cursor:help"><span data-ops-icon="traceability" data-ops-icon-size="12"></span> 断点 '+ts.gap+(ts.gapCount>1?' × '+ts.gapCount:'')+'</span>'):'';
  var stallBadge=ts.stall?('<span title="机器在线但流水线产出停滞的时长（研判暂时停滞），不计入有效运行时间" '+
    'style="margin-left:6px;font-size:10.5px;padding:1px 7px;border-radius:9px;background:#fdeef0;color:#b0364a;cursor:help"><span data-ops-icon="warning" data-ops-icon-size="12"></span> 空转 '+ts.stall+'</span>'):'';
  gapBadge=stallBadge+gapBadge;
  return '<div style="margin-top:8px;padding:10px 12px;border:1px solid #e3ebf6;border-radius:8px;background:#f8fbff">'+
    '<div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;color:#3d5471;margin-bottom:7px">'+
      '<span><span class="'+(stale?'':'rr-dot-live')+'" style="display:inline-block;width:8px;height:8px;border-radius:50%;background:'+(stale?'#c85b09':'#0aa696')+';margin-right:6px"></span>'+
      '<b style="color:#0757ad" class="rr-step-glow">'+rrHtml(step)+'</b> <span style="color:'+(stale||runState.retrying?'#c85b09':'#667590')+'">（'+rrHtml(runState.text)+'）</span></span>'+
      '<span style="display:inline-flex;align-items:center"><span id="rrElapsed" style="font-variant-numeric:tabular-nums">'+(r.engine==='full-v1'?'报告耗时 ':'有效运行 ')+ts.active+'</span>'+gapBadge+'</span></div>'+
    '<div style="height:8px;border-radius:4px;background:#e6edf6;overflow:hidden;margin-bottom:7px">'+
      '<div class="'+(stale?'':'rr-bar-live')+'" style="height:100%;width:'+pct+'%;border-radius:4px;background:linear-gradient(90deg,#0757ad,#007f82);transition:width .6s"></div></div>'+
    '<div style="display:flex;justify-content:space-between;font-size:11.5px;color:#667590">'+
      '<span>已产出章节 '+fd+' / '+ft+' · '+pct+'%</span>'+
      '<span><span id="rrLastUpd">'+(lastUpd||'')+'</span>'+(lastUpd?' · ':'')+rrHtml(eta)+'</span></div>'+
    rrIssuesBanner(r)+
    (r.lastDiagnostic?'<details style="margin-top:8px"><summary>上次重试诊断（历史记录）</summary><p>'+rrHtml(rrDiagnosticInfo(r))+'</p></details>':'')+
    rrWaveRows(r)+'</div>';
}
function rrDiagnosticInfo(r){
  var diagnostic=r.lastDiagnostic;
  if(!diagnostic||typeof diagnostic!=='object')return '';
  var text='最近失败：'+(diagnostic.stage||'未记录阶段')+' / '+(diagnostic.part||'未记录小节')+'；类别 '+(diagnostic.code||'未知')+'。';
  if(Array.isArray(diagnostic.issues)&&diagnostic.issues.length)text+=' 校验原因 '+diagnostic.issues.join('、')+'。';
  var reasons={citation_unknown_url:'链接未出现在本次来源列表',citation_unsafe_link:'链接不符合安全要求',citation_prior_label:'误用了前序章节来源标签',citation_unmarked_number:'裸数字引用缺少来源标记',citation_malformed_marker:'来源标记格式无效',citation_out_of_range:'来源编号超出本次列表',citation_unbound_marker:'来源标记未闭合或未绑定',citation_repair_prose_changed:'引用修正改变了正文，已拒绝保存',citation_unbound_in_bracket:'来源编号混在其他括号说明中',citation_unbound_before_annotation:'来源编号后紧接注释或书名',citation_unbound_before_unit:'来源数字后紧接金额、年份或数量单位',citation_unbound_before_word:'来源编号后紧接正文文字',citation_unbound_parenthesized:'来源编号括号未闭合或格式无效',citation_unbound_multiline:'来源标记被跨行拆开'};
  if(Object.prototype.hasOwnProperty.call(reasons,diagnostic.citation_initial_reason))text+=' 初次引用问题：'+reasons[diagnostic.citation_initial_reason]+'。';
  if(Object.prototype.hasOwnProperty.call(reasons,diagnostic.citation_reason))text+=' 引用诊断：'+reasons[diagnostic.citation_reason]+'。';
  if(Number.isSafeInteger(diagnostic.line_count)&&Number.isSafeInteger(diagnostic.min_lines))text+=' 正文 '+diagnostic.line_count+' 行，要求 '+diagnostic.min_lines+' 行。';
  if(typeof diagnostic.http_status==='number')text+=' 上游状态 HTTP '+diagnostic.http_status+'。';
  if(diagnostic.http_status===402)text+=' '+(diagnostic.operation==='search'?'检索服务':'上游服务')+'额度或付费状态需处理，恢复后再接续。';
  if(diagnostic.operation)text+=' 操作 '+diagnostic.operation+'。';
  return text;
}
function rrPolicyInfo(r){
  var causes={manual:'管理员请求暂停',wall_time_exhausted:'已到无人介入期限',task_work_exhausted:'已到全包工作时间上限',stage_work_exhausted:'已到本章工作时间上限',quality_repeated:'连续质量核验未通过',step_attempts_exhausted:'已到本步骤启动次数上限',report_retries_exhausted:'已到全包自动重试上限',configuration:'配置需要处理',artifact:'交付需要处理'};
  var p=r.executionPolicy||{},u=p.usage||{};
  var text=r.status==='pause_requested'?'暂停已请求，当前步骤完成后停止领取新工作。':'已保留成果和累计用量。请部署人员在报告服务中接续原任务。';
  if(r.status==='paused'&&r.engine==='full-v1'&&_rrPolicyVersion(r)>0)text='已保留成果和累计用量。点击「继续生成」接续原任务。';
  if(r.status==='paused'&&rrCanAddAttempt(r))text='已保留成果和累计用量。可点击「补 1 次并继续」重试当前小节。';
  if(causes[p.pause_reason])text+=' '+causes[p.pause_reason]+'。';
  if(r.status==='paused'&&p.pause_reason==='configuration')text+=' 请先查看报告 worker 日志并修复配置或认证问题。';
  if(r.status==='paused'&&/^rr[A-Za-z0-9_-]{1,64}$/.test(r.id))text+=' 请求编号 '+r.id+'。';
  function number(value){return typeof value==='number'&&isFinite(value)&&value>=0?value:null;}
  var attempts=number(u.attempts_total),retries=number(u.retries),work=number(u.work_seconds);
  if(attempts!==null&&retries!==null)text+=' 累计启动 '+attempts+' 次，自动重试 '+retries+' 次。';
  if(work!==null)text+=' 累计工作 '+Math.floor(work/60)+' 分钟。';
  text+=' '+rrDiagnosticInfo(r);
  return text+' 次数和工作时间受限，费用需另行核对。';
}
function rrIssuesBanner(r){
  var iss=r.issues||[];
  if(!iss.length) return '';
  return '<div style="margin-top:8px;padding:9px 12px;border:1px solid #f2c3cb;border-radius:8px;background:#fdeef0">'+
    '<div style="font-size:11.5px;font-weight:700;color:#b0364a;margin-bottom:5px;display:flex;align-items:center;gap:6px">'+
      '<span><span data-ops-icon="warning" data-ops-icon-size="14"></span> '+iss.length+' 个环节未达标</span>'+
      '<span style="font-weight:400;color:#c47080">需继续补全，当前进度已保留</span></div>'+
    '<div style="display:flex;flex-direction:column;gap:3px">'+
      iss.map(function(s){
        var parts=String(s).split('：');
        return '<div style="font-size:11.5px;color:#7a2836;line-height:1.5">'+
          '<b style="color:#b0364a">'+rrHtml(parts[0]||'')+'</b>'+(parts[1]?' — '+rrHtml(parts[1]):'')+'</div>';
      }).join('')+'</div></div>';
}
function rrCanAddAttempt(row){
  var policy=row.executionPolicy||{}, remaining=policy.remaining||{};
  return policy.pause_reason==='step_attempts_exhausted'||policy.pause_reason==='report_retries_exhausted'||
    (policy.pause_reason==='quality_repeated'&&(remaining.step_attempts===0||remaining.retries===0));
}
function openReportRepair(id,version){
  if(!_rrAdminReady()){toast('请先登录管理员账号');return;}
  var row=REPORT_REQUESTS.find(function(r){return r.id===id;});
  if(!row||row.engine!=='full-v1'||row.status!=='draft_ready'||_rrPolicyVersion(row)!==version){toast('任务状态已变化，请刷新报告任务');return;}
  openModal('补全未完成章节',
    '<p>'+rrHtml(row.province+' · '+row.city)+'：保留已完成的成果，接续尚未通过核验的内容。</p>'+
    '<p>请提供 1—4 个用于政策核验的政府原文链接，每行一个。接续仍受次数和工作时间限制。</p>'+
    '<label for="rrRepairSources">政府原文链接</label><textarea id="rrRepairSources" rows="5" style="width:100%" placeholder="https://…gov.cn/…"></textarea>',
    '<button onclick="closeModal()">取消</button><button class="primary-button" onclick="submitReportRepair(\''+rrInlineString(id)+'\','+version+',this)">补证并继续生成</button>');
}
async function submitReportRepair(id,version,button){
  var input=$('#rrRepairSources');
  var sources=Array.from(new Set(String(input&&input.value||'').trim().split(/\s+/).filter(Boolean)));
  var valid=sources.length>=1&&sources.length<=4&&sources.every(function(source){
    try{var url=new URL(source);return source.length<=1000&&url.protocol==='https:'&&url.hostname.endsWith('.gov.cn')&&
      !url.username&&!url.password&&(!url.port||url.port==='443')&&url.pathname!=='/';}catch(error){return false;}
  });
  if(!valid){toast('请填写 1—4 个 HTTPS 政府原文链接（gov.cn），每行一个');return;}
  return reportControl(id,version,'repair',button,sources);
}
async function reportControl(id, version, operation, button, sources){
  if(!_rrAdminReady()){toast('请先登录管理员账号');return;}
  var label=button.textContent;
  var extra=operation==='extra';
  var unverified=operation==='unverified';
  if(extra&&!confirm('确认给当前小节补 1 次并继续？已保存的成果和累计用量会保留。'))return;
  if(unverified&&!confirm('将当前小节列为待核实，并继续可以独立生成的内容？'))return;
  var endpoint=operation==='pause'?'pause':operation==='draft'?'draft':operation==='repair'?'repair':'continue';
  button.disabled=true;
  button.textContent='提交中…';
  try {
    var response=await fetch('/api/report-'+endpoint,{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({requestId:id,version:version,extraAttempt:extra,unverified:unverified,sources:operation==='repair'?sources:undefined})
    });
    var receipt=await response.json();
    if(!response.ok||!receipt.ok||receipt.id!==id){
      toast(receipt.message||'操作未确认，请刷新报告任务后重试');
      return;
    }
    if(operation==='draft'){
      if(typeof receipt.text!=='string'||!receipt.text.trim()){toast('草稿内容无效，请刷新报告任务后重试');return;}
      var url=URL.createObjectURL(new Blob([receipt.text],{type:'text/markdown;charset=utf-8'}));
      var text=String(receipt.text||'');
      openModal('已保存的研判草稿',
        '<p>草稿仅包含已保存内容，待补小节会列在开头。</p>'+
        (text.length>40000?'<p>当前预览前 40,000 字符，下载文件包含全部内容。</p>':'')+
        '<pre style="white-space:pre-wrap;overflow:auto;max-height:60vh;font-size:12px">'+rrHtml(text.slice(0,40000))+'</pre>',
        '<button onclick="closeModal()">关闭</button><a class="primary-button" href="'+rrHtml(url)+'" download="'+rrHtml(id+'-招商研判草稿.md')+'">下载当前研判草稿</a>',
        function(){URL.revokeObjectURL(url);});
      return;
    }
    if(operation==='pause'){
      toast(receipt.status==='pause_requested'?'暂停已请求，当前步骤将在收尾后停下':'已暂停报告');
    }else{
      if(operation==='repair')closeModal();
      toast(receipt.status==='draft_ready'?'研判稿已生成，待核实事项已列入稿件':
        receipt.status==='queued'?'已接续原报告，等待报告服务领取':'仍有其他执行额度限制，请核对后再继续');
    }
    var state=await _rrJson('/api/sync?raw=1').then(_rrServerState).catch(function(){return null;});
    if(state&&_rrMergeRequests(state.REPORT_REQUESTS))render();
  } catch(error) {
    toast('未能确认操作结果，请刷新报告任务查看状态');
  } finally {
    button.disabled=false;
    button.textContent=label;
  }
}
var _rrShowArchived=false, _rrArchivePending=null;
function openReportArchive(id){
  if(!_rrAdminReady()){toast('请先登录管理员账号');return;}
  var row=REPORT_REQUESTS.find(function(r){return r.id===id;});
  if(!row||row.engine!=='full-v1'||['draft_ready','cancelled'].indexOf(row.status)<0||row.pushed||row.pushRequested||(row.files&&row.files.length)){
    toast('完整报告、已发布报告和执行中的任务不能归档');return;
  }
  var restore=row.archived===true;
  _rrArchivePending={archived:!restore,items:[{id:row.id,province:row.province,city:row.city,ts:row.ts,status:row.status,version:row.archiveVersion||0}]};
  openModal(restore?'恢复报告任务':'归档未使用的报告任务',
    '<p><b>'+rrHtml(row.province+' · '+row.city)+'</b> · '+rrHtml(new Date(row.ts).toLocaleString())+'</p>'+
    '<p>任务编号：<code>'+rrHtml(row.id)+'</code></p>'+
    '<p>状态：'+(row.status==='cancelled'?'已取消':'研判稿已生成 · 含待核实事项')+'</p>'+
    '<p>'+(restore?'恢复后重新显示在报告列表。':'归档后从默认列表移出，可在「查看已归档任务」中恢复。研究稿、运行记录和智库资料均会保留。')+'</p>',
    '<button onclick="closeModal()">取消</button><button class="primary-button" onclick="submitReportArchive(this)">'+(restore?'确认恢复此任务':'确认归档此任务')+'</button>');
}
async function submitReportArchive(button){
  if(!_rrAdminReady()||!_rrArchivePending)return;
  var pending=_rrArchivePending, epoch=typeof _authEpoch==='number'?_authEpoch:null;
  button.disabled=true;
  try{
    var response=await fetch('/api/report-archive',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pending)});
    var receipt=await response.json();
    if(!_rrAdminReady()||(epoch!==null&&epoch!==_authEpoch))return;
    if(!response.ok||!receipt.ok||!Array.isArray(receipt.requests)||receipt.requests.length!==1||
       receipt.requests[0].id!==pending.items[0].id||receipt.requests[0].archived!==pending.archived){
      toast(receipt.message||'操作未确认，请刷新列表');return;
    }
    _rrMergeRequests(receipt.requests);
    _rrArchivePending=null;
    closeModal();render();toast(pending.archived?'已归档，可随时恢复':'任务已恢复');
  }catch(error){toast('未能确认操作结果，请刷新列表查看状态');}
  finally{button.disabled=false;}
}
function rrPanel(options){
  options=options||{};
  var query=String(options.query||'').trim().toLowerCase(),status=options.status||'all';
  var escape=rrHtml;
  var requests=REPORT_REQUESTS.concat(_rrOutboxRows()).slice().reverse().filter(function(r){
    if((r.archived===true)!==_rrShowArchived)return false;
    var matches=!query||[r.province,r.city,r.id,r.by,rrWorkspaceName(r),rrWorkspaceKey(r)].join(' ').toLowerCase().indexOf(query)!==-1;
    if(status==='active')matches=matches&&!r.submissionBlocked&&['pending','running','pause_requested'].indexOf(r.status)>=0;
    else if(status==='done')matches=matches&&['done','draft_ready'].indexOf(r.status)>=0;
    else if(status==='attention')matches=matches&&(r.submissionBlocked||['failed','cancelled','blocked','paused'].indexOf(r.status)!==-1);
    return matches;
  });
  var rows=requests.map(function(r){
    var t=new Date(r.ts);var tm=(t.getMonth()+1)+'/'+t.getDate()+' '+t.getHours()+':'+('0'+t.getMinutes()).slice(-2);
    var doneInfo='';
    if(r.status==='done'){
      var dur='';
      if(r.activeMs){ dur=' · 正式运行 '+rrElapsed(r.activeMs)+(r.gapMs?'（另有断点 '+rrElapsed(r.gapMs)+'）':''); }
      else if(r.doneTs&&(r.claimTs||r.ts)){ dur=' · 耗时 '+rrElapsed(r.doneTs-(r.claimTs||r.ts)); }
      doneInfo=(r.pushed?' · 智库材料 '+(r.chunks||0)+' 条已入库':r.engine==='full-v1'?' · Word 已生成，'+(r.pushRequested?'正在发布':'待发布'):' · '+(r.files&&r.files.length?'历史 Word 可下载，':'历史报告')+'需重新生成后发布')+dur;
    }
    var serviceInfo='';
    if(r.engine==='full-v1'&&r.status==='failed'&&r.failureCode==='configuration'){
      serviceInfo=' · 报告服务配置或认证异常，已完成成果保留，需管理员处理后接续';
    }else if(r.engine==='full-v1'&&r.status==='pending'&&!r.submissionPending&&_rrEngineHealth&&_rrEngineHealth.configured===false){
      serviceInfo=' · 申请已保存，待管理员完成报告服务配置后自动开始';
    }
    var dlBtn='';
    if(r.status==='done' && r.files && r.files.length){
      dlBtn=rrReportFileLink(r,'full','研判主报告（Word）',true)+
        rrReportFileLink(r,'short','快速简报（Word）',false)+
        rrReportFileLink(r,'research','完整研究附件（ZIP）',false);
    }
    var pushCtrl='';
    if(r.status==='done'){
      if(r.pushed){
        var publishedKey=rrWorkspaceKey(r)||r.account;
        var primary=typeof opsWorkspaceList==='function'&&opsWorkspaceList().find(function(w){return w.projectKey===publishedKey;});
        pushCtrl='<span style="flex-shrink:0;font-size:12px;color:#166534;background:#f0fdf4;border:1px solid #86efac;border-radius:8px;padding:5px 11px;white-space:nowrap">'+'<span data-ops-icon="success" data-ops-icon-size="14"></span> '+(primary?(primary.orgName?'已发布至机构工作区':'已发布至地区主工作区'):'已发布 · 历史报告基础库')+'</span>';
      } else if(r.engine!=='full-v1'){
        pushCtrl='<span style="flex-shrink:0;font-size:12px;color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:5px 11px;white-space:nowrap">需重新生成后发布</span>';
      } else if(r.publicationSkipped==='newer-report-already-published'){
        pushCtrl='<span class="ops-ui-badge is-muted">已有更新版本</span>';
      } else if(r.pushRequested){
        pushCtrl='<span style="flex-shrink:0;font-size:12px;color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:5px 11px;white-space:nowrap"><span data-ops-icon="loading" data-ops-icon-size="14"></span> 推送中…</span>';
      } else {
        pushCtrl='<button onclick="pushReportToRag(\''+rrInlineString(r.id)+'\',this)" style="flex-shrink:0;padding:6px 14px;background:linear-gradient(135deg,#1a56db,#6366f1);color:#fff;border:none;border-radius:8px;font-size:12.5px;font-weight:650;cursor:pointer;white-space:nowrap">发布到工作区</button>';
      }
    }
    var continueBtn='', version=_rrPolicyVersion(r);
    if(r.engine==='full-v1'&&version>0&&!r.submissionPending){
      var buttonArgs=rrInlineString(r.id)+'\','+version+',';
      if(r.status==='paused'){
        var extra=rrCanAddAttempt(r), action=extra?'extra':'continue';
        continueBtn='<button class="primary-button" onclick="reportControl(\''+buttonArgs+'\''+action+'\',this)">'+(extra?'补 1 次并继续':'继续生成')+'</button>';
        if(r.failureCode==='quality'&&(extra||(r.executionPolicy||{}).pause_reason==='quality_repeated')){
          continueBtn+='<button onclick="reportControl(\''+buttonArgs+'\'unverified\',this)">列为待核实并继续</button>';
        }
      }else if(r.status==='running'){
        continueBtn='<button onclick="reportControl(\''+buttonArgs+'\'pause\',this)">暂停</button>';
      }
      if(r.status==='draft_ready'||((r.status==='paused'||r.status==='failed')&&r.partsDone>0)){
        continueBtn+='<button onclick="reportControl(\''+buttonArgs+'\'draft\',this)">'+
          (r.status==='draft_ready'?'下载研判稿':'下载研判草稿')+'</button>';
      }
      if(r.status==='draft_ready')continueBtn+='<button class="primary-button" onclick="openReportRepair(\''+rrInlineString(r.id)+'\','+version+')">补全未完成章节</button>';
    }
    var cancelBtn='';
    if(r.submissionBlocked){
      cancelBtn='<button onclick="_rrDiscardBlocked(\''+rrInlineString(r.id)+'\')" style="flex-shrink:0;padding:6px 12px;border:1px solid #fca5a5;border-radius:8px;background:#fff;color:#dc2626;cursor:pointer">移除未提交项</button>';
    }
    if(!r.submissionPending&&['pending','running','pause_requested','paused'].indexOf(r.status)>=0){
      cancelBtn='<button onclick="cancelReportRequest(\''+rrInlineString(r.id)+'\',this)" style="flex-shrink:0;padding:6px 12px;background:#fff;border:1.5px solid #fca5a5;border-radius:8px;font-size:12px;color:#dc2626;cursor:pointer;font-weight:600;white-space:nowrap"><span data-ops-icon="error" data-ops-icon-size="16"></span> 取消</button>';
    }
    var archiveCtrl='';
    if(r.engine==='full-v1'&&['draft_ready','cancelled'].indexOf(r.status)>=0&&!r.submissionPending&&!r.pushed&&!r.pushRequested&&!(r.files&&r.files.length)){
      archiveCtrl='<button onclick="openReportArchive(\''+rrInlineString(r.id)+'\')">'+(r.archived?'恢复任务':'归档任务')+'</button>';
    }
    if(r.archived){dlBtn='';pushCtrl='';continueBtn='';cancelBtn='';}
    return '<div class="ops-row ops-ui-report-row" data-report-id="'+escape(r.id)+'" style="align-items:flex-start;flex-direction:column"><div class="ops-ui-report-row-head" style="display:flex;align-items:center;gap:10px;width:100%">'+
      '<div class="r-ic"><span data-ops-icon="report" data-ops-icon-size="20"></span></div>'+
      '<div class="r-main"><div class="ops-ui-report-title" style="display:flex;align-items:center;gap:8px"><strong>'+escape(r.province)+' · '+escape(rrWorkspaceName(r))+'</strong>'+(r.submissionPending?'<span class="ops-badge orange">等待保存确认</span>':rrStatusBadge(r.status,r))+'</div>'+
      '<small>'+escape(r.by)+' · '+tm+' 发起'+(r.autoPublish===true&&/^\d{4}-\d{2}$/.test(r.scheduledMonth||'')?' · '+escape(r.scheduledMonth)+' 月度更新':'')+escape(doneInfo+serviceInfo)+(r.publicationSkipped==='newer-report-already-published'?' · 已有更新版本，保留当前资料':'')+(r.submissionPending?' · '+escape(r.submissionError||'正在确认，暂未进入生成队列'):'')+(r.status==='failed'&&r.failReason&&!serviceInfo?' · '+escape(r.failReason):'')+'</small></div>'+
      '<div class="ops-ui-report-actions" style="margin-left:auto;display:flex;align-items:center;gap:8px">'+dlBtn+pushCtrl+continueBtn+cancelBtn+archiveCtrl+'</div></div>'+
      rrProgress(r)+'</div>';
  }).join('')||'<div class="ops-ui-empty">'+(query||status!=='all'?'没有符合筛选条件的报告':'暂无申请记录')+'</div>';
  return '<div class="ops-ui-report-panel" style="border:1px solid var(--line);border-radius:10px;background:#fff;padding:18px 20px;margin:0 0 16px">'+
    '<div style="display:flex;align-items:center;gap:10px;margin-bottom:12px"><strong style="font-size:15px">发起城市报告生成</strong>'+
    '<span style="color:#8492a6;font-size:12px">独立报告服务 · 生成 Word 后可发布到城市智库</span></div>'+
    '<div style="color:#667590;font-size:12px;line-height:1.6;margin-bottom:12px">标准研判：每个方向15家目标企业；证据不足标待核实</div>'+
    '<div class="ops-ui-report-create" style="display:flex;gap:10px;margin-bottom:14px">'+
      '<select id="rrWorkspace" aria-label="报告目标工作区" onchange="rrSelectWorkspace(this.value)" style="flex:1 1 230px;min-width:0;max-width:100%;min-height:40px;padding:8px 11px;border:1px solid var(--line);border-radius:8px"><option value="">选择工作区（未开通地区可手填）</option>'+(typeof opsWorkspaceOptions==='function'?opsWorkspaceOptions():'')+'</select>'+
      '<input id="rrProv" aria-label="报告省份" placeholder="省份，如 湖北" style="flex:0 0 150px;min-height:40px;padding:8px 11px;border:1px solid var(--line);border-radius:8px">'+
      '<input id="rrCity" aria-label="报告城市" placeholder="城市，如 随州" style="flex:0 0 150px;min-height:40px;padding:8px 11px;border:1px solid var(--line);border-radius:8px">'+
      '<button class="primary-button" style="min-height:40px" onclick="submitReportRequest()">发起申请</button></div>'+
    '<div class="ops-ui-report-count">'+requests.length+(_rrShowArchived?' 条已归档任务':' 条报告记录')+
    ' <button onclick="_rrShowArchived=!_rrShowArchived;render()">'+(_rrShowArchived?'返回报告列表':'查看已归档任务（'+REPORT_REQUESTS.filter(function(r){return r.archived===true;}).length+'）')+'</button></div>'+
    rows+'</div>';
}





var RES_COLOR={matched:{bg:'#e4f5f3',c:'#006d70'},checking:{bg:'#ebf3fd',c:'#013582'},none:{bg:'#fff0de',c:'#a34c09'}};

var role='ops';   // 管理端
var cur=null,view='home',detailOpen=false,detailData=null,curKb=null,curDemand=null,curSub=null;
// 报告版本迭代状态（每项目一份）：{ver, finalized, patches:[补充意见], edits:{结论index:新文字}}
var REPORTSTATE={};
function rs(){var k=cur;if(!REPORTSTATE[k])REPORTSTATE[k]={ver:1,finalized:false,patches:[],edits:{}};return REPORTSTATE[k];}
function P(){return cur&&PROJECTS[cur]||{}}
