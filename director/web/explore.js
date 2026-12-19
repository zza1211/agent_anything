'use strict';
(()=>{
  const host=$('investigations'), launch=$('launch'), offline=$('offline'), field=$('instruction');
  const destination=$('destination'), runtimeNote=$('runtime-note');
  const headline=$('headline'), commissionIntro=$('commission-intro');
  const offlineOption=$('offline-option'), noLearn=$('no-learn'), learnHint=$('learn-hint');
  const modeButtons=Array.from(document.querySelectorAll('.mode-switch [data-mode]'));
  const chatContextRow=$('chat-context-row'), chatContext=$('chat-context'), newChatButton=$('new-chat');
  const exploreHelp=$('explore-help'), chatHelp=$('chat-help'), teamChatHelp=$('team-chat-help');
  const exploreShortcut=$('explore-shortcut'), pageFooter=$('page-footer');
  const teamSection=$('team'), teamGoalsHost=$('team-goals'), teamSummary=$('team-summary'), teamNoticeEl=$('team-notice');
  const learningSection=$('learning'), learningToggle=$('learning-toggle'), learningList=$('learning-list');
  const learningSummary=$('learning-summary'), learningNote=$('learning-note');
  const learningStatus=$('learning-status'), learningError=$('learning-error');
  const learningReflect=$('learning-reflect'), learningDetails=$('learning-details');
  const drafts=new Map(), instructions={explore:'',chat:''}, STORE='director.explore.drafts.v1';
  const statusLabels={running:'探索中',waiting:'等你回复',done:'已完成',failed:'未完成',
    cancelled:'已停止',stale:'依据已变',interrupted:'已中断'};
  const chatStatusLabels={running:'思考中',waiting:'等待回复',done:'已完成',failed:'未完成',
    cancelled:'已停止',interrupted:'已中断'};
  const learningStatusLabels={active:'正在参考',candidate:'候选线索（未确认）',
    uncertain:'存疑（待核实）',paused:'已暂停',dismissed:'已忽略'};
  const TEAM_ACTIVE=new Set(['planning','running','reviewing']);
  const goalStatusLabels={planning:'规划中',running:'进行中',reviewing:'验收中',done:'已完成',
    blocked:'已阻塞',paused:'已暂停'};
  const taskStatusLabels={pending:'待开始',queued:'排队中',draft:'待派发',planned:'待派发',ready:'待开始',
    running:'执行中',in_progress:'执行中',working:'执行中',submitted:'已提交',delivered:'已交付',
    review:'待验收',reviewing:'验收中',accepted:'已验收',approved:'已通过',passed:'已通过',
    rejected:'已拒收',declined:'已拒收',rework:'需返工',returned:'需返工',blocked:'已阻塞',
    waiting:'等待中',paused:'已暂停',done:'已完成',completed:'已完成',failed:'执行失败',
    cancelled:'已停止',stopped:'已停止'};
  const COPY={
    explore:{
      headline:'最近的工作，从哪里看起？',
      intro:'把多个目录和想了解的事写在同一句话里，就能一起交给主脑。我会自己找线索、核对进展，有疑问再来问你。',
      placeholder:'看看 D:\\工作\\项目甲 和 D:\\工作\\项目乙，了解我最近在推进什么、两边有什么关联；不读 Git。',
      aria:'告诉主脑要探索哪些目录'
    },
    chat:{
      headline:'想聊点什么，随时说说。',
      intro:'不用指定目录。把最近在想的、拿不准的事写下来。想纠正上一句，直接接着说就好。',
      placeholder:'例如：帮我理一理今天最该先推进的事。',
      aria:'写下想聊的内容'
    },
    teamChat:{
      headline:'一个目标，说一次就好。',
      intro:'把目标、问题或纠正直接写在这里。主脑会判断只讨论还是推进：只讨论不派单；明确交办后可能转交 Paperclip 执行，成员交付后由主脑核对证据、自动验收或返工。',
      placeholder:'例如：先读我授权的项目材料，找出漏检的主要原因；可以在内置合成检索实验里试，别动线上。',
      aria:'告诉主脑目标、问题或纠正'
    }
  };
  let snapshot, last='', pollTimer, request=0, attempt=null, sending=false;
  let mode='explore', modePicked=false, teamDefaultApplied=false, learningBusy=false, learningKey='', learningStatusKey='';
  let teamNotice='', teamNoticeWarn=false, teamHashScrolled=false;
  const teamBusy=new Set();
  const pendingChatIds=new Set(), knownChatStatus=new Map(), chatContinuations=new Map();
  const priorLearningStatus=new Map();

  const arr=value=>Array.isArray(value)?value:[];
  const str=value=>value==null?'':String(value);
  const idKey=value=>value===undefined||value===null?'':String(value);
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
    instructions[mode]=field.value;
    try{
      const saved=Object.fromEntries(drafts);
      saved.__mode=mode;
      saved.__modePicked=modePicked;
      saved.__instruction=instructions.explore;
      saved.__instructionChat=instructions.chat;
      sessionStorage.setItem(STORE,JSON.stringify(saved));
    }catch{}
  }
  function loadDrafts(){
    try{
      const saved=JSON.parse(sessionStorage.getItem(STORE)||'{}');
      if(!saved||typeof saved!=='object'||Array.isArray(saved))return;
      instructions.explore=typeof saved.__instruction==='string'?saved.__instruction:'';
      instructions.chat=typeof saved.__instructionChat==='string'?saved.__instructionChat:'';
      modePicked=saved.__modePicked===true;
      mode=saved.__mode==='chat'?'chat':'explore';
      field.value=instructions[mode];
      for(const [key,value] of Object.entries(saved)){
        if(key==='__mode'||key==='__modePicked'||key==='__instruction'||key==='__instructionChat')continue;
        drafts.set(key,value);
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

  function teamData(){
    const team=snapshot&&snapshot.team;
    return team&&typeof team==='object'?team:null;
  }
  function teamEnabled(){
    const team=teamData();
    return !!team&&team.enabled===true;
  }
  function teamGoals(){
    return teamEnabled()?arr(teamData().goals).filter(goal=>goal&&typeof goal==='object'):[];
  }
  function teamActive(){
    return teamEnabled()&&teamGoals().some(goal=>TEAM_ACTIVE.has(str(goal.status)));
  }
  function goalForRun(id){
    if(!teamEnabled()||id===undefined||id===null)return null;
    return teamGoals().find(goal=>sameId(goal.run,id))||null;
  }
  function goalForChatRun(run){
    if(!run||typeof run!=='object'||!teamEnabled())return null;
    return goalForRun(run.id)||(str(run.goal_id)?
      teamGoals().find(goal=>sameId(goal.id,run.goal_id))||null:null);
  }
  function safeIssueUrl(value){
    const raw=str(value).trim();
    if(!raw.startsWith('http://127.0.0.1:3100/'))return '';
    try{
      const parsed=new URL(raw);
      if(parsed.protocol!=='http:'||parsed.hostname!=='127.0.0.1'||parsed.port!=='3100')return '';
      if(!parsed.pathname.startsWith('/')||parsed.username||parsed.password)return '';
      return parsed.href;
    }catch{return '';}
  }
  function timeText(value){
    const stamp=Number(value);
    return Number.isFinite(stamp)&&stamp>0?date(stamp):'';
  }
  function applyTeamDefault(){
    if(!teamEnabled()||modePicked||teamDefaultApplied)return;
    teamDefaultApplied=true;
    if(mode==='chat')return;
    flushDrafts();
    mode='chat';
    field.value=instructions.chat;
    applyModeUI();
  }

  function applyModeUI(){
    const teamOn=teamEnabled();
    const copy=mode==='chat'&&teamOn?COPY.teamChat:(COPY[mode]||COPY.explore);
    if(headline)headline.textContent=copy.headline;
    if(commissionIntro)commissionIntro.textContent=copy.intro;
    field.placeholder=copy.placeholder;
    field.setAttribute('aria-label',copy.aria);
    document.body.classList.toggle('team-enabled',teamOn);
    modeButtons.forEach(btn=>{
      const on=btn.dataset.mode===mode;
      btn.classList.toggle('active',on);
      btn.setAttribute('aria-pressed',on?'true':'false');
      btn.disabled=!!sending;
      if(btn.dataset.mode==='chat')btn.textContent=teamOn?'主脑对话':'日常交流';
    });
    if(offlineOption)offlineOption.hidden=mode==='chat';
    if(exploreHelp)exploreHelp.hidden=mode==='chat';
    if(chatHelp)chatHelp.hidden=mode!=='chat'||teamOn;
    if(teamChatHelp)teamChatHelp.hidden=mode!=='chat'||!teamOn;
    if(exploreShortcut)exploreShortcut.hidden=!(teamOn&&mode==='chat');
    if(chatContextRow)chatContextRow.hidden=mode!=='chat';
    if(pageFooter)pageFooter.textContent=teamOn?
      '本机个人工作区　·　支持已授权可分享的文字研判、内置合成检索实验及单独授权的 Python 代码修复；明确交办的目标可能转交 Paperclip，可能产生费用。':
      '本机个人工作区　·　自主探索只读资料，不派发研发任务。';
    if(noLearn)noLearn.title=teamOn?
      '只跳过这一轮的学习与同步；明确交办的目标仍可能转交 Paperclip 派单':
      '这一轮不同步，也不用于形成新的观察';
    updateChatContext();
  }
  function switchMode(next){
    if(next===mode||sending||(next!=='explore'&&next!=='chat'))return;
    flushDrafts();
    modePicked=true;
    mode=next;
    field.value=instructions[mode];
    applyModeUI();
    renderRoute();
    flushDrafts();
    field.focus?.();
  }

  function v2State(){return !!snapshot&&snapshot.runtime==='opencode-v2';}
  function runtimeError(){return v2State()?str(snapshot.runtime_error).trim():'';}
  function modelAvailable(){
    if(!snapshot)return false;
    if(!v2State())return !!snapshot.target;
    return typeof snapshot.ready==='boolean'?snapshot.ready:!!snapshot.target;
  }
  function chatAvailable(){return !!snapshot&&!!snapshot.target&&snapshot.ready===true;}
  function targetLabel(target){
    if(Array.isArray(target))return target.length>1?str(target[1])+' · '+str(target[0]):str(target[0]);
    if(target&&typeof target==='object')return str(target.name||target.model||'已配置模型');
    return str(target);
  }
  function endpoint(route){
    if(Array.isArray(route))return str(route[0]);
    return targetLabel(route);
  }
  function targetKey(target){
    try{
      const key=JSON.stringify(target);
      return key===undefined?'':key;
    }catch{return '';}
  }
  function sameTarget(a,b){return targetKey(a)===targetKey(b);}
  function sameId(a,b){return a!==undefined&&a!==null&&b!==undefined&&b!==null&&String(a)===String(b);}
  function chatRunTarget(run){
    if(!run||typeof run!=='object')return null;
    if(run.target!==undefined&&run.target!==null)return run.target;
    if(run.route!==undefined&&run.route!==null)return run.route;
    if(Object.prototype.hasOwnProperty.call(run,'target'))return run.target;
    if(Object.prototype.hasOwnProperty.call(run,'route'))return run.route;
    return snapshot?snapshot.target:null;
  }
  function previousChat(){
    if(!snapshot||!snapshot.target)return null;
    const key=targetKey(snapshot.target);
    if(!chatContinuations.has(key))return null;
    const id=chatContinuations.get(key);
    const run=arr(snapshot.runs).find(r=>r&&r.kind==='chat'&&sameId(r.id,id));
    if(!run||run.status!=='done'||run.learn===false||!sameTarget(chatRunTarget(run),snapshot.target)){
      chatContinuations.delete(key);
      return null;
    }
    return id;
  }
  function updateChatContext(){
    if(!chatContextRow||!chatContext||!newChatButton)return;
    if(mode!=='chat'){chatContextRow.hidden=true;return;}
    chatContextRow.hidden=false;
    const previous=previousChat();
    const chatRunning=!!snapshot&&arr(snapshot.runs).some(r=>r&&r.kind==='chat'&&r.status==='running');
    chatContext.textContent=previous===null?'新对话':'接续刚才的对话';
    newChatButton.disabled=!!sending||chatRunning||previous===null;
  }
  function syncChatProgress(runs){
    const list=arr(runs).filter(r=>r&&r.kind==='chat');
    const completed=[];
    for(const run of list){
      const key=idKey(run.id);
      if(!key)continue;
      const previousStatus=knownChatStatus.get(key);
      if(run.status==='done'&&(pendingChatIds.has(key)||
          (previousStatus!==undefined&&previousStatus!=='done')))completed.push(run);
    }
    const latest=new Map();
    for(const run of completed){
      pendingChatIds.delete(idKey(run.id));
      const target=chatRunTarget(run);
      const key=targetKey(target);
      if(!key)continue;
      const existing=latest.get(key);
      if(!existing||(Number(run.updated)||0)>(Number(existing.updated)||0))latest.set(key,run);
    }
    for(const [key,run] of latest)chatContinuations.set(key,run.id);
    for(const run of list){
      const key=idKey(run.id);
      if(pendingChatIds.has(key)&&['failed','cancelled','interrupted'].includes(run.status))pendingChatIds.delete(key);
    }
    knownChatStatus.clear();
    for(const run of list){
      const key=idKey(run.id);
      if(key)knownChatStatus.set(key,str(run.status));
    }
  }

  function learningData(){
    const learning=snapshot&&snapshot.learning;
    return learning&&typeof learning==='object'?learning:null;
  }
  const finiteCount=value=>{const n=Number(value);return Number.isFinite(n)&&n>=0?Math.trunc(n):0;};
  function learningEngine(learning){
    return learning&&(learning.engine==='honcho'||learning.engine==='offline')?learning.engine:'';
  }
  function learningCanReflect(learning){
    return !!learning&&learning.engine==='honcho'&&learning.enabled===true;
  }
  function learningNoteText(learning){
    const engine=learningEngine(learning), enabled=learning&&learning.enabled===true;
    if(engine==='honcho'){
      return enabled?
        '持续学习已开启，会跨服务同步：日常交流、目录探索和工作目标中新授权的本人原话会发送到独立的 Honcho 记忆服务，在后台形成可回溯的观察。默认只同步新授权内容，不会补传旧记录。候选和存疑观察只是待核对的线索，不是事实。同步、嵌入与反思可能产生模型费用，学习不会扩大你的目录、模型或任务权限。后台会自动反思，通常无需手动操作。停用只停止后续同步和参考，不会删除已同步内容，远端清理另行排队。':
        '持续学习已停用。新内容不再同步到 Honcho 记忆服务，也不会参考新形成的观察；已同步到远端的内容仍然保留，停用不等于删除，远端清理完成前不能视为已清除。已有记录仍可查看、纠正或恢复。';
    }
    if(engine==='offline'){
      return enabled?
        '记忆服务当前离线（未连接 Honcho）：新内容不会同步，也不会积累或参考新的观察；离线期间不会产生同步或反思费用。下方已有记录仍可查看、纠正。':
        '持续学习已停用，记忆服务当前离线：新内容不会同步，也不会积累新的观察；已有记录仍可查看和纠正。';
    }
    return enabled?
      '持续学习已开启。主脑会在原有授权范围内参考从本人原话整理的经验；候选观察只是待核对的线索，不是事实。学习不会授予新权限，停用只停止后续学习，不等于删除已有记录。':
      '持续学习已关闭，新交流不会用于学习，也不会形成新的观察；已有记录仍可查看和纠正。';
  }
  function updateLearnHint(){
    if(!learnHint)return;
    const learning=learningData();
    const engine=learningEngine(learning), off=!!learning&&learning.enabled===false;
    let hint;
    if(off){
      hint=engine==='honcho'?
        '持续学习已停用：新内容不再同步到 Honcho 记忆服务，也不会形成或参考新的观察；已同步的远端内容不会自动删除。':
        engine==='offline'?'持续学习已停用，记忆服务当前离线：新内容不会同步或积累。':
          '持续学习已关闭：新交流不会用于学习，已有记录仍可查看。';
    }else if(noLearn.checked){
      hint=engine==='honcho'?
        '仅本轮不学习：本轮内容不会同步到 Honcho 记忆服务，也不会形成新的观察；消息仍保存在本机。':
        '仅本轮不学习：本轮内容不会用于形成新的观察；消息仍保存在本机。';
    }else if(engine==='offline'){
      hint='记忆服务当前离线：新内容不会同步，也不会积累新的观察。';
    }else if(engine==='honcho'){
      hint='本轮内容会按当前授权范围同步到 Honcho 记忆服务并在后台反思，可能产生费用；默认只同步新授权内容，不补传旧记录，也不会扩大访问权限。';
    }else{
      hint='同一模型可在日常交流与目录探索中参考已核对的观察；候选与存疑观察只是线索，不是事实。';
    }
    learnHint.textContent=hint+(teamEnabled()?
      '　不学习不等于不派单：勾选“这次不学习”只跳过本轮学习与同步，主脑仍会按你的目标与授权判断是否派工。':'');
  }
  function renderRoute(){
    if(!snapshot)return;
    const available=modelAvailable(), v2=v2State(), error=runtimeError(), teamOn=teamEnabled();
    if(runtimeNote){runtimeNote.hidden=!error;runtimeNote.textContent=error;}
    const chat=mode==='chat';
    if(offlineOption)offlineOption.hidden=chat;
    if(chat){
      offline.disabled=true;
    }else{
      offline.disabled=!available;
      if(!available)offline.checked=true;
    }
    const running=arr(snapshot.runs).some(r=>r&&r.status==='running');
    if(chat){
      const ready=chatAvailable();
      launch.disabled=sending||running||!ready;
      launch.textContent=running?'主脑思考中…':sending?'正在发送…':teamOn?'交给主脑 →':'发送给主脑 →';
      if(ready){
        const model=targetLabel(snapshot.target);
        destination.textContent=teamOn?
          (model?model+'　':'')+'将发送这句话、适用的记忆观察和最近最多 4 轮对话，可能产生模型费用。支持已授权可分享的文字研判、内置合成检索实验及单独授权的 Python 代码修复；明确交办的目标可能转交 Paperclip，只讨论不派单。':
          (model?model+'　':'')+'将向当前模型发送消息、适用的记忆观察和最多 4 轮对话。不读取目录，可能产生费用。';
        if(teamOn&&teamData().project_alias){
          destination.textContent+=' 改码时请点名项目 '+teamData().project_alias+'，相关代码与测试会发送给当前模型。';
        }
      }else{
        let why=v2?error:str(snapshot.runtime_error||snapshot.error);
        if(!snapshot.target)why=why||'尚未选择模型';
        else if(snapshot.ready!==true)why=why||'模型尚未就绪';
        destination.textContent=(why?why.replace(/[。.]?$/,'')+'。':'')+
          (teamOn?'主脑对话需先配置可用模型并等待就绪，不能使用仅本机模式。':'日常交流需先选择可用模型并等待就绪，不能使用仅本机模式。');
      }
    }else{
      launch.disabled=sending||running||(!offline.checked&&!available);
      launch.textContent=running?'主脑探索中…':sending?'正在发送…':offline.checked?'在本机整理':'交给主脑探索 →';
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
          '提交即允许发送委托、授权目录的相对文件名和片段、适用的记忆观察、本人补充与本次回复，可能产生费用。'+
          (teamOn?'目录探索只整理与研判已授权目录，不派单。':'');
      }
    }
    modeButtons.forEach(btn=>{btn.disabled=!!sending;});
    if(chatContextRow)chatContextRow.hidden=!chat;
    updateChatContext();
    updateLearnHint();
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
    const checkbox=input('input',{type:'checkbox',checked:r.learn!==false});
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
  function habitsView(r){
    const list=arr(r&&r.habits).filter(label=>typeof label==='string'&&label.trim());
    if(!list.length)return null;
    const box=el('div','run-habits',el('small','run-habits-label','本次参考'));
    for(const label of list)box.append(el('span','habit-chip',label.trim()));
    return box;
  }
  function chatReport(r){
    const status=chatStatusLabels[r.status]||str(r.status)||'状态未知';
    const goal=goalForChatRun(r), teamOn=teamEnabled();
    const meta=el('small','');
    const updated=Number(r.updated);
    if(Number.isFinite(updated)&&updated>0)meta.append(date(updated)+'　');
    meta.append(el('span','tag status-tag',status));
    const box=el('div','box report chat-report',line(el('h3','',teamOn?'主脑对话':'日常交流'),meta));
    box.append(el('div','chat-turn chat-question',
      el('span','chat-role','你'),el('div','chat-text',str(r.question))));
    const reply=str(r.reply);
    if(reply)box.append(el('div','chat-turn chat-reply'+(goal?' chat-receipt':''),
      el('span','chat-role',goal?'接单回执':'主脑'),el('div','chat-text',reply)));
    if(goal){
      const note=el('div','chat-receipt-note',
        el('span','','这只是接单回执，不是最终结论。真实进度、验收、返工与最终结论以下方「主脑目标」任务卡为准。 '));
      const jump=button('查看任务卡 ↓',()=>{
        const card=Array.from(document.querySelectorAll('#team-goals [data-team-goal]'))
          .find(node=>node.dataset.teamGoal===idKey(goal.id));
        if(card)card.scrollIntoView?.({block:'center'});
      },'link');
      jump.dataset.teamJump=idKey(goal.id);
      note.append(jump);
      box.append(note);
    }
    if(r.status==='running'){
      box.append(el('div','chat-waiting',str(r.progress)||'正在思考，先不用重复发送。'));
      const stop=button('停止回复',async()=>{
        await api('stop',{id:r.id});await refresh(true);
      },'link danger');
      stop.dataset.action='stop';
      box.append(row(stop));
    }else{
      if(r.status==='done'&&!reply&&!goal)box.append(para('这次没有收到答复，可以再发一次。'));
      if(r.status==='done'&&!reply&&goal)box.append(para('已记入主脑目标，尚无接单回执；进度与结论请以任务卡为准。'));
      if(r.status!=='done'&&str(r.progress))box.append(para(str(r.progress)));
      box.append(button('删除这段对话',()=>show('删除整段对话？',
        para('这会移除本机保存的该段对话和关联的学习依据。已发送给模型的内容无法收回。'),
        button('确认删除对话',async()=>{
          await api('remove-chat',{id:r.id});
          $('modal').close();
          await refresh(true);
        },'danger')),'link danger'));
    }
    for(const warning of arr(r.warnings))box.append(el('div','warning',str(warning)));
    const habits=habitsView(r);
    if(habits)box.append(habits);
    return box;
  }
  function report(r){
    r=r&&typeof r==='object'?r:{};
    if(r.kind==='chat')return chatReport(r);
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
    const habits=habitsView(r);
    if(habits)box.append(habits);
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

  function learningChip(text,className){
    return el('span','learning-chip'+(className?' '+className:''),text);
  }
  function drawLearningStatus(learning){
    const engine=learningEngine(learning);
    const message=str(learning&&learning.error).trim();
    if(learningError){learningError.hidden=!message;learningError.textContent=message?'记忆服务错误：'+message:'';}
    if(learningDetails)learningDetails.hidden=!engine;
    if(!learningStatus)return;
    learningStatus.hidden=!engine;
    if(!engine){
      if(learningStatusKey){learningStatusKey='';learningStatus.replaceChildren();}
      return;
    }
    const enabled=learning.enabled===true;
    const pending=finiteCount(learning.pending), cleanup=finiteCount(learning.cleanup);
    const lastSync=Number(learning.last_sync);
    const hasLast=learning.last_sync!==null&&learning.last_sync!==undefined&&learning.last_sync!==''&&
      Number.isFinite(lastSync)&&lastSync>0;
    const endpointText=str(learning.endpoint).trim();
    const key=JSON.stringify([engine,enabled,learning.reflecting===true,pending,cleanup,
      hasLast?lastSync:null,endpointText]);
    if(key===learningStatusKey&&learningStatus.childNodes.length)return;
    learningStatusKey=key;
    learningStatus.replaceChildren();
    if(engine==='honcho'){
      learningStatus.append(
        learningChip(enabled?'Honcho 记忆服务已配置':'Honcho 记忆服务已停用',enabled?'is-ok':'is-off'),
        learningChip(learning.reflecting===true?'后台正在反思中':pending>0?'后台排队中':'后台空闲',
          learning.reflecting===true?'is-busy':''),
        learningChip('待处理 '+pending+' 条'),
        learningChip('待远端清理 '+cleanup+' 项',cleanup>0?'is-warn':''),
        learningChip(hasLast?'上次同步 '+date(lastSync):'尚未同步'),
        learningChip('服务地址 '+(endpointText||'未配置'),endpointText?'learning-endpoint':'is-warn'));
    }else{
      learningStatus.append(learningChip('记忆服务离线（未连接 Honcho）','is-warn'));
      if(learning.reflecting===true)learningStatus.append(learningChip('后台正在反思中','is-busy'));
      learningStatus.append(
        learningChip('待处理 '+pending+' 条'),
        learningChip('待远端清理 '+cleanup+' 项',cleanup>0?'is-warn':''),
        learningChip(hasLast?'上次同步 '+date(lastSync):'尚未同步'),
        learningChip('服务地址 '+(endpointText||'未配置'),endpointText?'learning-endpoint':'is-warn'));
    }
  }
  function learningItem(item){
    const learning=learningData();
    const rawStatus=str(item.status);
    const knownStatus=Object.prototype.hasOwnProperty.call(learningStatusLabels,rawStatus);
    const status=knownStatus?rawStatus:'';
    const masterOff=!!learning&&learning.enabled===false;
    const paused=masterOff&&(rawStatus==='active'||rawStatus==='candidate'||rawStatus==='uncertain');
    const shownStatus=paused?'paused':status;
    const statusText=learningStatusLabels[shownStatus]||rawStatus||'状态未知';
    const label=str(item.label).trim()||'未命名的观察';
    const kind=str(item.kind).trim()||'观察';
    const scope=str(item.scope).trim();
    const count=Number(item.count), updated=Number(item.updated);
    const meta=[];
    if(scope)meta.push('范围：'+scope);
    if(Number.isFinite(count)&&count>0)meta.push('有效依据来自 '+Math.trunc(count)+' 次独立交流或任务');
    if(Number.isFinite(updated)&&updated>0)meta.push('更新于 '+date(updated));
    const main=el('div','learning-item-main',
      el('span','tag learning-kind',kind),el('strong','learning-label',label),
      el('span','learning-state state-'+(shownStatus||'unknown'),statusText));
    const actions=el('div','learning-actions');
    if(learningEngine(learning)){
      const correct=button('纠正',()=>openLearningCorrection(item),'link');
      correct.dataset.learningAction='correct';correct.dataset.id=str(item.id);
      correct.title='用你的原话纠正这条观察';
      actions.append(correct);
    }
    if(rawStatus==='dismissed'){
      const restore=button('恢复',()=>changeLearning(item,'restore'),'link');
      restore.dataset.learningAction='restore';restore.dataset.id=str(item.id);
      restore.title='误点后可恢复这条观察';
      actions.append(restore);
    }else{
      const dismiss=button('别再用',()=>changeLearning(item,'dismiss'),'link danger');
      dismiss.dataset.learningAction='dismiss';dismiss.dataset.id=str(item.id);
      dismiss.title='忽略这条观察，之后可以恢复';
      actions.append(dismiss);
    }
    const box=el('article','learning-item'+(status?' is-'+status:'')+(paused?' is-paused':''),line(main,actions));
    box.dataset.learningId=str(item.id);
    if(meta.length)box.append(el('small','learning-meta',meta.join(' · ')));
    if(item.reason)box.append(el('small','learning-meta',str(item.reason)));
    if(rawStatus==='candidate'||rawStatus==='uncertain'){
      box.append(el('small','learning-caveat',rawStatus==='candidate'?
        '候选线索：来自有限的本人原话，尚未核实，不作为事实或新的权限。':
        '存疑观察：依据存在矛盾或不足，尚待核实，不作为事实或新的权限。'));
    }
    const examples=arr(item.examples).filter(example=>example&&typeof example==='object');
    const sources=[...new Set(examples.map(example=>str(example.source).trim()).filter(Boolean))];
    if(sources.length){
      box.append(el('small','learning-sources','来源：'+sources.slice(0,3).join('、')+
        (sources.length>3?' 等 '+sources.length+' 个来源':'')));
    }
    if(examples.length){
      const evidence=el('details','learning-evidence');
      evidence.append(el('summary','','查看来源与依据（'+examples.length+'）'));
      for(const example of examples){
        const source=str(example.source).trim()||'交流记录';
        const exampleUpdated=Number(example.updated);
        evidence.append(el('div','learning-example',
          el('small','','来源：'+source+(Number.isFinite(exampleUpdated)?' · '+date(exampleUpdated):'')),
          el('div','learning-quote',str(example.quote))));
      }
      box.append(evidence);
    }
    return box;
  }
  function applyLearningResponse(result,fallback){
    if(result&&result.learning&&typeof result.learning==='object'){
      if(snapshot)snapshot.learning={...(snapshot.learning&&typeof snapshot.learning==='object'?snapshot.learning:{}),...result.learning};
      return;
    }
    const learning=learningData();
    if(learning&&result&&result.item&&typeof result.item==='object'){
      learning.items=arr(learning.items);
      const index=learning.items.findIndex(item=>item&&sameId(item.id,result.item.id));
      if(index>=0){learning.items[index]={...learning.items[index],...result.item};return;}
    }
    if(learning&&result&&result.id!=null&&typeof result.status==='string'){
      learning.items=arr(learning.items);
      const index=learning.items.findIndex(item=>item&&sameId(item.id,result.id));
      if(index>=0){learning.items[index]={...learning.items[index],status:result.status};return;}
    }
    fallback();
  }
  function drawLearning(){
    if(!learningSection)return;
    const learning=learningData();
    const firstDisplay=learningSection.hidden;
    learningSection.hidden=!learning;
    if(firstDisplay&&learning&&location.hash==='#learning')learningSection.scrollIntoView?.();
    if(!learning){learningKey='';updateLearnHint();return;}
    const items=arr(learning.items).filter(item=>item&&typeof item==='object');
    const enabled=learning.enabled===true;
    const engine=learningEngine(learning);
    drawLearningStatus(learning);
    if(learningToggle){learningToggle.checked=enabled;learningToggle.disabled=learningBusy;}
    if(learningReflect){
      learningReflect.hidden=!learningCanReflect(learning);
      learningReflect.disabled=learningBusy||learning.reflecting===true;
      learningReflect.setAttribute('aria-busy',learning.reflecting===true?'true':'false');
      learningReflect.title=learning.reflecting===true?
        '后台正在反思，完成后状态会自动更新。':
        '后台会自动反思，通常无需手动操作；点击会让排队内容尽快处理，可能产生费用。';
    }
    if(learningSummary)learningSummary.textContent=enabled?
      '已开启 · 共 '+items.length+' 条':'已关闭 · 保留 '+items.length+' 条';
    if(learningNote)learningNote.textContent=learningNoteText(learning);
    updateLearnHint();
    const key=JSON.stringify(learning);
    if(key===learningKey&&learningList.childNodes.length)return;
    learningKey=key;
    learningList.replaceChildren();
    if(!items.length){
      let empty;
      if(engine==='offline')empty=enabled?
        '记忆服务当前离线，不会积累新的观察；已有记录会显示在这里。':'持续学习已停用，暂无记录。';
      else if(engine==='honcho')empty=enabled?
        '还没有可参考的记录。新授权的本人原话会在后台处理，候选与存疑观察会显示在这里供你核对。':'持续学习已停用，暂无记录。';
      else empty=enabled?'暂时还没有记录。多交流几次，这里会出现观察到的经验。':'持续学习已关闭，暂时没有记录。';
      learningList.append(el('p','learning-empty',empty));
    }
    for(const item of items)learningList.append(learningItem(item));
    if(learningToggle)learningToggle.disabled=learningBusy;
  }
  function openLearningCorrection(item){
    const body=input('textarea',{rows:4,maxLength:800,placeholder:'用你自己的话说明哪里不对、实际情况是什么…'});
    body.setAttribute('aria-label','用你的原话纠正这条观察');
    const meta=[str(item.kind).trim(),str(item.scope).trim()].filter(Boolean).join(' · ');
    const target=el('div','box learning-correction-target',...(meta?[el('small','',meta)]:[]),
      el('div','entry',str(item.label)));
    show('用原话纠正这条观察',
      para('写出实际情况，或指出这条观察哪里不对。你的原话会作为纠正依据跨服务发送给 Honcho 记忆服务；候选与存疑观察只是待核对的线索，不是事实。'),
      target,body,
      el('small','','纠正可能产生模型费用；会同时停用依赖相同原话的推断，不会扩大目录、模型或任务权限。'),
      button('提交纠正',async()=>{
        const words=body.value.trim();
        if(!words)throw Error('请先写下你的纠正。');
        const result=await api('learning',{id:item.id,action:'correct',body:words});
        chatContinuations.clear();
        applyLearningResponse(result,()=>{});
        $('modal').close();
        learningKey='';
        await refresh();
        notify('已提交你的纠正，记忆服务会按原话重新核对。');
      },'primary'));
  }
  async function reflectLearning(){
    const learning=learningData();
    if(!learningCanReflect(learning)||learningBusy||learning.reflecting===true)return;
    learningBusy=true;
    learningKey='';
    drawLearning();
    try{
      const result=await api('learning',{action:'reflect'});
      applyLearningResponse(result,()=>{});
      chatContinuations.clear();
      learningKey='';
      drawLearning();
      await refresh();
      notify('已请 Honcho 记忆服务尽快处理后台反思。');
    }catch(e){failure(e);}
    finally{learningBusy=false;learningKey='';drawLearning();}
  }
  async function changeLearning(item,action){
    const learning=learningData();
    if(!learning)return;
    try{
      const result=await api('learning',{id:item.id,action});
      chatContinuations.clear();
      applyLearningResponse(result,()=>{
        const current=learningData();
        if(!current)return;
        current.items=arr(current.items);
        const target=current.items.find(entry=>entry&&sameId(entry.id,item.id));
        if(!target)return;
        if(action==='dismiss'){
          if(target.status!=='dismissed')priorLearningStatus.set(idKey(item.id),target.status);
          target.status='dismissed';
        }else if(action==='restore'){
          target.status=priorLearningStatus.get(idKey(item.id))||'candidate';
          priorLearningStatus.delete(idKey(item.id));
        }
      });
      learningKey='';
      drawLearning();
      await refresh();
      notify(action==='dismiss'?'已忽略这条观察，可随时恢复。':'已恢复这条观察。');
    }catch(e){failure(e);}
  }

  function taskRejected(status){
    return /reject|refus|declin|return|rework|retry|fail|拒|驳回|退回|返工|未通过/i.test(str(status));
  }
  function taskGroups(tasks){
    const groups=new Map();
    arr(tasks).forEach((task,index)=>{
      if(!task||typeof task!=='object')return;
      const rawId=idKey(task.id), key=rawId?'id:'+rawId:'one:'+index;
      let group=groups.get(key);
      if(!group){group={id:rawId,title:'',rows:[]};groups.set(key,group);}
      group.rows.push({task,index});
      if(!group.title)group.title=str(task.title).trim();
    });
    const list=[];
    for(const group of groups.values()){
      group.rows.sort((a,b)=>{
        const an=Number(a.task.attempt), bn=Number(b.task.attempt);
        const av=Number.isFinite(an)?an:Number.MAX_SAFE_INTEGER;
        const bv=Number.isFinite(bn)?bn:Number.MAX_SAFE_INTEGER;
        return av-bv||a.index-b.index;
      });
      group.title=group.title||str(group.rows[0].task.title).trim()||'未命名工作项';
      list.push(group);
    }
    return list;
  }
  function reasonLabel(status,hasLater){
    const s=str(status).toLowerCase();
    if(/reject|refus|declin|return|拒|驳回|退回|未通过/.test(s))return '拒收原因';
    if(/rework|retry|返工/.test(s))return '返工原因';
    return hasLater?'该次未通过原因':'原因';
  }
  function taskAttemptNode(task,hasLater){
    const rawStatus=str(task.status).trim();
    const mapped=taskStatusLabels[rawStatus.toLowerCase()];
    const head=el('div','team-attempt-head');
    const attempt=Number(task.attempt);
    if(Number.isFinite(attempt)&&attempt>0)head.append(el('span','team-attempt-no','第 '+Math.trunc(attempt)+' 次尝试'));
    const state=el('span','team-task-state'+(taskRejected(rawStatus)?' is-rejected':''),mapped||rawStatus||'状态未知');
    if(mapped){state.append(el('code','',rawStatus));state.title='原始状态：'+rawStatus;}
    head.append(state);
    const worker=str(task.worker).trim();
    if(worker)head.append(el('span','team-worker','成员 '+worker));
    const issue=str(task.issue).trim(), url=safeIssueUrl(task.url);
    if(issue||url){
      const wrap=el('span','team-issue');
      if(url){
        const link=el('a','team-issue-link',issue||'查看工单');
        link.href=url;link.target='_blank';link.rel='noopener noreferrer';
        link.title='在本机 Paperclip 打开工单（新窗口）';
        wrap.append('工单 ',link,' ↗');
      }else{
        wrap.append('工单 ',el('span','',issue||'未提供链接'));
      }
      head.append(wrap);
    }
    const node=el('li','team-attempt',head);
    const reason=str(task.reason).trim();
    if(reason)node.append(el('p','team-reason',
      el('span','team-reason-label',reasonLabel(rawStatus,hasLater)+'：'),el('span','',reason)));
    const artifact=str(task.artifact).trim();
    if(artifact){
      const {baseline,candidate,split}=task.evidence||{};
      const runs=Object.entries({baseline:'原版',regression:'回归',repro:'复现用例',additional:'独立反例',holdout:'额外验收'})
        .filter(([key])=>Number.isInteger(task.evidence?.[key]?.ran))
        .map(([key,label])=>{
          const r=task.evidence[key];
          return label+' '+r.ran+' 项'+(r.ok?'通过':'，失败 '+r.failures+'，错误 '+r.errors);
        });
      const score=runs.length?runs.join(' · ')+' · ':baseline&&candidate?
        (split==='confirm'?'复验':'开发')+'命中 '+baseline.hits+' → '+candidate.hits+' / '+candidate.total+' · ':'';
      const delivery=el('details','team-delivery',el('summary','',score+'查看成员交付'),
        el('p','team-artifact',el('span','team-artifact-label','产物：'),el('span','',artifact)));
      delivery.dataset.delivery=task.id;
      node.append(delivery);
    }
    return node;
  }
  function taskGroupNode(group){
    const box=el('section','team-task');
    const head=el('div','team-task-head',el('h4','team-task-title',group.title));
    if(group.rows.length>1)head.append(el('small','team-rework','共 '+group.rows.length+' 次尝试 · 返工轨迹'));
    else if(Number(group.rows[0].task.attempt)>1||str(group.rows[0].task.rework_of).trim())
      head.append(el('small','team-rework','返工尝试'));
    box.append(head);
    const list=el('ol','team-attempts');
    group.rows.forEach((row,index)=>list.append(taskAttemptNode(row.task,index<group.rows.length-1)));
    box.append(list);
    return box;
  }
  function teamDecisions(raw){
    const items=arr(raw).filter(item=>item&&typeof item==='object');
    if(!items.length)return null;
    const timed=items.every(item=>Number.isFinite(Number(item.at))&&Number(item.at)>0);
    const ordered=timed?items.map((item,index)=>({item,index}))
      .sort((a,b)=>Number(a.item.at)-Number(b.item.at)||a.index-b.index).map(entry=>entry.item):items;
    const box=el('details','team-decisions');
    box.append(el('summary','','决策记录 '+ordered.length+' 条'));
    const list=el('ol','team-decision-list');
    for(const item of ordered){
      const at=timeText(item.at), action=str(item.action).trim(), reason=str(item.reason).trim();
      const row=el('li','team-decision');
      if(at)row.append(el('time','',at));
      if(action)row.append(el('span','team-decision-action',action));
      if(reason)row.append(el('span','team-decision-reason',reason));
      if(row.childNodes.length)list.append(row);
    }
    if(list.childNodes.length)box.append(list);
    return box;
  }
  function teamCard(goal){
    const status=str(goal.status).trim();
    const known=Object.prototype.hasOwnProperty.call(goalStatusLabels,status);
    const card=el('article','team-card is-'+(known?status:'unknown'));
    if(goal.id!==undefined&&goal.id!==null)card.dataset.teamGoal=idKey(goal.id);
    card.dataset.teamStatus=status;
    const meta=el('div','team-card-meta',
      el('span','team-state state-'+(known?status:'unknown'),known?goalStatusLabels[status]:(status||'状态未知')));
    const metaBits=[];
    if(str(goal.id).trim())metaBits.push('目标 '+str(goal.id).trim());
    const runNo=Number(goal.run);
    if(Number.isFinite(runNo)&&runNo>0)metaBits.push('来自对话 #'+Math.trunc(runNo));
    const updated=timeText(goal.updated);
    if(updated)metaBits.push('更新于 '+updated);
    if(metaBits.length)meta.append(el('span','',metaBits.join(' · ')));
    const actions=el('div','team-card-actions');
    const key=idKey(goal.id);
    if(key){
      const busy=teamBusy.has(key);
      const controlAction=status==='paused'?'resume':TEAM_ACTIVE.has(status)?'pause':'';
      if(controlAction){
        const control=button(busy?'处理中…':controlAction==='pause'?'暂停目标':'继续目标',
          teamAction(goal,controlAction),controlAction==='pause'?'team-pause':'team-resume');
        control.dataset.teamAction=controlAction;
        control.dataset.teamId=key;
        control.disabled=busy;
        if(busy)control.setAttribute('aria-busy','true');
        control.title=controlAction==='pause'?
          '冻结主脑的新动作；已派出的工单和在途执行不会自动停止，需另行核对':
          '重新核对当前状态、权限与已有产物，再继续推进';
        actions.append(control);
      }
    }
    card.append(el('div','team-card-head',
      el('div','team-card-title',el('h3','',str(goal.goal).trim()||'主脑尚未写明目标'),meta),actions));
    const label=status==='done'?'最终结论':status==='blocked'?'当前阻塞':status==='paused'?'暂停时进展':'当前进展';
    const summary=str(goal.summary).trim()||
      (status==='done'?'主脑已完成目标，尚未写入最终结论。':'主脑尚未写入摘要。');
    card.append(el('p','team-summary',
      el('span','team-summary-label',label),el('span','team-summary-text',summary)));
    if(status==='paused')card.append(el('p','team-pause-hint',
      '已暂停：主脑的新动作已冻结；已派出的工单与在途执行不会因此自动停止，是否仍在运行需另行核对。'));
    const tasks=arr(goal.tasks).filter(task=>task&&typeof task==='object');
    const reads=arr(goal.exploration).filter(event=>event.tool==='read_code');
    if(reads.length)card.append(el('details','team-exploration',
      el('summary','team-tasks-title','主脑查阅了 '+new Set(reads.map(event=>event.file)).size+' 个文件'),
      ...reads.map(event=>el('div','',event.file+' · 第 '+event.start+' 至 '+(event.start+event.count-1)+' 行'))));
    const approved=tasks.find(task=>task.id===goal.delivery&&task.status==='accepted'&&task.kind==='audit_code');
    const patch=approved?.evidence?.patch;
    if(status==='done'&&patch&&approved.evidence.meets){
      const download=button('下载补丁和测试',()=>{
        const url=URL.createObjectURL(new Blob([patch],{type:'text/plain;charset=utf-8'}));
        const link=document.createElement('a');
        link.href=url;
        link.download='project-'+runNo+'.patch';
        link.click();
        setTimeout(()=>URL.revokeObjectURL(url),10000);
      },'team-download');
      card.append(el('div','team-output',download,
        el('span','','基于 '+str(approved.evidence.commit).slice(0,10)+' · 已独立复验，未合入原仓库')),
        el('details','team-patch',el('summary','team-tasks-title','查看代码差异与回归测试'),el('pre','',patch)));
    }
    const groups=taskGroups(tasks);
    if(groups.length){
      const reworks=tasks.filter(task=>Number(task.attempt)>1||str(task.rework_of).trim()).length;
      const list=el('div','team-tasks',
        el('h4','team-tasks-title','工作项 · '+groups.length+' 项 / '+tasks.length+' 次尝试'+
          (reworks?' · 返工轨迹 '+reworks+' 条':'')));
      for(const group of groups)list.append(taskGroupNode(group));
      if(status==='done'||status==='blocked'){
        const history=el('details','team-history',el('summary','team-tasks-title',
          '查看 '+tasks.length+' 张工作记录'+(reworks?' · 其中返工 '+reworks+' 次':'')),list);
        card.append(history);
      }else card.append(list);
    }else{
      card.append(el('p','team-empty-tasks','还没有工作项记录。'));
    }
    const decisions=teamDecisions(goal.decisions);
    if(decisions)card.append(decisions);
    return card;
  }
  function teamAction(goal,action){
    return async()=>{
      const key=idKey(goal.id);
      if(!key||teamBusy.has(key))return;
      teamBusy.add(key);
      teamNotice=action==='pause'?
        '正在请求暂停：主脑将停止开始新动作；在途执行需另行核对。':
        '正在请求继续：主脑会先核对当前状态。';
      teamNoticeWarn=false;
      drawTeam();
      try{
        await api('team',{id:goal.id,action});
        if(action==='pause'){
          teamNotice='已请求暂停：主脑的新动作已冻结；已派出的工单和在途执行不会因此自动停止，是否仍在运行需要另行核对。';
          teamNoticeWarn=true;
          notify('已请求暂停目标：新动作冻结，在途执行需另行核对。');
        }else{
          teamNotice='已请求继续：主脑会先重新核对当前状态、权限与已有产物，再决定下一步。';
          teamNoticeWarn=false;
          notify('已请求继续目标。');
        }
        drawTeam();
        await refresh();
        drawTeam();
      }catch(e){
        teamNotice='';
        teamNoticeWarn=false;
        throw e;
      }finally{
        teamBusy.delete(key);
        drawTeam();
      }
    };
  }
  function scrollTeamHash(){
    if(location.hash!=='#team'||!teamEnabled()||!teamSection||teamHashScrolled)return;
    teamHashScrolled=true;
    teamSection.scrollIntoView?.({block:'start'});
  }
  function drawTeam(){
    if(!teamSection||!teamGoalsHost)return;
    const on=teamEnabled();
    teamSection.hidden=!on;
    if(!on){
      teamGoalsHost.replaceChildren();
      if(teamSummary)teamSummary.textContent='';
      if(teamNoticeEl){teamNoticeEl.hidden=true;teamNoticeEl.textContent='';teamNoticeEl.classList.remove('warn');}
      teamNotice='';teamNoticeWarn=false;
      return;
    }
    const goals=teamGoals();
    const active=goals.filter(goal=>TEAM_ACTIVE.has(str(goal.status))).length;
    const done=goals.filter(goal=>str(goal.status)==='done').length;
    const paused=goals.filter(goal=>str(goal.status)==='paused').length;
    if(teamSummary){
      teamSummary.textContent=goals.length?
        ['共 '+goals.length+' 个目标',active?active+' 个进行中':'',done?done+' 个已完成':'',
          paused?paused+' 个已暂停':''].filter(Boolean).join(' · '):
        '还没有目标';
    }
    if(teamNoticeEl){
      teamNoticeEl.hidden=!teamNotice;
      teamNoticeEl.textContent=teamNotice;
      teamNoticeEl.classList.toggle('warn',teamNoticeWarn);
    }
    const detailKey=box=>JSON.stringify([box.closest('.team-card')?.dataset.teamGoal,box.className,box.dataset.delivery]);
    const expanded=new Set([...teamGoalsHost.querySelectorAll('details[open]')].map(detailKey));
    teamGoalsHost.replaceChildren();
    if(!goals.length){
      teamGoalsHost.append(el('p','team-empty',
        '还没有目标。在主脑对话里直接说清想做的研究或要纠正的方向；只讨论不会派单，明确交办后主脑会核对授权并判断是否转交 Paperclip。'));
      scrollTeamHash();
      return;
    }
    for(const goal of goals)teamGoalsHost.append(teamCard(goal));
    teamGoalsHost.querySelectorAll('details').forEach(box=>{box.open=expanded.has(detailKey(box));});
    scrollTeamHash();
  }

  function draw(){
    drawTeam();
    const runs=arr(snapshot&&snapshot.runs);
    host.replaceChildren();
    const waiting=runs.filter(r=>r&&r.status==='waiting'&&r.kind!=='chat').length;
    document.title=waiting?'主脑有问题想核实 · 了解我':teamEnabled()?'主脑工作台':'了解我 · 主脑工作台';
    const home=document.querySelector('nav a[href="#home"]');
    if(home)home.textContent=waiting?'待回复 '+waiting:'了解我';
    if(runs.length){
      host.append(line(el('h2','','主脑的回复'),el('small','','进度自动保存')),report(runs[0]));
      for(const r of runs.slice(1)){
        if(!r)continue;
        if(r.status==='waiting'&&r.kind!=='chat')host.append(report(r));
        else{
          const summary=r.kind==='chat'?
            [r.updated?date(r.updated):'',str(r.question).replace(/\s+/g,' ').slice(0,70),
              chatStatusLabels[r.status]||str(r.status)].filter(Boolean).join('　'):
            [r.updated?date(r.updated):'',arr(r.labels).map(str).join(' / '),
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
      applyTeamDefault();
      applyModeUI();
      syncChatProgress(current.runs);
      renderRoute();
      const key=JSON.stringify(snapshot);
      if(key!==last){
        captureDrafts();
        draw();
        restoreDrafts();
        last=key;
      }
      drawLearning();
      if(sync||old.some(o=>o&&o.status==='running'&&
          !current.runs.some(r=>r&&r.id===o.id&&r.status==='running')))await load();
    }catch(e){
      if(typeof document!=='undefined'&&document.getElementById&&document.getElementById('message'))failure(e);
    }
    finally{
      if(token===request){
        const running=arr(snapshot&&snapshot.runs).some(r=>r&&r.status==='running');
        const learning=learningData();
        const syncing=!!learning&&learning.engine==='honcho'&&learning.enabled===true&&
          (learning.reflecting===true||finiteCount(learning.pending)>0||finiteCount(learning.cleanup)>0);
        pollTimer=setTimeout(()=>refresh(),running?1100:teamActive()?1200:syncing?3000:15000);
      }
    }
  }
  $('mission').onsubmit=act(async()=>{
    if(!snapshot||launch.disabled)return;
    const message=field.value.trim();
    if(!message)throw Error(mode==='chat'?'想聊点什么？先写下你的消息。':'请告诉主脑要查看的本机工作目录。');
    const submittedMode=mode, learn=!noLearn.checked;
    let key, payload;
    if(submittedMode==='chat'){
      if(!chatAvailable())throw Error('日常交流需要已就绪的模型，当前不能发送。');
      const target=snapshot.target, previous=previousChat();
      key=JSON.stringify({kind:'chat',message,target,learn,previous});
      if(!attempt||attempt.key!==key)attempt={key,id:crypto.randomUUID()};
      payload={message,target,send:true,request_id:attempt.id,learn,previous};
    }else{
      const local=offline.checked, target=local?null:snapshot.target;
      key=JSON.stringify({kind:'explore',message,local,target,learn});
      if(!attempt||attempt.key!==key)attempt={key,id:crypto.randomUUID()};
      payload={message,local,target,send:!local,request_id:attempt.id,learn};
    }
    sending=true;renderRoute();
    try{
      if(submittedMode==='chat'){
        const result=await api('chat',payload);
        const id=result&&result.id!=null?result.id:result&&result.run?result.run.id:null;
        if(id!=null)pendingChatIds.add(idKey(id));
      }else{
        await api('explore',payload);
      }
      attempt=null;
      noLearn.checked=false;
      if(mode===submittedMode&&field.value.trim()===message){
        field.value='';instructions[submittedMode]='';flushDrafts();
      }
      await refresh(true);
      host.scrollIntoView?.({block:'nearest'});
    }finally{sending=false;renderRoute();}
  });
  offline.onchange=renderRoute;
  noLearn.onchange=updateLearnHint;
  modeButtons.forEach(btn=>btn.addEventListener('click',()=>switchMode(btn.dataset.mode)));
  if(exploreShortcut)exploreShortcut.addEventListener('click',()=>switchMode('explore'));
  window.addEventListener('hashchange',()=>{
    teamHashScrolled=false;
    setTimeout(scrollTeamHash,0);
  });
  if(newChatButton)newChatButton.addEventListener('click',()=>{
    if(mode!=='chat'||!snapshot||newChatButton.disabled)return;
    chatContinuations.delete(targetKey(snapshot.target));
    updateChatContext();
    notify('下一句会开始一段新对话。');
    field.focus?.();
  });
  if(learningReflect)learningReflect.addEventListener('click',reflectLearning);
  if(learningToggle)learningToggle.addEventListener('change',async()=>{
    const learning=learningData();
    if(!learning||learningBusy)return;
    const enabled=learningToggle.checked;
    learningBusy=true;learningToggle.disabled=true;
    try{
      const result=await api('learning',{enabled});
      chatContinuations.clear();
      applyLearningResponse(result,()=>{if(snapshot&&snapshot.learning)snapshot.learning.enabled=enabled;});
      learningKey='';
      drawLearning();
      await refresh();
      notify(enabled?'已开启持续学习。':'已停用持续学习：新内容不会继续同步或参考，已同步的远端内容不会自动删除。');
    }catch(e){
      learningToggle.checked=!!(snapshot&&snapshot.learning&&snapshot.learning.enabled);
      failure(e);
    }finally{
      learningBusy=false;
      learningKey='';
      drawLearning();
    }
  });
  document.addEventListener('profile-refresh',()=>refresh());
  window.addEventListener('pagehide',flushDrafts);
  loadDrafts();
  applyModeUI();
  refresh();
})();
