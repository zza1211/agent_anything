'use strict';
(()=>{
  const host=$('investigations'), launch=$('launch'), offline=$('offline'), field=$('instruction');
  const destination=$('destination'), runtimeNote=$('runtime-note');
  const drafts=new Map(), STORE='director.explore.drafts.v1';
  const statusLabels={running:'探索中',waiting:'等你回复',done:'已完成',failed:'未完成',
    cancelled:'已停止',stale:'依据已变',interrupted:'已中断'};
  let snapshot, last='', pollTimer, request=0, attempt=null, sending=false;

  const arr=value=>Array.isArray(value)?value:[];
  const str=value=>value==null?'':String(value);
  function normalize(raw){
    raw=raw&&typeof raw==='object'?raw:{};
    const nested=raw.exploration&&typeof raw.exploration==='object'?raw.exploration:
      raw.state&&raw.state.exploration&&typeof raw.state.exploration==='object'?raw.state.exploration:null;
    const state=nested?{...raw,...nested}:{...raw};
    state.runs=arr(state.runs);
    state.memories=arr(state.memories);
    if(state.target===undefined)state.target=null;
    if(state.error===undefined)state.error='';
    return state;
  }

  function flushDrafts(){
    try{
      const saved=Object.fromEntries(drafts);
      saved.__instruction=field.value;
      sessionStorage.setItem(STORE,JSON.stringify(saved));
    }catch{}
  }
  function loadDrafts(){
    try{
      const saved=JSON.parse(sessionStorage.getItem(STORE)||'{}');
      if(!saved||typeof saved!=='object')return;
      for(const [key,value] of Object.entries(saved)){
        if(key==='__instruction'){
          if(typeof value==='string'&&!field.value)field.value=value;
        }else drafts.set(key,value);
      }
    }catch{}
  }
  function captureDrafts(){
    host.querySelectorAll('[data-draft-key]').forEach(node=>{
      drafts.set(node.dataset.draftKey,node.type==='checkbox'?node.checked:node.value);
    });
    flushDrafts();
  }
  function restoreDrafts(){
    host.querySelectorAll('[data-draft-key]').forEach(node=>{
      if(!drafts.has(node.dataset.draftKey))return;
      const value=drafts.get(node.dataset.draftKey);
      if(node.type==='checkbox')node.checked=!!value;
      else node.value=str(value);
    });
    host.querySelectorAll('.remember-option select').forEach(node=>node.dispatchEvent(new Event('change')));
  }
  function clearRunDrafts(id){
    const prefix=String(id)+':';
    for(const key of Array.from(drafts.keys()))if(key.startsWith(prefix))drafts.delete(key);
    host.querySelectorAll('[data-draft-key]').forEach(node=>{
      if(!node.dataset.draftKey.startsWith(prefix))return;
      if(node.type==='checkbox')node.checked=true;
      else node.value='';
    });
    flushDrafts();
  }
  function storeNodeDraft(node){
    if(!node||!node.dataset||!node.dataset.draftKey)return;
    drafts.set(node.dataset.draftKey,node.type==='checkbox'?node.checked:node.value);
    flushDrafts();
  }
  host.addEventListener('input',event=>storeNodeDraft(event.target));
  host.addEventListener('change',event=>storeNodeDraft(event.target));
  field.addEventListener('input',flushDrafts);

  function v2State(){return !!snapshot&&snapshot.runtime==='opencode-v2';}
  function runtimeError(){return v2State()?str(snapshot.runtime_error).trim():'';}
  function modelAvailable(){
    if(!snapshot)return false;
    if(!v2State())return !!snapshot.target;
    return typeof snapshot.ready==='boolean'?snapshot.ready:!!snapshot.target;
  }
  function targetLabel(target){
    if(Array.isArray(target))return target.length>1?str(target[1])+' · '+str(target[0]):str(target[0]);
    if(target&&typeof target==='object')return str(target.name||target.model||'已配置模型');
    return str(target);
  }
  function endpoint(route){
    if(Array.isArray(route))return str(route[0]);
    return targetLabel(route);
  }
  function renderRoute(){
    if(!snapshot)return;
    const available=modelAvailable(), v2=v2State(), error=runtimeError();
    if(runtimeNote){runtimeNote.hidden=!error;runtimeNote.textContent=error;}
    offline.disabled=!available;
    if(!available)offline.checked=true;
    const running=arr(snapshot.runs).some(r=>r&&r.status==='running');
    launch.disabled=sending||running||(!offline.checked&&!available);
    launch.textContent=running?'主脑探索中…':offline.checked?'在本机整理':'交给主脑探索 →';
    if(offline.checked){
      if(!available){
        const why=v2?(error||'主脑运行时尚未就绪'):str(snapshot.error);
        destination.textContent=(why?why.replace(/[。.]?$/,'')+'。':'')+'仍可仅在本机整理，不调用模型。';
      }else{
        destination.textContent=(snapshot.error?str(snapshot.error).replace(/[。.]?$/,'')+'。':'')+
          '只整理各目录近期原文，关闭此选项后才能由模型分析和追问。';
      }
    }else{
      const model=targetLabel(snapshot.target);
      destination.textContent=(model?model+'　':'')+
        '提交即允许发送委托、授权目录的相对文件名和片段、在此模型下适用的本人补充与本次回复，可能产生费用。';
    }
  }

  function refs(ids){
    const list=arr(ids);
    if(!list.length)return el('span','');
    return button('依据 '+list.length,async()=>{
      const docs=[];
      for(let i=0;i<list.length;i+=24)docs.push(...arr((await api('evidence',{refs:list.slice(i,i+24)})).items));
      show('主脑查阅的依据',...docs.map(d=>snippet(d,true)));
    },'link');
  }
  function actionText(action){
    const a=action&&typeof action==='object'?action:{};
    let text='';
    if(typeof a.detail==='string'&&a.detail.trim())text=a.detail.trim();
    else if(a.action==='around')text='阅读 '+(a.id!=null?'#'+a.id+' ':'')+'前后文';
    else if(a.action==='read')text='阅读材料'+(a.id!=null?' #'+a.id:'');
    else if(a.action==='search')text='检索「'+str(a.query)+'」'+(a.project?' · 目录 '+a.project:'');
    else if(a.action==='list')text='列出目录内容'+(a.project?' · 目录 '+a.project:'');
    else text='探索动作';
    if(a.expanded)text+='，已查其他授权目录';
    if(a.context)text+='，已读上下文';
    if(typeof a.added==='number'&&Number.isFinite(a.added))text+='　新增 '+a.added+' 条依据';
    return text;
  }
  function trace(r){
    const rows=[];
    const labels=arr(r.labels), coverage=arr(r.coverage);
    labels.forEach((label,i)=>{
      const c=coverage[i];
      rows.push(el('div','meta','目录 '+(i+1)+' · '+str(label)+
        (c?'　'+str(c.files)+' 个文档，'+str(c.commits)+' 条提交':'')));
      if(c)rows.push(skipped(c.skipped));
    });
    for(const action of arr(r.actions))rows.push(el('div','meta',actionText(action)));
    if(arr(r.refs).length&&r.status!=='stale')rows.push(refs(r.refs));
    const summary=['探索记录',arr(r.refs).length+' 条材料'];
    if(typeof r.calls==='number'&&Number.isFinite(r.calls))summary.push(r.calls+' 次模型调用');
    if(r.tokens)summary.push(r.tokens+' tokens');
    return detail(summary.join(' · '),...rows);
  }
  function recentActions(r){
    const actions=arr(r.actions);
    if(!actions.length)return null;
    const recent=actions.slice(-5);
    const box=el('div','recent-actions',
      line(el('strong','','近期动作'),el('small','',
        actions.length>recent.length?'最近 '+recent.length+' / 共 '+actions.length+' 条':'共 '+actions.length+' 条')));
    for(const action of recent)box.append(el('div','meta action',actionText(action)));
    return box;
  }
  function runTarget(r){
    return r.route===undefined?(snapshot?snapshot.target:null):r.route;
  }
  function respondBlocked(r){
    if(r.runtime==='opencode-v2'&&snapshot&&snapshot.ready===false){
      const why=str(snapshot.runtime_error).trim()||'主脑运行时尚未就绪';
      return why.replace(/[。.]?$/,'')+'，暂时不能继续发送。';
    }
    const route=runTarget(r);
    if(!route)return '没有可发送的模型地址，请重新委托探索。';
    if(!snapshot||JSON.stringify(snapshot.target)!==JSON.stringify(route))return '模型配置已变化，不能继续发送。';
    return '';
  }
  function rememberOption(r,kind,turn){
    const checkbox=input('input',{type:'checkbox',checked:true});
    checkbox.dataset.draftKey=[r.id,'remember',kind,turn].join(':');
    checkbox.dataset.role='remember';
    const scope=el('select','',new Option('仅本次目录组合',''));
    scope.setAttribute('aria-label','自动使用这条补充的范围');
    scope.dataset.draftKey=[r.id,'scope',kind,turn].join(':');
    arr(r.sources).forEach((id,i)=>scope.add(new Option('跟随项目 '+(i+1)+' · '+str(r.labels[i]),str(id))));
    const hint=el('small','memory-hint');
    function explain(){
      scope.hidden=!checkbox.checked;
      hint.textContent=!checkbox.checked?'仅用于本次探索，保留本机记录。不会修改旧记忆，长期变更请在「本人补充」中更正。':scope.value?
        '以后同一模型探索这个项目时会带入你的整条回答，包括与其他目录一起探索时。请只写与该项目有关的完整事实。':
        '只有目录组合和模型都相同时才会自动使用。';
    }
    scope.onchange=checkbox.onchange=explain;
    explain();
    const node=el('div','remember-option',row(
      el('label','check remember',checkbox,el('span','','记住这条补充')),scope),hint);
    return {node,options:()=>checkbox.checked&&scope.value?
      {remember:true,remember_for:Number(scope.value)}:{remember:checkbox.checked}};
  }
  function waitingForm(r){
    const ask=r.ask&&typeof r.ask==='object'?r.ask:{};
    const turn=arr(r.dialogue).length;
    const blocked=respondBlocked(r);
    const memoryEnabled=r.runtime==='opencode-v2';
    const answer=input('textarea',{placeholder:'直接回答，或纠正我的理解…',maxLength:800,rows:3});
    answer.setAttribute('aria-label','回复主脑');
    answer.dataset.run=r.id;
    answer.dataset.mode='waiting';
    answer.dataset.draftKey=[r.id,'answer',turn].join(':');
    const remember=memoryEnabled?rememberOption(r,'waiting',turn):null;
    const respond=async skip=>{
      if(skip){
        await api('respond',{id:r.id,turn,skip:true});
      }else{
        const block=respondBlocked(r);
        if(block)throw Error(block);
        if(!answer.value.trim())throw Error('请先写下你的回答。');
        const payload={id:r.id,turn,skip:false,answer:answer.value,send:true,target:runTarget(r)};
        if(remember)Object.assign(payload,remember.options());
        await api('respond',payload);
      }
      clearRunDrafts(r.id);
      await refresh(true);
    };
    const submit=button('回复并继续',()=>respond(false),'primary');
    submit.disabled=!!blocked;
    submit.dataset.action='respond';
    const footer=blocked||('回答将与本轮证据一起发送到 '+endpoint(runTarget(r))+'。');
    const box=el('div','question',
      line(el('strong','','有一处想和你核实'),refs(ask.refs)),
      el('div','',str(ask.question)),
      answer);
    if(remember)box.append(remember.node);
    box.append(row(submit,button('先按现有证据收尾',()=>respond(true))),
      el('small','',footer));
    return box;
  }
  function correctionForm(r){
    const turn=arr(r.dialogue).length;
    const blocked=respondBlocked(r);
    const answer=input('textarea',{placeholder:'补充遗漏的信息，或指出哪条结论需要纠正…',maxLength:800,rows:3});
    answer.setAttribute('aria-label','补充或纠正结果');
    answer.dataset.run=r.id;
    answer.dataset.mode='correction';
    answer.dataset.draftKey=[r.id,'correction',turn].join(':');
    const remember=rememberOption(r,'correction',turn);
    const submit=button('提交纠正',async()=>{
      const block=respondBlocked(r);
      if(block)throw Error(block);
      if(!answer.value.trim())throw Error('请先写下要补充或纠正的内容。');
      await api('respond',{id:r.id,turn,answer:answer.value,send:true,target:runTarget(r),
        ...remember.options()});
      clearRunDrafts(r.id);
      await refresh(true);
    },'primary');
    submit.disabled=!!blocked;
    submit.dataset.action='respond';
    const box=el('div','correction',
      para('发现遗漏或有结论需要纠正？可以主动补充，主脑会结合原对话和当前证据重新核对。'),
      answer,remember.node,row(submit),
      el('small','',blocked||'提交将发送补充、当前证据以及上方可见的判断（含你确认或修改过的正文），可能产生费用。'));
    return detail('补充或纠正这条结果',box);
  }
  function report(r){
    r=r&&typeof r==='object'?r:{};
    const findings=arr(r.findings), saved=arr(r.saved);
    const status=statusLabels[r.status]||str(r.status)||'状态未知';
    const meta=el('small','');
    if(r.updated)meta.append(date(r.updated)+'　');
    meta.append(el('span','tag status-tag',status));
    const box=el('div','box report',line(el('h3','',str(r.progress)||status),meta));
    const labels=arr(r.labels).map(str).filter(Boolean);
    box.append(para(str(r.question)+(labels.length?'　·　'+labels.join(' / '):'')));
    if(r.status==='running'){
      const bar=el('progress','progress');
      bar.setAttribute('aria-label','探索进度');
      box.append(bar,button('停止探索',async()=>{
        await api('stop',{id:r.id});await refresh(true);
      },'link danger'));
    }
    for(const warning of arr(r.warnings))box.append(el('div','warning',str(warning)));
    if(r.runtime==='opencode-v2'){
      const used=arr(snapshot.memories).filter(m=>arr(r.memory_ids).includes(m.id));
      if(used.length&&r.status!=='stale')box.append(detail('已带入 '+used.length+' 条本人补充',
        ...used.map(m=>el('div','entry',str(m.body)))));
      const recent=recentActions(r);
      if(recent)box.append(recent);
    }
    box.append(trace(r));
    for(const turn of arr(r.dialogue)){
      box.append(el('div','entry',el('strong','','主脑　'),str(turn&&turn.question),
        '\n你　'+str(turn&&turn.answer)));
    }
    if(findings.length){
      box.append(el('div','section-label','重要结论'));
      for(const finding of findings){
        box.append(el('div','entry',el('span','tag',str(finding&&finding.kind)),
          str(finding&&finding.body),refs(finding&&finding.refs)));
      }
    }
    const route=runTarget(r);
    if(r.status==='done'&&route){
      if(saved.length)box.append(button('查看档案中的判断 →',()=>{filter='';drawCards();view('cards')},'link'));
      else if(!findings.length)box.append(para('没有形成有充分依据的新判断。'));
    }
    if(r.status==='waiting')box.append(waitingForm(r));
    if(r.status==='done'&&r.runtime==='opencode-v2'&&route)box.append(correctionForm(r));
    return box;
  }
  function memoryView(memories){
    const list=arr(memories).filter(m=>m&&typeof m==='object');
    if(!list.length)return null;
    const section=el('section','memory-section',
      line(el('h2','','本人补充'),el('small','',list.length+' 条')),
      para('补充保存在本机。下次向相同模型委托时，主脑按你选择的范围带入。撤回后不再自动使用。'));
    for(const memory of list){
      const labels=arr(memory.labels).map(str).filter(Boolean);
      const meta=[memory.held?'已暂停':null,memory.project?'跟随项目':'仅原目录组合'].filter(Boolean);
      if(memory.target)meta.push(targetLabel(memory.target));
      if(memory.updated&&Number.isFinite(Number(memory.updated)))meta.push(date(Number(memory.updated)));
      if(memory.run!==undefined&&memory.run!==null)meta.push('来自探索 #'+memory.run);
      const forget=button('撤回',()=>askForget(memory),'link danger');
      forget.dataset.action='forget';
      forget.dataset.id=memory.id;
      section.append(el('div','box memory',
        line(el('strong','',labels.length?labels.join(' / '):'目录组合未记录'),
          row(button(memory.held?'核对并恢复':'更正记忆',()=>editMemory(memory),'link'),forget)),
        el('small','',meta.join(' · ')),
        memory.held?para('相关补充已撤回或更正。本条暂不带入，请核对内容后再恢复。'):'',
        el('div','entry',str(memory.body))));
    }
    return section;
  }
  async function memoryRequest(action,data){
    const response=await fetch('/api/explore/'+action,{
      method:'POST',headers:{'X-Director':'1','Content-Type':'application/json'},
      body:JSON.stringify(data)
    });
    let result={};
    try{result=await response.json()}catch(e){}
    if(!response.ok)throw Error(result.error||'更新失败，请重试。');
    return result;
  }
  function editMemory(memory){
    const body=input('textarea',{value:str(memory.body),maxLength:800,rows:4});
    body.setAttribute('aria-label','修订本人补充');
    show(memory.held?'核对并恢复':'更正记忆',
      para('请写成可独立理解的事实。保存后旧判断失效，后续关联补充暂停自动使用。本次不会调用模型。'),
      el('small','',(memory.project?'跟随项目 · ':'仅原目录组合 · ')+arr(memory.labels).join(' / ')+' · '+targetLabel(memory.target)),
      body,button('保存记忆',async()=>{
        if(!body.value.trim())throw Error('请输入完整的补充内容。');
        await memoryRequest('revise',{id:memory.id,body:body.value,target:memory.target});
        $('modal').close();
        await refresh(true);
        notify('已更新，下次探索时生效。');
      },'primary'));
  }
  function askForget(memory){
    const labels=arr(memory.labels).map(str).filter(Boolean);
    show('撤回这条本人补充？',
      para('撤回后，依赖它的探索和判断会失效，后续关联补充暂停自动使用。已发送的内容无法收回，本机档案仍保留历史版本。'),
      el('div','box',
        el('small','',labels.length?(memory.project?'跟随项目 · ':'目录组合 · ')+labels.join(' / '):'目录组合未记录'),
        el('div','entry',str(memory.body))),
      row(button('保留',()=>$('modal').close()),
        button('确认撤回',async()=>{
          await memoryRequest('forget',{id:memory.id});
          $('modal').close();
          await refresh(true);
          notify('已撤回这条本人补充。');
        },'danger')));
  }
  function draw(){
    const runs=arr(snapshot&&snapshot.runs);
    host.replaceChildren();
    const waiting=runs.filter(r=>r&&r.status==='waiting').length;
    document.title=waiting?'主脑有问题想核实 · 了解我':'了解我 · 主脑工作台';
    const home=document.querySelector('nav a[href="#home"]');
    if(home)home.textContent=waiting?'待回复 '+waiting:'了解我';
    if(runs.length){
      host.append(line(el('h2','','主脑的回复'),el('small','','进度自动保存')),report(runs[0]));
      for(const r of runs.slice(1)){
        if(!r)continue;
        if(r.status==='waiting')host.append(report(r));
        else{
          const summary=[r.updated?date(r.updated):'',arr(r.labels).map(str).join(' / '),
            str(r.progress)||statusLabels[r.status]||str(r.status)].filter(Boolean).join('　');
          host.append(detail(summary,report(r)));
        }
      }
    }
    const memories=memoryView(snapshot&&snapshot.memories);
    if(memories)host.append(memories);
  }
  async function refresh(sync=false){
    const token=++request;
    clearTimeout(pollTimer);
    try{
      const current=normalize(await api('explorations'));
      if(token!==request)return;
      const old=arr(snapshot&&snapshot.runs);
      snapshot=current;
      renderRoute();
      const key=JSON.stringify(snapshot);
      if(key!==last){
        captureDrafts();
        draw();
        restoreDrafts();
        last=key;
      }
      if(sync||old.some(o=>o&&o.status==='running'&&
          !current.runs.some(r=>r&&r.id===o.id&&r.status==='running')))await load();
    }catch(e){failure(e)}
    finally{
      if(token===request)pollTimer=setTimeout(()=>refresh(),
        arr(snapshot&&snapshot.runs).some(r=>r&&r.status==='running')?1100:15000);
    }
  }
  $('mission').onsubmit=act(async()=>{
    if(!snapshot||launch.disabled)return;
    const message=field.value.trim();
    if(!message)throw Error('请告诉主脑要查看的本机工作目录。');
    const local=offline.checked,target=local?null:snapshot.target;
    const key=JSON.stringify({message,local,target});
    if(attempt?.key!==key)attempt={key,id:crypto.randomUUID()};
    sending=true;renderRoute();
    try{
      await api('explore',{message,local,target,send:!local,request_id:attempt.id});
      attempt=null;
      if(field.value.trim()===message){field.value='';flushDrafts();}
      await refresh(true);
      host.scrollIntoView?.({block:'nearest'});
    }finally{sending=false;renderRoute()}
  });
  offline.onchange=renderRoute;
  document.addEventListener('profile-refresh',()=>refresh());
  window.addEventListener('pagehide',flushDrafts);
  loadDrafts();
  refresh();
})();
