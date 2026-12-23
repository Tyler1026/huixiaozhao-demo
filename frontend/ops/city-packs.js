/* Public city research is independent of legacy report requests. Nothing on
   this screen enters the generic workspace snapshot or browser outbox. */
var opsCityPacks=(function(){
  'use strict';
  var esc=_authEscape, endpoint='/api/city-packs';
  var phases={queued:'排队中',collecting:'采集资料',extracting:'提取事实',reviewing:'核对原文',supplementing:'补充检索',ready:'已完成',failed:'生成失败'};
  var verdicts={verified:'已核验',pending:'待核',conflict:'冲突'};
  var page=null;
  function admin(){return AUTH&&AUTH.scope==='admin'&&window._opsDataReady;}
  function active(state){return !!state&&page===state&&state.epoch===_authEpoch&&admin()&&opsTab==='reports';}
  function reset(){
    if(page)clearTimeout(page.timer);
    page=null;
  }
  function nav(){
    if(!admin())return '';
    return '<div class="ops-ui-subnav" role="group" aria-label="报告类型">'+['报告与月度更新','城市包'].map(function(name,i){
      var selected=!!i===!!page;
      return '<button type="button" class="ops-ui-subnav-button'+(selected?' is-active':'')+'" aria-pressed="'+selected+'" onclick="opsCityPacks.open('+!!i+')">'+name+'</button>';
    }).join('')+'</div>';
  }
  function open(enabled){
    if(!admin()||opsTab!=='reports'||enabled===!!page)return;
    reset();
    if(!enabled){renderOpsV2();return;}
    page={epoch:_authEpoch,packs:[],workspaces:[],detail:null,loading:'',message:'',error:'',filter:'all',target:'',timer:null};
    return refresh();
  }
  function ongoing(pack){return pack.status!=='ready'&&pack.status!=='failed';}
  function schedule(state){
    clearTimeout(state.timer);
    if(!active(state)||!(state.detail?[state.detail]:state.packs).some(ongoing))return;
    state.timer=setTimeout(function(){
      if(!active(state))return;
      if(document.hidden){schedule(state);return;}
      refresh(true);
    },state.error?15000:6000);
  }
  function checkPack(pack,id){
    if(!pack||typeof pack.id!=='string'||!pack.id||(id&&id!==pack.id)||
       typeof pack.city!=='string'||!pack.city.trim()||typeof pack.province!=='string'||!pack.province.trim()||
       !Number.isInteger(pack.version)||typeof pack.status!=='string'||!Object.prototype.hasOwnProperty.call(phases,pack.status)){
      throw new Error('城市包信息不完整，请刷新后核对。');
    }
    return pack;
  }
  function deliveries(pack){return Array.isArray(pack.deliveries)?pack.deliveries:[];}
  // Keep in lockstep with city_pack_store.region_key. A blank province,
  // a partial name or a duplicate workspace ID must never pick a recipient.
  function region(value){
    function clean(name,suffixes){
      if(typeof name!=='string')return '';
      name=name.trim().normalize('NFKC');
      if(!/^[\u3400-\u9fff·]{2,32}$/.test(name))return '';
      var suffix=suffixes.find(function(s){return name.endsWith(s)&&name.length>s.length+1;});
      return suffix?name.slice(0,-suffix.length):name;
    }
    var province=clean(value.province,['壮族自治区','维吾尔自治区','回族自治区','自治区','省','市']);
    var city=clean(value.city,['市']);
    return province&&city?province+'/'+city:'';
  }
  function matching(pack,w){
    return w&&typeof w.key==='string'&&w.key.trim()&&region(w)&&region(w)===region(pack);
  }
  function canRetry(pack){
    return pack.status==='failed'&&!page.packs.some(function(p){return p.version>pack.version&&region(p)===region(pack);});
  }
  function label(w){return (w.orgName||'地区主工作区')+' · '+w.key;}
  function receive(state,body,data){
    if(body.action==='list'){
      if(!Array.isArray(data.packs)||!Array.isArray(data.workspaces))throw new Error('无法读取城市包与园区，请刷新后重试。');
      var packs=data.packs.map(function(pack){return checkPack(pack);});
      var seen=new Set(),duplicates=new Set();
      data.workspaces.forEach(function(w){if(w&&seen.has(w.key))duplicates.add(w.key);if(w)seen.add(w.key);});
      state.workspaces=data.workspaces.filter(function(w){return w&&!duplicates.has(w.key);});
      state.packs=packs.sort(function(a,b){return b.createdAt-a.createdAt||b.version-a.version;});
      state.detail=null;
      return;
    }
    var pack=checkPack(data.pack,body.id);
    var previous=body.id&&state.packs.find(function(item){return item.id===body.id;});
    if(previous&&(previous.version!==pack.version||region(previous)!==region(pack)))
      throw new Error('城市包地区或版本发生变化，请返回列表重新核对。');
    if(body.action==='publish'){
      if(pack.status!=='ready'||
         !deliveries(pack).some(function(d){return d.key===body.projectKey;})){
        throw new Error('尚未确认发布结果，请刷新后核对园区记录。');
      }
      state.message='已发布到 '+label(state.workspaces.find(function(w){return w.key===body.projectKey;}));
      state.target='';
    }
    if(body.action==='detail'||body.action==='publish'){
      if(!state.detail||pack.id!==state.detail.id){state.filter='all';state.target='';}
      state.detail=pack;
    }else{
      // create/retry receipts are summaries, even when a job finishes quickly.
      state.detail=null;
      state.message=body.action==='create'?'已提交城市包任务，可在下方查看进度。':'已提交重试。';
    }
    state.packs=[pack].concat(state.packs.filter(function(p){return p.id!==pack.id;}));
  }
  async function request(body,quiet){
    var state=page;
    if(!active(state)||state.loading)return false;
    clearTimeout(state.timer);
    state.loading=body.action;
    if(!quiet){state.error='';state.message='';renderOpsV2();}
    var ok=false;
    try{
      var data=await _authJson(endpoint,body);
      if(!active(state))return false;
      receive(state,body,data);state.error='';ok=true;
    }catch(error){
      if(!active(state))return false;
      state.error=typeof error.code==='string'&&/[\u3400-\u9fff]/.test(error.code)&&error.status!==401?error.code:(error.message||'操作未完成，请刷新重试。');
    }finally{
      if(active(state)){state.loading='';renderOpsV2();schedule(state);}
    }
    if(ok&&body.action==='publish'&&typeof opsSyncPoll==='function')opsSyncPoll(true);
    return ok;
  }
  function refresh(quiet){
    if(!active(page))return;
    return request(page.detail?{action:'detail',id:page.detail.id}:{action:'list'},quiet);
  }
  function choose(id){
    if(!active(page)||page.loading)return;
    if(!id){page.detail=null;page.target='';return refresh();}
    if(page.packs.some(function(pack){return pack.id===id;}))return request({action:'detail',id:id});
  }
  function create(){
    if(!active(page)||page.loading||page.detail)return;
    var province=document.getElementById('packProvince'),city=document.getElementById('packCity');
    if(!province||!city||!region({province:province.value,city:city.value})){toast('请填写完整的中文省级地区和城市名称');return;}
    return request({action:'create',province:province.value.trim(),city:city.value.trim()});
  }
  function retry(id){
    if(!active(page)||!page.packs.some(function(pack){return pack.id===id&&canRetry(pack);}))return;
    return request({action:'retry',id:id});
  }
  function publish(){
    if(!active(page)||page.loading||!page.detail||page.detail.status!=='ready')return;
    var pack=page.detail,select=document.getElementById('opsPackTarget');
    var workspace=page.workspaces.find(function(w){return select&&w.key===select.value&&w.key===page.target&&matching(pack,w);});
    if(!workspace){toast('请明确选择同省市的目标园区');return;}
    var text='确定将「'+pack.province+' · '+pack.city+' · V'+pack.version+'」发布到「'+label(workspace)+'」？\n将更新园区基础报告和公开资料，如已有城市包将替换当前版本。园区私有资料和原报告历史将保留。已开启的月报仍会生成，需手动发布。';
    var gaps=pack.stats&&pack.stats.gaps;
    if(Array.isArray(gaps)&&gaps.length)text+='\n尚无核验事实的类别包括'+gaps.join('、')+'，这些类别的原基础资料也会被替换。';
    if(confirm(text))return request({action:'publish',id:pack.id,projectKey:workspace.key});
  }
  function filter(value){
    if(!active(page)||!page.detail||!['all','verified','pending','conflict','report'].includes(value))return;
    page.filter=value;renderOpsV2();
  }
  function button(name,method,id,primary){
    var command='opsCityPacks.'+method+'('+(id?JSON.stringify(id):'')+')';
    return '<button type="button" class="ops-ui-button'+(primary?' is-primary':'')+'" onclick="'+esc(command)+'"'+(page.loading?' disabled':'')+'>'+esc(name)+'</button>';
  }
  function researchUsage(metrics){
    var rows=metrics&&metrics.searchReceipts;
    if(!Array.isArray(rows)||!rows.length)return '';
    var attempts=0,issues=[];
    var tiers=[['high','DeepSeek High'],['max','DeepSeek Max'],['gpt','GPT']].map(function(pair){
      var calls=rows.filter(function(r){return r&&r.tier===pair[0];});
      var originals=0,links=0,denied=false;
      calls.forEach(function(r,index){
        if(r.httpStatus===401||r.httpStatus===403){
          if(!r.id||!calls.slice(index+1).some(function(next){return next.id===r.id;}))denied=true;
        }
        else if(Array.isArray(r.documents)&&r.documents.length)originals++;
        else if(Array.isArray(r.candidateIds)&&r.candidateIds.length)links++;
      });
      attempts+=calls.length;
      if(denied)issues.push(pair[1]);
      var results=calls.length?'（取得原文 '+originals+'，'+(links?'仅有链接 '+links+'，':'')+'失败 '+(calls.length-originals-links)+'）':'';
      return '<span>'+pair[1]+' '+calls.length+' 次'+results+'</span>';
    });
    if(!attempts)return '';
    var cost=metrics.cost||{};
    var metered=Number.isFinite(cost.estimatedCNY)&&cost.estimatedCNY>=0&&Number.isSafeInteger(cost.unmetered)&&cost.unmetered>=0;
    return '<div class="pack-line">联网检索'+tiers.join('')+'</div>'+
      (issues.length?'<p class="pack-warning">'+issues.join('、')+' 配置异常，请检查接口密钥和访问权限。</p>':'')+
      (metered?'<p>城市包已计量部分估算费用 ¥'+cost.estimatedCNY.toFixed(2)+' · 未计量 '+cost.unmetered+' 次</p>':'');
  }
  function summary(pack,showUsage){
    var s=pack.stats||{},details=[['documents','份资料'],['verified','条已核验'],['pending','条待核'],['conflict','条冲突'],['queries','次检索'],['reused','份原文复用'],['modelCalls','次模型调用']];
    var gaps=pack.status==='ready'&&Array.isArray(s.gaps)?s.gaps.join('、'):'';
    if(s.failedQueries>0&&!(pack.progress||'').includes('项采集未完成'))details.push(['failedQueries','项采集未完成']);
    var finished=pack.status==='ready'||pack.status==='failed';
    var seconds=Math.max(0,Math.floor(((finished?pack.updatedAt:Date.now())-pack.createdAt)/1000));
    var duration=Number.isFinite(seconds)?' · 含排队 '+Math.floor(seconds/60)+' 分 '+(seconds%60)+' 秒':'';
    var waiting=pack.status==='queued'&&Number.isFinite(pack.updatedAt)&&Date.now()-pack.updatedAt>180000;
    return '<div class="pack-copy"><div class="pack-line"><strong>'+esc(pack.province)+' · '+esc(pack.city)+' · V'+pack.version+'</strong>'+
      '<span class="ops-ui-badge pack-'+pack.status+'">'+phases[pack.status]+'</span></div>'+
      (waiting?'<p class="pack-warning">任务尚未启动，请检查研究服务是否已配置并运行。</p>':'')+
      (pack.error?'<p class="pack-warning">'+esc(pack.error)+'</p>':pack.progress?'<p>'+esc(pack.progress)+'</p>':'')+
      (gaps&&!(pack.progress||'').includes(gaps)?'<p>暂无已核验事实的类别 · '+esc(gaps)+'</p>':'')+
      '<p>'+details.filter(function(pair){return Number.isFinite(s[pair[0]]);}).map(function(pair){return s[pair[0]]+' '+pair[1];}).join(' · ')+'</p>'+
      (showUsage?researchUsage(pack.metrics):'')+
      '<small>更新于 '+esc(opsDate(pack.updatedAt||pack.createdAt))+duration+' · 已发布至 '+new Set(deliveries(pack).map(function(d){return d.key;})).size+' 个工作区</small></div>';
  }
  function list(){
    var rows=page.packs.map(function(pack){
      return '<article class="pack-row">'+summary(pack)+'<div class="pack-line">'+button('查看详情','choose',pack.id)+
        (canRetry(pack)?button('重试','retry',pack.id,true):'')+'</div></article>';
    }).join('');
    return '<section class="ops-ui-card pack-new"><div class="pack-copy"><h2>生成城市包</h2><p>填写省市即可开始。同城已有完成版本时，将增量更新。</p></div>'+
      '<form class="pack-form" onsubmit="event.preventDefault();opsCityPacks.create()">'+
      '<label class="ops-ui-filter">省级地区<input id="packProvince" required maxlength="32" placeholder="例如 浙江省"></label>'+
      '<label class="ops-ui-filter">城市 / 区县<input id="packCity" required maxlength="32" placeholder="例如 湖州市"></label>'+
      '<button class="ops-ui-button is-primary" type="submit"'+(page.loading?' disabled':'')+'>'+(page.loading==='create'?'提交中…':'生成城市包')+'</button></form></section>'+
      '<section class="ops-ui-card"><header class="ops-ui-card-head"><h2>城市包记录</h2>'+button('刷新','refresh')+'</header>'+
      (rows||'<p class="pack-empty">'+(page.loading?'正在读取城市包…':page.error?'读取失败，请刷新。':'暂无城市包。填写省市，生成第一版。')+'</p>')+'</section>';
  }
  function destination(pack){
    var candidates=page.workspaces.filter(function(w){return matching(pack,w);});
    var options=candidates.map(function(w){return '<option value="'+esc(w.key)+'"'+(page.target===w.key?' selected':'')+'>'+esc(label(w))+'</option>';}).join('');
    var history=deliveries(pack).map(function(d){
      var w=candidates.find(function(item){return item.key===d.key;});
      return '<li>'+esc(w?label(w):d.key)+' · '+esc(opsDate(d.ts))+'</li>';
    }).join('');
    return '<section class="ops-ui-card pack-destination"><h2>发布到园区</h2><p>仅发布已核验事实。待核和冲突项留在管理端。启用月报的园区仍会按期生成报告，由管理员核对后手动发布。</p>'+
      (options?'<div class="pack-form"><label class="ops-ui-filter">目标工作区<select id="opsPackTarget" autocomplete="off" onchange="opsCityPacks.select(this.value)"'+(page.loading?' disabled':'')+'><option value="">请选择同省市的园区</option>'+options+'</select></label>'+
        button(page.loading==='publish'?'发布中…':'确认发布','publish',null,true)+'</div>':'<p>没有省市信息匹配的工作区。请在「地区与邀请码」核对园区后重新打开城市包。</p>')+
      (history?'<details><summary>发布记录（'+deliveries(pack).length+'）</summary><ul>'+history+'</ul></details>':'')+'</section>';
  }
  function evidence(row){
    var href='';
    try{
      var url=new URL(row.url);
      if((url.protocol==='https:'||url.protocol==='http:')&&!url.username&&!url.password)href=url.href;
    }catch(_){}
    var name=esc(row.title||row.doc_id||'来源原文');
    return '<blockquote>'+(href?'<a href="'+esc(href)+'" target="_blank" rel="noopener noreferrer">'+name+' ↗</a>':name)+
      (row.scope==='first_20_pages'?' <small>PDF 仅核对前 20 页</small>':'')+
      '<p>'+esc(row.quote||'暂无原文摘录')+'</p></blockquote>';
  }
  function verdict(row){return Object.prototype.hasOwnProperty.call(verdicts,row.status)?row.status:'pending';}
  function fact(row){
    var status=verdict(row);
    var location=row.location_basis==='name_only'?'仅有名称线索，实际所在地待核':row.location;
    var meta=[row.topic,row.kind==='stat'?'统计数据':row.kind==='event'?'事件':row.kind,location,row.period].filter(Boolean).join(' · ');
    var sources=Array.isArray(row.evidence)?row.evidence:[];
    return '<article class="pack-fact"><div class="pack-line"><span class="ops-ui-badge pack-'+status+'">'+verdicts[status]+'</span><small>'+esc(meta)+'</small></div>'+
      '<h3>'+esc([row.subject,row.predicate,row.value].filter(function(v){return v!=null&&v!=='';}).join(' '))+'</h3>'+
      (row.reason?'<p>'+esc(row.reason)+'</p>':'')+
      (sources.length?'<details><summary>查看原文与来源（'+sources.length+'）</summary>'+sources.map(evidence).join('')+'</details>':'<small>暂无可查原文</small>')+'</article>';
  }
  function detail(pack){
    var facts=Array.isArray(pack.facts)?pack.facts:[];
    var filters=[['all','全部事实'],['verified','已核验'],['pending','待核'],['conflict','冲突'],['report','报告正文']];
    var tabs=filters.map(function(pair){
      var id=pair[0],on=page.filter===id;
      var count=id==='report'?'':(id==='all'?facts.length:facts.filter(function(f){return verdict(f)===id;}).length);
      return '<button type="button" class="ops-ui-subnav-button'+(on?' is-active':'')+'" aria-pressed="'+on+'" onclick="'+opsHandler('opsCityPacks.filter',id)+'">'+pair[1]+' '+count+'</button>';
    }).join('');
    var body=page.filter==='report'?'<div class="pack-report">'+esc(pack.report||'暂无报告正文')+'</div>':
      facts.filter(function(f){return page.filter==='all'||verdict(f)===page.filter;}).map(fact).join('');
    return '<section class="ops-ui-card"><header class="ops-ui-card-head">'+button('返回列表','choose')+button('刷新进度','refresh')+'</header>'+
      '<div class="pack-row">'+summary(pack,true)+(canRetry(pack)?button('重试','retry',pack.id,true):'')+'</div></section>'+
      (pack.status==='ready'?destination(pack):'')+
      '<section class="ops-ui-card"><div class="ops-ui-subnav" role="group" aria-label="核验状态">'+tabs+'</div>'+
      (body||'<p class="pack-empty">'+(ongoing(pack)?'正在整理材料，进度会自动更新。':'暂无符合条件的事实。')+'</p>')+'</section>';
  }
  function view(){
    if(!active(page))return '';
    return '<div class="city-packs" aria-busy="'+!!page.loading+'">'+
      (page.error?'<p role="alert" class="pack-warning">'+esc(page.error)+'</p>':page.message?'<p role="status">'+esc(page.message)+'</p>':'')+
      (page.detail?detail(page.detail):list())+'</div>';
  }
  return {reset:reset,nav:nav,open:open,refresh:refresh,choose:choose,create:create,retry:retry,publish:publish,filter:filter,
    select:function(key){if(active(page))page.target=key;},isOpen:function(){return active(page);},
    scope:function(){return active(page)?'packs:'+(page.detail?page.detail.id:'list'):'reports';},view:view};
})();
