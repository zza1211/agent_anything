'use strict';
const $ = id => document.getElementById(id);
const modal = $('modal'), panel = $('panel'), selected = new Map();
const statuses = {pending:'待核对',confirmed:'已确认',stale:'依据已变化',dismissed:'已撤回'};
const interview = [
  ['工作方向','你主要负责哪些事，哪些只是团队在做？'],
  ['项目进展','最近几周最想推进的事情是什么？'],
  ['关键判断','最近做过哪次取舍？当时最看重什么？'],
  ['工作方法','遇到不确定的问题，你通常怎么验证？'],
  ['个人偏好','哪些决定一定要交给你？你希望我怎样汇报？']
];
let data, filter='', poll, timer, loading=0, busy=false, results=null, queryId=0;
function el(tag,cls,...children){
  const node=document.createElement(tag);
  if(cls) node.className=cls;
  node.append(...children);
  return node;
}
const row=(...nodes)=>el('div','row',...nodes);
const line=(...nodes)=>el('div','line',...nodes);
const para=text=>el('p','',text);
const date=stamp=>new Date(stamp*1000).toLocaleString('zh-CN',{hour12:false});
const detail=(summary,...nodes)=>el('details','',el('summary','',summary),...nodes);
const input=(tag,options)=>Object.assign(el(tag),options);
const brief=d=>d.label+' · '+(d.kind==='git'?'Git':d.name)+' · '+d.locator;
function notify(text,warn=false){
  clearTimeout(timer);
  $('message').className=warn?'warn':'';
  $('message').textContent=text;
  timer=setTimeout(()=>$('message').textContent='',warn?12000:5500);
}
function failure(e){
  if(modal.open) $('error').textContent=e.message;
  else notify(e.message,true);
}
function act(fn){
  return async event=>{
    event.preventDefault();
    const target=event.currentTarget;
    if(target.disabled || busy) return;
    target.disabled=true;
    $('error').textContent='';
    try{await fn(event)}catch(e){failure(e)}finally{target.disabled=target.dataset.spent==='true'}
  };
}
function button(label,fn,cls=''){
  const b=el('button',cls,label);
  b.type='button'; b.onclick=act(fn);
  return b;
}
async function api(action='',body){
  const r=await fetch('/api/profile'+(action?'/'+action:''),body===undefined?{}:{
    method:'POST',headers:{'X-Director':'1','Content-Type':'application/json'},body:JSON.stringify(body)
  });
  const result=await r.json();
  if(!r.ok) throw Error(result.error||'请求失败，请重试。');
  return result;
}
function show(title,...nodes){
  $('title').textContent=title;
  $('error').textContent='';
  panel.replaceChildren(...nodes);
  if(!modal.open) modal.showModal();
  modal.scrollTop=0;
}
$('close').onclick=()=>{if(!busy) modal.close()};
modal.oncancel=e=>{if(busy)e.preventDefault()};
modal.onclose=()=>panel.replaceChildren();
function navigate(){
  const page=['#cards','#files'].includes(location.hash)?location.hash.slice(1):'home';
  for(const id of ['home','files','cards']) $(id).hidden=page!==id;
  for(const link of document.querySelectorAll('nav a')) link.classList.toggle('active',link.hash==='#'+page);
  window.scrollTo(0,0);
}
window.onhashchange=navigate;
function view(page){location.hash=page;navigate()}
function skipped(counts){
  const entries=Object.entries(counts||{});
  return entries.length?detail('跳过项与读取限制（'+entries.length+' 类）',
    ...entries.map(([k,v])=>el('div','meta',k+' × '+v))):el('small');
}
function addSource(){
  const form=$('sourceForm').content.firstElementChild.cloneNode(true);
  const open=()=>show('添加工作目录',para('第一步只看文件名、大小和时间。'),form);
  form.onsubmit=act(async()=>{
    const fields=Object.fromEntries(new FormData(form));
    const req={...fields,days:Number(fields.days),git:!!fields.git,automatic:!!fields.automatic};
    const preview=await api('preview',req);
    if(!modal.open || !form.isConnected) return;
    show('核对读取范围',el('strong','',preview.label),para(preview.path),
      para('最近 '+req.days+' 天及较早的背景文档 · '+preview.files+' 个候选文件 · '+(preview.bytes/1048576).toFixed(2)+' MiB'),
      el('pre','',preview.examples.join('\n')||'未找到符合条件的文件'),
      skipped(preview.skipped),para((req.git?'含 Git 提交标题':'不含 Git 历史')+' · '+(req.automatic?'每小时自动检查':'仅手动更新')),
      el('div','warning','确认后将按以上范围读取目录并在本机保存文本。目录内新增文件也会在更新时读取。'),
      row(button('调整范围',open),button('确认读取',async()=>{
        await api('add',{key:preview.key});
        modal.close();results=null;view('files');await load();
      },'primary')));
  });
  open();
}
function drawSources(){
  const list=$('sources'), before=$('filter').value;
  list.replaceChildren();
  $('filter').replaceChildren(new Option('全部目录',''));
  if(!data.sources.length) list.append(para('还没有工作目录。添加一个目录后，就能检索文档和提交标题。'));
  for(const s of data.sources){
    $('filter').append(new Option(s.label,s.id));
    const rep=s.report, box=el('div','box');
    const refresh=button(s.job?'更新中…':'更新',async()=>{await api('refresh',{id:s.id});await load()});
    refresh.disabled=!!s.job;
    box.append(line(el('h3','',s.label),row(refresh,
      button(s.automatic?'停用自动更新':'每小时更新',async()=>{
        await api('auto',{id:s.id,enabled:!s.automatic});await load();
      }),button('移除',()=>{
        show('移除「'+s.label+'」',para('本机索引、依赖此目录的认知及其修订历史都会删除。原始文件保持不变。已发送到模型和工作记录中的内容无法收回。'),
          button('确认移除',async()=>{
            await api('remove',{id:s.id});modal.close();results=null;await load();
          },'danger'));
      },'danger'))),
      el('small','',s.root+' · '+s.days+' 天'+(s.use_git?' · 含 Git':'')+(s.automatic?' · 自动更新中':' · 手动更新')),
      para(s.job?'正在读取 '+s.job.done+' / '+s.job.total:s.last?
        date(s.last)+' 更新 · '+(s.total-(rep.commits||0))+' 个文档 · '+(rep.commits||0)+' 条提交':'等待首次读取'));
    if(s.error) box.append(el('div','warning',s.error));
    else if(s.last) box.append(el('small','','新增 '+rep.added+'　变更 '+rep.changed+'　复用 '+rep.reused+'　移出 '+rep.removed),skipped(rep.skipped));
    const exclusions=JSON.parse(s.excludes);
    if(exclusions.length) box.append(detail('自定义排除',para(exclusions.join('、'))));
    list.append(box);
  }
  $('filter').value=before;
}
function choose(d,on){
  if(on && !selected.has(d.id) && selected.size>=24) throw Error('每次最多选 24 条，请先取消一部分。');
  if(on) selected.set(d.id,d);else selected.delete(d.id);
  drawSelection();
}
function drawSelection(){
  $('count').textContent='已选 '+selected.size+' 条';
  $('selection').replaceChildren(...Array.from(selected.values(),d=>line(
    detail(brief(d),para(d.body)),button('移除',()=>choose(d,false),'link'))));
  document.querySelectorAll('[data-eid]').forEach(i=>i.checked=selected.has(Number(i.dataset.eid)));
}
function snippet(d,readonly=false){
  const copy=el('span','',el('small','',brief(d)+' · '+date(d.stamp)),d.body);
  if(readonly) return el('div','snippet',copy);
  const cb=input('input',{type:'checkbox',checked:selected.has(d.id)});
  cb.dataset.eid=d.id;
  cb.onchange=()=>{try{choose(d,cb.checked)}catch(e){cb.checked=false;failure(e)}};
  return el('label','snippet',cb,copy);
}
function drawResults(){
  $('resultLabel').textContent=results?'匹配片段 · 最多展示 30 条':'各目录重点 · 仅按文档类型、时间和关键词筛选';
  $('results').replaceChildren(...(results||data.highlights).map(d=>snippet(d)));
  if(!$('results').firstChild) $('results').append(para('暂无匹配内容。请检查时间范围、排除项或换一个关键词。'));
}
async function search(){
  const id=++queryId;
  const r=await api('search',{query:$('term').value,id:Number($('filter').value)||null});
  if(queryId===id){results=r.items;drawResults()}
}
$('search').onsubmit=act(search);
$('filter').onchange=act(search);
$('clear').onclick=()=>{selected.clear();drawSelection()};
$('picks').onclick=act(()=>{
  $('filter').value='';$('term').value='';queryId++;results=null;drawResults();
  for(const d of data.highlights) choose(d,true);
});
$('annotate').onclick=act(()=>note('项目进展','根据所选材料，你如何看待目前的进展？',[...selected.values()]));
function note(kind='工作方向',prompt='希望主脑记住关于你的哪件事？',docs=[]){
  const type=el('select');
  data.kinds.forEach(k=>type.append(new Option(k,k)));
  type.value=kind;
  const body=input('textarea',{rows:5,maxLength:600,placeholder:'用自己的话写下希望我记住的内容…'});
  show('告诉主脑',el('label','','类别',type),el('label','',prompt,body),
    ...docs.map(d=>snippet(d,true)),
    para('本人补充的内容直接标记为已确认，仅保存到本机。'),
    button('确认并记住',async()=>{
      await api('save',{kind:type.value,body:body.value,refs:docs.map(d=>d.id)});
      modal.close();filter='confirmed';view('cards');await load();
    },'primary'));
  body.focus();
}
function drawHome(){
  const pending=data.cards.filter(c=>c.status==='pending').length;
  const known=data.cards.filter(c=>c.status==='confirmed');
  const started=data.sources.length || data.cards.length;
  $('badge').textContent=pending||'';
  $('headline').textContent=started?'我对你的了解':'从你最近的工作开始';
  if(started) $('intro').textContent='已接入 '+data.sources.length+' 个工作目录，确认 '+known.length+' 条认知。'+
    (pending?'还有 '+pending+' 条推断等你核对。':'你可以继续补充或纠正。');
  else $('intro').replaceChildren('选一个项目目录，让我看看最近有哪些进展。',el('br'),'你也可以先聊聊自己的职责、目标和做决定的方式。');
  $('journey').hidden=!!started;
  const brief=$('brief');brief.replaceChildren();
  if(started){
    brief.append(line(el('h2','','已确认的认识'),button(pending?'核对 '+pending+' 条推断 →':'查看认知档案 →',()=>{
      filter=pending?'pending':'confirmed';drawCards();view('cards');
    },'link')));
    const summary=el('div','box');
    for(const kind of data.kinds){
      const card=known.find(c=>c.kind===kind);
      if(card) summary.append(el('div','entry',el('span','tag',kind),'　',card.body));
    }
    if(!known.length) summary.append(para('暂时没有得到你确认的判断。目录活动也可能来自同事。'));
    brief.append(summary);
  }
  if(data.sources.length){
    brief.append(line(el('h2','','近期变化'),button('挑选材料，让主脑分析 →',()=>view('files'),'link')),
      para('按文件修改时间和提交时间排列。时间范围外保留的背景文件可以在工作材料中查找。'));
    const seen=new Set();
    for(const d of data.recent){
      if(seen.has(d.source+':'+d.name)) continue;
      seen.add(d.source+':'+d.name);
      brief.append(snippet(d,true));
      if(seen.size===4)break;
    }
    if(!seen.size) brief.append(para('当前时段没有可用片段，请在工作材料中查看读取进度和限制。'));
    if(data.links.length) brief.append(el('h3','','可能有关联的项目'),para('仅根据共同用词提出线索，仍需核实。'));
    for(const l of data.links) brief.append(line(el('span','',l.a+' 与 '+l.b+' 都提到了「'+l.term+'」'),
      button('对照两处依据',async()=>{
        const docs=(await api('evidence',{refs:l.refs})).items;
        show('对照项目材料',...docs.map(d=>snippet(d,true)),button('加入分析',()=>{
          docs.forEach(d=>choose(d,true));modal.close();view('files');
        },'primary'));
      })));
  }
  const prompts=interview.filter(([k])=>!known.some(c=>c.kind===k));
  const questions=known.filter(c=>c.kind==='风险与疑问').map(c=>['关键判断',c.body]);
  $('questions').replaceChildren(...[...questions,...prompts,...interview].slice(0,3).map(([k,q])=>button(q,()=>note(k,q))));
}
function drawCards(){
  const bar=$('status'), list=$('records');
  bar.replaceChildren();list.replaceChildren();
  for(const [k,label] of Object.entries({'':'全部',...statuses})){
    const n=data.cards.filter(c=>!k||c.status===k).length;
    bar.append(button(label+' '+n,()=>{filter=k;drawCards()},filter===k?'active':''));
  }
  for(const c of data.cards){
    if(filter && filter!==c.status) continue;
    const box=el('div','box',line(row(el('span','tag',c.kind),el('strong','',statuses[c.status])),
      el('small','','#'+c.id+' · '+c.origin+' · '+date(c.updated))),el('div','entry',c.body));
    if(c.status==='stale') box.append(para('一项分析依据已变化。旧结论无法再使用，请根据新材料核对。'));
    if(c.parents.length) box.append(para('分析时附带了认知 #'+c.parents.join('、#')));
    const actions=row();
    function change(action){
      const editing=action==='confirm', deleting=action==='delete';
      const body=input('textarea',{maxLength:600,rows:5,value:c.body});
      show(editing?'核对并修正':deleting?'永久删除认知':'撤回认知',
        editing?body:para(c.body),
        para(deleting?'同时删除版本记录及依赖它的推断。已交给模型的内容无法收回。':
          '保存后将停用旧版本及依赖它的推断。已经交给模型的内容无法收回。'),
        button(editing?'确认并保存':deleting?'确认删除':'确认撤回',async()=>{
          await api('edit',{id:c.id,revision:c.revision,action,body:body.value});
          modal.close();filter='';await load();
        },editing?'primary':'danger'));
    }
    if(c.refs.length) actions.append(button('查看依据 '+c.refs.length,async()=>{
      const docs=(await api('evidence',{refs:c.refs})).items;
      show('引用的材料',...docs.map(d=>snippet(d,true)));
    }));
    if(c.status!=='stale'){
      actions.append(button(c.status==='confirmed'?'修正':'核对并确认',()=>change('confirm'),c.status==='pending'?'primary':''));
      if(c.status!=='dismissed') actions.append(button(c.status==='pending'?'不采纳':'撤回',()=>change('dismiss')));
    }
    actions.append(button('删除',()=>change('delete'),'link danger'));
    if(c.history.length>1) box.append(detail('版本记录 · '+c.history.length,
      ...c.history.map(h=>el('div','entry',date(h.at)+' · '+statuses[h.status]+'\n'+h.body))));
    box.append(actions);list.append(box);
  }
  if(!list.firstChild) list.append(para('这里还没有记录。可以从工作材料提炼，也可以直接告诉主脑。'));
}
function drawContext(){
  const was=new Set(Array.from($('context').querySelectorAll('input:checked'),c=>c.value));
  $('context').replaceChildren();
  for(const c of data.cards.filter(c=>c.status==='confirmed')){
    const value=JSON.stringify({id:c.id,revision:c.revision});
    $('context').append(el('label','check',input('input',{type:'checkbox',value,checked:was.has(value)}),c.kind+' · '+c.body));
  }
  if(!$('context').firstChild) $('context').append(para('还没有已确认的认知。'));
}
$('prepare').onclick=act(async()=>{
  if(!selected.size) throw Error('请先选择要分析的片段。');
  const cards=Array.from($('context').querySelectorAll('input:checked'),c=>JSON.parse(c.value));
  const preview=await api('prepare',{question:$('question').value,refs:[...selected.keys()],cards});
  const send=button('确认发送本次内容',async()=>{
    busy=true;
    send.textContent='正在分析…';
    try{
      const r=await api('analyze',{send:true,ticket:preview.ticket});
      modal.close();filter='pending';view('cards');await load();
      notify(r.saved.length?'新增 '+r.saved.length+' 条推断，请核对原始依据。':'没有新的判断。可换一组材料或调整问题。');
    }finally{busy=false;send.dataset.spent='true';send.textContent='本次许可已使用，请关闭后重新预览'}
  },'primary');
  show('核对本次发送内容',el('strong','',preview.model),para(preview.base),
    el('div','warning','将发送以下个人材料及固定分析指令，可能产生费用。请检查正文内的姓名、路径和敏感信息。只发送你有权分享的内容。'),
    el('pre','',JSON.stringify(JSON.parse(preview.payload),null,2)),
    detail('查看固定分析指令',el('pre','',preview.prompt)),send);
});
async function load(){
  const request=++loading;
  clearTimeout(poll);
  const next=await api();
  if(request!==loading)return;
  const changed=data && JSON.stringify(next.sources.map(s=>[s.id,s.last]))!==JSON.stringify(data.sources.map(s=>[s.id,s.last]));
  data=next;
  $('work').hidden=!data.work;
  if(!$('question').value) $('question').value=data.focus;
  if(changed){
    const available=new Set(data.sources.filter(s=>!s.error).map(s=>s.id));
    for(const [id,d] of selected) if(!available.has(d.source)) selected.delete(id);
    if(selected.size){
      try{
        const docs=(await api('evidence',{refs:[...selected.keys()]})).items;
        if(request!==loading)return;
        docs.forEach(d=>{if(selected.has(d.id))selected.set(d.id,d)});
      }catch(e){selected.clear();notify('所选片段已变化，请重新挑选。',true)}
    }
  }
  drawSources();drawSelection();drawHome();drawContext();drawCards();drawResults();
  if(changed && results) await search();
  poll=setTimeout(check,data.sources.some(s=>s.job)?1000:30000);
}
async function check(){
  try{
    const r=await api('sources');
    if(JSON.stringify(r.sources)!==JSON.stringify(data.sources)){await load();return}
  }catch(e){notify('暂时无法更新读取状态。',true)}
  poll=setTimeout(check,data.sources.some(s=>s.job)?1000:30000);
}
document.querySelectorAll('[data-add]').forEach(b=>b.onclick=act(addSource));
document.querySelectorAll('[data-note]').forEach(b=>b.onclick=act(()=>note()));
navigate();
load().catch(failure);
