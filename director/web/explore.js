'use strict';
(()=>{
  const host=$('investigations'), launch=$('launch'), offline=$('offline'), field=$('instruction');
  let snapshot, last='', pollTimer, request=0, attempt=null, sending=false;
  function renderRoute(){
    const target=snapshot.target;
    offline.disabled=!target;
    if(!target) offline.checked=true;
    const running=snapshot.runs.some(r=>r.status==='running');
    launch.disabled=sending||running;
    launch.textContent=running?'主脑探索中…':offline.checked?'在本机整理':'交给主脑探索 →';
    $('destination').textContent=offline.checked?
      (snapshot.error?snapshot.error+'。':'')+'只整理各目录近期原文，关闭此选项后才能由模型分析和追问。':
      target[1]+' · '+target[0]+'　提交即允许主脑自动选取并发送本次目录的片段、委托和后续回答，可能产生费用。';
  }
  function refs(ids){
    return button('依据 '+ids.length,async()=>{
      const docs=(await api('evidence',{refs:ids})).items;
      show('主脑查阅的依据',...docs.map(d=>snippet(d,true)));
    },'link');
  }
  function trace(r){
    const rows=[];
    r.labels.forEach((label,i)=>{
      const c=r.coverage[i];
      rows.push(el('div','meta','目录 '+(i+1)+' · '+label+(c?'　'+c.files+' 个文档，'+c.commits+' 条提交':'')));
      if(c) rows.push(skipped(c.skipped));
    });
    for(const a of r.actions){
      const action=a.action==='around'?'阅读 #'+a.id+' 前后文':'检索「'+a.query+'」'+(a.project?' · 目录 '+a.project:'');
      rows.push(el('div','meta',action+(a.expanded?'，已查其他授权目录':'')+
        (a.context?'，已读上下文':'')+'　新增 '+a.added+' 条依据'));
    }
    if(r.refs.length&&r.status!=='stale') rows.push(refs(r.refs));
    return detail('探索记录 · '+r.refs.length+' 条材料 · '+r.calls+' 次模型调用',...rows);
  }
  function report(r){
    const box=el('div','box report',line(el('h3','',r.progress),el('small','',date(r.updated))),
      para(r.question+'　·　'+r.labels.join(' / ')));
    if(r.status==='running'){
      box.append(el('progress','progress'),button('停止探索',async()=>{
        await api('stop',{id:r.id});await refresh(true);
      },'link danger'));
    }
    for(const w of r.warnings)box.append(el('div','warning',w));
    box.append(trace(r));
    for(const t of r.dialogue)box.append(el('div','entry',el('strong','','主脑　'),t.question,'\n你　'+t.answer));
    for(const c of r.findings)box.append(el('div','entry',el('span','tag',c.kind),c.body,refs(c.refs)));
    if(r.status==='done' && r.route){
      if(r.saved.length)box.append(button('查看档案中的判断 →',()=>{filter='';drawCards();view('cards')},'link'));
      else if(!r.findings.length)box.append(para('没有形成有充分依据的新判断。'));
    }
    if(r.status==='waiting'){
      const answer=input('textarea',{placeholder:'直接回答，或纠正我的理解…',maxLength:800,rows:3});
      answer.setAttribute('aria-label','回复主脑');
      answer.dataset.run=r.id;
      const respond=async skip=>{
        const payload={id:r.id,turn:r.dialogue.length,skip};
        if(!skip)Object.assign(payload,{answer:answer.value,send:true,target:r.route});
        await api('respond',payload);
        await refresh(true);
      };
      const submit=button('回复并继续',()=>respond(false),'primary');
      const changed=JSON.stringify(snapshot.target)!==JSON.stringify(r.route);
      submit.disabled=changed;
      box.append(el('div','question',line(el('strong','','有一处想和你核实'),refs(r.ask.refs)),
        el('div','',r.ask.question),answer,row(submit,button('先按现有证据收尾',()=>respond(true))),
        el('small','',changed?'模型配置已变化，不能继续发送。':'回答将与本轮证据一起发送到 '+r.route[0]+'。')));
    }
    return box;
  }
  function draw(){
    const runs=snapshot.runs;
    host.replaceChildren();
    const waiting=runs.filter(r=>r.status==='waiting').length;
    document.title=waiting?'主脑有问题想核实 · 了解我':'了解我 · 主脑工作台';
    document.querySelector('nav a[href="#home"]').textContent=waiting?'待回复 '+waiting:'了解我';
    if(!runs.length)return;
    host.append(line(el('h2','','主脑的回复'),el('small','','进度自动保存')),report(runs[0]));
    for(const r of runs.slice(1)){
      if(r.status==='waiting')host.append(report(r));
      else host.append(detail(date(r.updated)+'　'+r.labels.join(' / ')+' · '+r.progress,report(r)));
    }
  }
  async function refresh(sync=false){
    const token=++request;
    clearTimeout(pollTimer);
    try{
      const current=await api('explorations');
      if(token!==request)return;
      const old=snapshot?.runs||[];
      snapshot=current;
      renderRoute();
      const key=JSON.stringify(snapshot);
      if(key!==last){
        const drafts=new Map(Array.from(host.querySelectorAll('textarea'),t=>[t.dataset.run,t.value]));
        draw();
        host.querySelectorAll('textarea').forEach(t=>t.value=drafts.get(t.dataset.run)||'');
        last=key;
      }
      if(sync||old.some(o=>o.status==='running'&&!current.runs.some(r=>r.id===o.id&&r.status==='running')))await load();
    }catch(e){failure(e)}
    finally{
      if(token===request)pollTimer=setTimeout(refresh,snapshot?.runs.some(r=>r.status==='running')?1100:15000);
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
      if(field.value.trim()===message)field.value='';
      await refresh(true);
      host.scrollIntoView?.({block:'nearest'});
    }finally{sending=false;renderRoute()}
  });
  offline.onchange=renderRoute;
  document.addEventListener('profile-refresh',()=>refresh());
  refresh();
})();
