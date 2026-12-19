// Offline jsdom contract test for the OpenCode V2 unified chief UI.
// Run from the portable directory with Node 22+ and jsdom installed:
//   NODE_PATH=../local/app/node_modules node tests/team_ui.cjs
// The test uses an in-process fake HTTP server; it never contacts a real Director,
// Paperclip, model gateway or the network.
const {JSDOM, VirtualConsole} = require('jsdom');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const {strict:assert} = require('node:assert');

const web = path.join(__dirname, '..', 'director', 'web');
const mime = {'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const target = ['fixture-model','http://127.0.0.1:1/v1'];
const overview = {sources:[], cards:[], kinds:[], recent:[], links:[], highlights:[], focus:'', work:false};
const requests = [];

function initialLearning(){
  return {enabled:true, engine:'honcho', pending:0, cleanup:0, error:'', reflecting:false,
    endpoint:'http://127.0.0.1:58163', last_sync:1766060000, items:[
      {id:1, kind:'工作偏好', label:'汇报先给结论，再列依据', scope:'日常交流与目录探索',
        status:'active', count:2, updated:1766060000, examples:[
          {source:'日常交流 #21', quote:'以后先给结论，再列依据。', updated:1766060000}]}]};
}
function initialGoals(){
  return [
    {id:'goal-review', run:12, goal:'降低文档漏检，误报率不能明显增加', status:'reviewing',
      summary:'候选 B 正在独立复验；候选 A 因误报上升被拒收，已要求返工。', updated:1766070000,
      decisions:[
        {at:1766068000, action:'reject', reason:'候选 A 在验证集的误报率上升 3 个百分点，超过上限。'},
        {at:1766069000, action:'rework', reason:'按统一口径补跑，并增加未参与调参的复验样本。'}],
      tasks:[
        {id:'task-a', title:'候选 A 误报复核', worker:'甲', attempt:1, issue:'PAP-101', status:'rejected',
          url:'http://127.0.0.1:3100/issues/PAP-101', reason:'误报率上升 3 个百分点，超过上限', artifact:'report-a-v1.md 摘要'},
        {id:'task-a', title:'候选 A 误报复核', worker:'甲', attempt:2, issue:'PAP-108', status:'running',
          url:'http://127.0.0.1:3100/issues/PAP-108', reason:'按统一口径复测并补充对照', artifact:''},
        {id:'task-b', title:'候选 B 独立复验', worker:'乙', attempt:1, issue:'PAP-109', status:'reviewing',
          url:'https://example.com/issues/PAP-109', reason:'等待未参与调参的样本结果',
          artifact:'<img src=x onerror="window.__xss=1"> 复验清单'},
        {id:'task-x', title:'采集对照样本', worker:'丙', attempt:1, issue:'PAP-111', status:'awaiting-review',
          url:'http://127.0.0.1:3100.evil.test/issues/PAP-111', reason:'等待授权', artifact:'样本清单'}]},
    {id:'goal-done', run:11, goal:'建立去重后的评测基线', status:'done',
      delivery:'task-base',exploration:[{tool:'read_code',file:'calc.py',start:1,count:9}],
      summary:'最终结论：旧基线因训练集与验证集样本重复作废；已用去重数据重建基线并通过复核。',
      updated:1766065000,
      decisions:[{at:1766064000, action:'accept', reason:'独立复核确认去重后的基线可复现。'}],
      tasks:[{id:'task-base', title:'重建去重基线', worker:'丁', attempt:1, issue:'PAP-090', status:'accepted',
        kind:'audit_code',evidence:{meets:true,commit:'1234567890ab',patch:'+<img src=x>',holdout:{ran:5,ok:true}},
        url:'http://127.0.0.1:3100/issues/PAP-090', reason:'复核通过', artifact:'baseline-v2 摘要'}]},
    {id:'goal-paused', run:10, goal:'探索去噪预处理路线', status:'paused',
      summary:'按你的要求先停一下，已保留旧产物。', updated:1766060000, decisions:[], tasks:[]},
    {id:'goal-blocked', run:9, goal:'外部评测集复验', status:'blocked',
      summary:'等待你确认是否可以使用外部评测集。', updated:1766055000, decisions:[], tasks:[]}
  ];
}
function initialRuns(){
  return [
    {id:12, kind:'chat', runtime:'opencode-v2', status:'done',
      question:'降低文档漏检，误报率不能明显增加；先读我授权的材料，可以在合成检索实验里试。',
      reply:'收到。我先核对授权材料和评测基线，再拆分派工并自动验收；有需要会在这个入口问你。',
      route:target, learn:true, updated:1766067000, progress:'', warnings:[], habits:[],
      actions:[], refs:[], dialogue:[], ask:null, findings:[], saved:[], sources:[], labels:[], coverage:[], calls:0},
    {id:9, kind:'explore', runtime:'opencode-v2', status:'done',
      question:'看看 docs 目录近两周的变化', labels:['docs'], progress:'已完成', updated:1766050000,
      route:target, findings:[], saved:[], refs:[], actions:[], dialogue:[], ask:null, coverage:[],
      calls:2, warnings:[], habits:[], learn:true}
  ];
}

const learning = initialLearning();
let team = {enabled:true, goals:initialGoals()};
let runs = initialRuns();
let nextRunId = 20;
let explorationGets = 0;
let failTeamId = null, failTeamError = '';
const pausedFrom = new Map();

function json(res, value, status=200){
  const bytes = Buffer.from(JSON.stringify(value));
  res.writeHead(status, {'Content-Type':'application/json; charset=utf-8','Content-Length':bytes.length});
  res.end(bytes);
}
function staticFile(res, name){
  try{
    const bytes = fs.readFileSync(path.join(web, name));
    res.writeHead(200, {'Content-Type':mime[path.extname(name)]||'application/octet-stream','Content-Length':bytes.length});
    res.end(bytes);
  }catch{
    res.writeHead(404);res.end('not found');
  }
}
function readBody(req){
  let raw = '';
  req.on('data', chunk => { raw += chunk; });
  return new Promise(resolve => req.on('end', () => {
    try{resolve(JSON.parse(raw));}catch{resolve(null);}
  }));
}
function addChat(body){
  const id = nextRunId++;
  runs.unshift({id, kind:'chat', runtime:'opencode-v2', status:'done', question:body.message,
    reply:'收到，我会按授权核对材料，再判断是只讨论还是推进目标。', route:target, learn:body.learn!==false,
    updated:1766071000+id, progress:'', warnings:[], habits:[], actions:[], refs:[], dialogue:[], ask:null,
    findings:[], saved:[], sources:[], labels:[], coverage:[], calls:0});
  if(team && team.enabled){
    team.goals.unshift({id:'goal-new-'+id, run:id, goal:body.message, status:'planning',
      summary:'已接单：主脑正在核对授权与材料，再决定只讨论还是分工。', updated:1766071000+id,
      decisions:[], tasks:[]});
  }
  return id;
}
function controlTeam(body){
  if(failTeamId === body.id) return {error:failTeamError || '操作没有保存，请稍后重试。'};
  const goal = team && team.goals.find(item => item.id === body.id);
  if(!goal) return {error:'这个目标已不存在'};
  if(body.action === 'pause'){
    if(goal.status !== 'paused'){
      pausedFrom.set(goal.id, goal.status);
      goal.status = 'paused';
      goal.decisions.push({at:1766072000, action:'pause', reason:'本人从工作台暂停'});
      goal.updated += 10;
    }
  }else if(body.action === 'resume'){
    goal.status = pausedFrom.get(goal.id) || 'running';
    pausedFrom.delete(goal.id);
    goal.decisions.push({at:1766073000, action:'resume', reason:'本人从工作台继续'});
    goal.updated += 10;
  }else{
    return {error:'无效的目标操作'};
  }
  return {ok:true};
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  if(req.method === 'GET'){
    if(url.pathname === '/') return staticFile(res, 'welcome.html');
    if(['/welcome.css','/welcome.js','/explore.js'].includes(url.pathname)) return staticFile(res, url.pathname.slice(1));
    if(url.pathname === '/api/profile') return json(res, overview);
    if(url.pathname === '/api/profile/sources') return json(res, {sources:[]});
    if(url.pathname === '/api/profile/explorations'){
      explorationGets++;
      const result = {runs, memories:[], learning, target, ready:true, runtime:'opencode-v2', runtime_error:''};
      if(team !== undefined) result.team = team;
      return json(res, result);
    }
    res.writeHead(404);return res.end('not found');
  }
  if(req.method === 'POST'){
    readBody(req).then(body => {
      requests.push({path:url.pathname, body});
      if(!body) return json(res, {error:'请求不是有效 JSON'}, 400);
      if(url.pathname === '/api/profile/chat') return json(res, {id:addChat(body)});
      if(url.pathname === '/api/profile/team'){
        const result = controlTeam(body);
        return json(res, result, result.error ? 400 : 200);
      }
      if(url.pathname === '/api/profile/learning') return json(res, {ok:true});
      json(res, {error:'not found'}, 404);
    });
    return;
  }
  res.writeHead(404);res.end('not found');
});

async function openWindow(base){
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => {errors.push(error);console.error('jsdom:', error.message);});
  const dom = await JSDOM.fromURL(base + '/', {
    resources:'usable', runScripts:'dangerously', virtualConsole,
    beforeParse(w){
      const timers = new Set(), controllers = new Set();
      const nativeSetTimeout = w.setTimeout.bind(w), nativeClearTimeout = w.clearTimeout.bind(w);
      w.setTimeout = (fn, ms, ...args) => {
        const id = nativeSetTimeout(() => {timers.delete(id); if(typeof fn === 'function') fn(...args);}, ms);
        timers.add(id);
        return id;
      };
      w.clearTimeout = id => {timers.delete(id); return nativeClearTimeout(id);};
      w.__abortFetches = () => {for(const controller of controllers) controller.abort();controllers.clear();};
      w.__clearTimers = () => {for(const id of timers) nativeClearTimeout(id);timers.clear();};
      w.fetch = (url, options={}) => {
        const controller = new AbortController();
        controllers.add(controller);
        return fetch(new URL(url, base), {...options, signal:controller.signal})
          .finally(() => controllers.delete(controller));
      };
      w.scrollTo = () => {};
      if(!w.HTMLElement.prototype.scrollIntoView) w.HTMLElement.prototype.scrollIntoView = () => {};
      const proto = w.HTMLDialogElement.prototype;
      if(!proto.showModal) proto.showModal = function(){this.open = true;};
      if(!proto.close) proto.close = function(){this.open = false;this.dispatchEvent(new w.Event('close'));};
    }
  });
  const win = dom.window;
  const $ = selector => win.document.querySelector(selector);
  const $$ = selector => [...win.document.querySelectorAll(selector)];
  async function until(fn, label, timeout=6000){
    const deadline = Date.now() + timeout;
    for(;;){
      try{if(fn()) return;}catch{}
      if(Date.now() > deadline){
        throw Error('timed out: ' + label + ' | message=' + $('#message').textContent + ' | error=' + $('#error').textContent +
          ' | goalCards=' + $('#team-goals').querySelectorAll('.team-card').length +
          ' | goals=' + $('#team-goals').textContent.slice(0, 180));
      }
      await sleep(25);
    }
  }
  return {win, dom, $, $$, until, errors};
}

(async () => {
  let active = null;
  const windows = [];
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = 'http://127.0.0.1:' + server.address().port;
  try{
    active = await openWindow(base);
    let {win, $, $$, until} = active;
    windows.push(active);

    // Team enabled: the home page defaults to the unified chief conversation and
    // still offers the existing directory-exploration shortcut and legacy UI.
    await until(() => $$('#team-goals .team-card').length === 4 && $('#mode-chat').classList.contains('active'),
      'team cards and default chief chat');
    await until(() => $('#learning-list .learning-item') && !$('#learning').hidden, 'Honcho panel beside team cards');

    assert.equal($('#team').hidden, false);
    assert.equal($('#mode-chat').getAttribute('aria-pressed'), 'true');
    assert.equal($('#mode-explore').getAttribute('aria-pressed'), 'false');
    assert.equal($('#mode-chat').textContent, '主脑对话');
    assert.equal($('#mode-explore').textContent, '目录探索');
    assert.equal($('#chat-context-row').hidden, false);
    assert.equal($('#offline-option').hidden, true);
    assert.equal($('#explore-shortcut').hidden, false);
    assert.equal($('#team-chat-help').hidden, false);
    assert.equal($('#chat-help').hidden, true);
    assert.equal($('#explore-help').hidden, true);
    assert.equal(win.document.body.classList.contains('team-enabled'), true);
    assert.ok($('#headline').textContent.includes('说一次'), 'team headline should say one message is enough');
    assert.ok($('#mode-explore').tagName === 'BUTTON');

    const help = $('#team-chat-help').textContent;
    for(const part of ['已授权可分享的文字研判', '内置合成检索实验', 'Paperclip', '费用',
      '不学习不等于不派单', '只讨论不派单', '任意操作本机']){
      assert.ok(help.includes(part), 'team chat help should mention ' + part + ', got ' + help);
    }
    const dest = $('#destination').textContent;
    for(const part of ['文字研判', '合成检索实验', 'Paperclip', '费用', '只讨论不派单']){
      assert.ok(dest.includes(part), 'destination should mention ' + part + ', got ' + dest);
    }
    assert.ok($('#learn-hint').textContent.includes('不学习不等于不派单'));
    assert.ok($('#page-footer').textContent.includes('Paperclip'));
    assert.ok($('#page-footer').textContent.includes('文字研判'));

    // Task cards: newest first, real summary, rejection reasons, attempts, decisions,
    // valid loopback issue links only, and escaped free text.
    const cards = $$('#team-goals .team-card');
    assert.deepEqual(cards.map(card => card.dataset.teamGoal), ['goal-review','goal-done','goal-paused','goal-blocked']);
    const review = cards[0];
    assert.ok(cards[1].textContent.includes('calc.py · 第 1 至 9 行'));
    assert.ok(cards[1].textContent.includes('额外验收 5 项通过'));
    assert.equal(cards[1].querySelector('.team-patch pre').textContent,'+<img src=x>');
    assert.ok(cards[1].querySelector('.team-download'));
    assert.equal(review.querySelector('.team-download'),null);
    assert.equal(review.dataset.teamStatus, 'reviewing');
    assert.ok(review.textContent.includes('验收中'));
    assert.ok(review.textContent.includes('候选 B 正在独立复验'));
    assert.ok(review.textContent.includes('候选 A 因误报上升被拒收'));
    assert.ok(review.textContent.includes('第 1 次尝试'));
    assert.ok(review.textContent.includes('第 2 次尝试'));
    assert.ok(review.textContent.includes('拒收原因'));
    assert.ok(review.textContent.includes('误报率上升 3 个百分点，超过上限'));
    assert.ok(review.textContent.includes('返工轨迹'));
    assert.ok(review.textContent.includes('候选 A 误报复核'));
    assert.ok(review.textContent.includes('成员 甲'));
    assert.ok(review.textContent.includes('产物：report-a-v1.md 摘要'));
    assert.ok(review.textContent.includes('PAP-101'));
    assert.ok(review.textContent.includes('PAP-108'));
    assert.ok(review.textContent.includes('PAP-111'));
    assert.ok(review.textContent.includes('awaiting-review'), 'unknown task status should stay visible as sent');
    assert.ok(review.textContent.includes('决策记录 2 条'));
    assert.ok(review.textContent.includes('候选 A 在验证集的误报率上升 3 个百分点，超过上限。'));
    assert.ok(review.textContent.includes('按统一口径补跑，并增加未参与调参的复验样本。'));
    assert.equal($$('#team-goals img').length, 0, 'task text must not be parsed as HTML');
    assert.ok(review.textContent.includes('<img src=x'), 'artifact text should stay literal text');
    assert.equal(win.__xss, undefined);

    const issueLinks = $$('#team-goals a');
    assert.ok(issueLinks.length >= 3, 'valid Paperclip loopback links should be rendered');
    for(const link of issueLinks){
      assert.ok(link.getAttribute('href').startsWith('http://127.0.0.1:3100/'), 'bad issue link: ' + link.getAttribute('href'));
      assert.equal(link.getAttribute('target'), '_blank');
      assert.ok((link.getAttribute('rel') || '').includes('noopener'));
      assert.ok((link.getAttribute('rel') || '').includes('noreferrer'));
    }
    assert.equal(review.querySelector('a[href*="example.com"]'), null, 'external issue URL must not become a link');
    assert.equal(review.querySelector('a[href*="evil"]'), null, 'lookalike issue URL must not become a link');
    assert.equal(review.querySelectorAll('.team-artifact a').length, 0, 'artifact is short text, not a URL');
    assert.equal(review.querySelector('a[href="http://127.0.0.1:3100/issues/PAP-101"]').textContent, 'PAP-101');
    assert.ok(review.innerHTML.includes('&lt;img'), 'unsafe HTML must be escaped as text');
    assert.ok($$('#team-goals .team-card').every(card => !card.querySelector('img')), 'unsafe HTML must not create nodes');

    const done = cards[1];
    assert.ok(done.textContent.includes('已完成'));
    assert.ok(done.textContent.includes('最终结论'));
    assert.ok(done.textContent.includes('最终结论：旧基线因训练集与验证集样本重复作废'));
    assert.equal(done.querySelector('[data-team-action]'), null, 'done goals need no pause/resume control');
    assert.equal(cards[2].dataset.teamStatus, 'paused');
    assert.ok(cards[2].textContent.includes('已暂停'));
    assert.ok(cards[2].querySelector('[data-team-action="resume"]'), 'paused goal needs resume');
    assert.equal(cards[2].querySelector('[data-team-action="pause"]'), null);
    assert.ok(cards[2].textContent.includes('在途执行'));
    assert.ok(cards[3].textContent.includes('已阻塞'));
    assert.ok(cards[3].textContent.includes('当前阻塞'));
    assert.equal(cards[3].querySelector('[data-team-action]'), null, 'blocked goals are not active and cannot be paused');

    // The chief's chat reply for a goal run is only an acknowledgment receipt;
    // the goal card carries the real progress and final conclusion.
    const chatReport = $('#investigations .chat-report');
    assert.ok(chatReport, 'existing chat report history should stay');
    assert.ok(chatReport.querySelector('h3').textContent.includes('主脑对话'));
    const receipt = chatReport.querySelector('.chat-reply');
    assert.ok(receipt.classList.contains('chat-receipt'));
    assert.equal(receipt.querySelector('.chat-role').textContent, '接单回执');
    assert.ok(receipt.textContent.includes('收到。我先核对授权材料'));
    assert.ok(!receipt.textContent.includes('最终结论'), 'receipt must not be presented as the final conclusion');
    const receiptNote = chatReport.querySelector('.chat-receipt-note');
    assert.ok(receiptNote && receiptNote.textContent.includes('不是最终结论'));
    assert.ok(receiptNote.textContent.includes('主脑目标'));
    assert.ok(receiptNote.querySelector('[data-team-jump="goal-review"]'), 'receipt should point at its task card');
    assert.ok($('#investigations').textContent.includes('看看 docs 目录近两周的变化'), 'old exploration history should stay');
    assert.equal($('#learning').hidden, false, 'Honcho UI should stay visible with team enabled');
    assert.ok($('#learning-list').textContent.includes('汇报先给结论'));
    assert.ok($('#learning-note').textContent.includes('Honcho'));

    // The directory-exploration shortcut is the existing mode, not a new mode or role.
    $('#explore-shortcut').click();
    await until(() => $('#mode-explore').classList.contains('active'), 'explore shortcut switches mode');
    assert.equal($('#mode-chat').getAttribute('aria-pressed'), 'false');
    assert.equal($('#offline-option').hidden, false);
    assert.equal($('#explore-help').hidden, false);
    assert.equal($('#team-chat-help').hidden, true);
    assert.equal($('#chat-context-row').hidden, true);
    assert.equal($('#explore-shortcut').hidden, true);
    assert.ok($('#headline').textContent.includes('最近的工作'));
    assert.equal($('#instruction').value, '');
    assert.equal($$('.mode-switch [data-mode]').length, 2, 'must not add a third mode or role selector');
    $('#mode-chat').click();
    await until(() => $('#mode-chat').classList.contains('active'), 'return to chief chat');
    assert.equal($('#offline-option').hidden, true);
    assert.equal($('#explore-shortcut').hidden, false);
    assert.equal($('#headline').textContent.startsWith('一个目标'), true);

    // A failed control request keeps the real state and surfaces the server error.
    let teamBefore = requests.filter(entry => entry.path === '/api/profile/team').length;
    failTeamId = 'goal-review';
    failTeamError = '暂停没有保存，请稍后重试。';
    $('#team-goals [data-team-goal="goal-review"] [data-team-action="pause"]').click();
    await until(() => $('#message').textContent.includes(failTeamError), 'team error shown');
    await until(() => {
      const button = $('#team-goals [data-team-goal="goal-review"] [data-team-action="pause"]');
      return button && !button.disabled;
    }, 'failed pause button re-enabled');
    assert.equal($('#team-goals [data-team-goal="goal-review"]').dataset.teamStatus, 'reviewing');
    failTeamId = null;

    // Pause freezes new chief actions; the copy says in-flight work still needs separate checking.
    teamBefore = requests.filter(entry => entry.path === '/api/profile/team').length;
    $('#team-goals [data-team-goal="goal-review"] [data-team-action="pause"]').click();
    await until(() => requests.filter(entry => entry.path === '/api/profile/team').length > teamBefore, 'pause request');
    let teamRequests = requests.filter(entry => entry.path === '/api/profile/team');
    assert.deepEqual(teamRequests[teamRequests.length-1].body, {id:'goal-review', action:'pause'});
    await until(() => {
      const card = $('#team-goals [data-team-goal="goal-review"]');
      return card && card.dataset.teamStatus === 'paused';
    }, 'paused card after refresh');
    let pausedCard = $('#team-goals [data-team-goal="goal-review"]');
    assert.ok(pausedCard.textContent.includes('已暂停'));
    assert.ok(pausedCard.querySelector('[data-team-action="resume"]'));
    assert.equal(pausedCard.querySelector('[data-team-action="pause"]'), null);
    assert.ok($('#team-notice').textContent.includes('新动作已冻结'));
    assert.ok($('#team-notice').textContent.includes('在途执行'));
    assert.ok($('#team-notice').textContent.includes('另行核对'));
    assert.ok($('#message').textContent.includes('已请求暂停'));

    // Resume asks the chief to re-check state, permissions and prior artifacts.
    await until(() => {
      const button = $('#team-goals [data-team-goal="goal-review"] [data-team-action="resume"]');
      return button && !button.disabled;
    }, 'resume control enabled after pause settles');
    teamBefore = requests.filter(entry => entry.path === '/api/profile/team').length;
    pausedCard = $('#team-goals [data-team-goal="goal-review"]');
    pausedCard.querySelector('[data-team-action="resume"]').click();
    await until(() => requests.filter(entry => entry.path === '/api/profile/team').length > teamBefore, 'resume request');
    teamRequests = requests.filter(entry => entry.path === '/api/profile/team');
    assert.deepEqual(teamRequests[teamRequests.length-1].body, {id:'goal-review', action:'resume'});
    await until(() => {
      const card = $('#team-goals [data-team-goal="goal-review"]');
      return card && card.dataset.teamStatus === 'reviewing';
    }, 'resumed card after refresh');
    assert.ok($('#team-goals [data-team-goal="goal-review"]').textContent.includes('验收中'));
    assert.ok($('#team-goals [data-team-goal="goal-review"] [data-team-action="pause"]'));
    assert.ok($('#team-notice').textContent.includes('继续'));
    assert.ok($('#team-notice').textContent.includes('重新核对') || $('#team-notice').textContent.includes('核对'));

    // Active goal states poll on their own and redraw from the server snapshot.
    let beforePolls = explorationGets;
    await until(() => explorationGets > beforePolls, 'active team state should poll', 5000);
    const reviewGoal = team.goals.find(goal => goal.id === 'goal-review');
    reviewGoal.summary = '候选 B 的独立复验已通过，主脑正在写最终验收。';
    reviewGoal.tasks.push({id:'task-final', title:'写入最终复验结论', worker:'乙', attempt:1, issue:'PAP-120',
      status:'running', url:'http://127.0.0.1:3100/issues/PAP-120', reason:'', artifact:''});
    reviewGoal.updated += 60;
    await until(() => $('#team-goals').textContent.includes('候选 B 的独立复验已通过'),
      'poll should pick up server-side progress without a manual refresh', 5000);
    reviewGoal.status = 'done';
    reviewGoal.summary = '最终结论：候选 B 通过独立复验，误报率在允许范围内，建议采用；A 已拒收。';
    reviewGoal.updated += 60;
    await until(() => {
      const card = $('#team-goals [data-team-goal="goal-review"]');
      return card && card.dataset.teamStatus === 'done' && card.textContent.includes('最终结论：候选 B 通过独立复验');
    }, 'poll should pick up final conclusion', 5000);
    const finalCard = $('#team-goals [data-team-goal="goal-review"]');
    assert.ok(finalCard.textContent.includes('已完成'));
    assert.equal(finalCard.querySelector('[data-team-action]'), null);
    await sleep(300);
    const idlePolls = explorationGets;
    await sleep(1700);
    assert.equal(explorationGets, idlePolls, 'no rapid polling when no goal is active');

    // Submitting from the single chat entry still POSTs /api/profile/chat with the
    // original payload fields only; continuation and new-chat still work with team on.
    const chatMessage = '读一下我授权的项目材料，找出漏检的原因，可以在内置合成检索实验里试。';
    $('#instruction').value = chatMessage;
    $('#instruction').dispatchEvent(new win.Event('input', {bubbles:true}));
    $('#launch').click();
    await until(() => requests.some(entry => entry.path === '/api/profile/chat'), 'chat request');
    let chatRequests = requests.filter(entry => entry.path === '/api/profile/chat');
    const firstChat = chatRequests[0].body;
    assert.deepEqual(Object.keys(firstChat).sort(), ['learn','message','previous','request_id','send','target']);
    assert.equal(firstChat.message, chatMessage);
    assert.deepEqual(firstChat.target, target);
    assert.equal(firstChat.send, true);
    assert.equal(firstChat.learn, true);
    assert.equal(typeof firstChat.request_id, 'string');
    assert.ok(firstChat.request_id.length >= 8);
    assert.equal(firstChat.previous, null);
    await until(() => $('#team-goals [data-team-goal="goal-new-20"]'), 'new goal card after chat');
    assert.equal($$('#team-goals .team-card')[0].dataset.teamGoal, 'goal-new-20');
    assert.ok($$('#team-goals .team-card')[0].textContent.includes('规划中'));
    assert.equal($('#team-goals [data-team-goal="goal-new-20"] .team-empty-tasks').textContent, '还没有工作项记录。');
    let newestReport = $('#investigations .chat-report');
    assert.equal(newestReport.querySelector('.chat-reply .chat-role').textContent, '接单回执');
    await until(() => !$('#launch').disabled, 'send re-enabled after submit while goal is active');
    assert.equal($('#instruction').value, '', 'input clears after submit');

    // Continuing the same conversation sends previous; starting a new chat resets it.
    $('#instruction').value = '按刚才说的先查数据，别动模型。';
    $('#launch').click();
    await until(() => requests.filter(entry => entry.path === '/api/profile/chat').length >= 2, 'second chat request');
    chatRequests = requests.filter(entry => entry.path === '/api/profile/chat');
    assert.equal(chatRequests[1].body.previous, 20, 'same conversation continues with previous');
    assert.equal(chatRequests[1].body.learn, true);
    await until(() => $('#chat-context').textContent.includes('接续刚才的对话'), 'continuation context label');
    await until(() => !$('#new-chat').disabled, 'new-chat enabled after continuation is logged');
    $('#new-chat').click();
    await until(() => $('#chat-context').textContent.includes('新对话'), 'new chat context');
    assert.equal($('#new-chat').disabled, true);
    $('#instruction').value = '再开一个新话题：核对评测口径。';
    $('#launch').click();
    await until(() => requests.filter(entry => entry.path === '/api/profile/chat').length >= 3, 'third chat request');
    chatRequests = requests.filter(entry => entry.path === '/api/profile/chat');
    assert.equal(chatRequests[2].body.previous, null, 'new chat must not continue the old thread');
    await until(() => !$('#launch').disabled, 'third submit settles');

    // "This turn does not learn" only changes the existing learn flag; it is not
    // a dispatch switch and the hint says so.
    $('#no-learn').click();
    assert.ok($('#learn-hint').textContent.includes('不学习不等于不派单'));
    await sleep(30);
    $('#instruction').value = '这轮不学习，但按原目标继续核对数据；只查已授权目录。';
    $('#launch').click();
    await until(() => requests.filter(entry => entry.path === '/api/profile/chat').length >= 4, 'fourth chat request');
    chatRequests = requests.filter(entry => entry.path === '/api/profile/chat');
    const fourth = chatRequests[3].body;
    assert.deepEqual(Object.keys(fourth).sort(), ['learn','message','previous','request_id','send','target']);
    assert.equal(fourth.learn, false);
    assert.equal(fourth.send, true);
    assert.equal(fourth.previous, 22, 'the third conversation is still the active thread');
    assert.equal($('#no-learn').checked, false, 'no-learn resets after a successful submit');
    await until(() => $$('#team-goals .team-card').length >= 8, 'goal created despite no-learn');
    assert.ok($$('#team-goals .team-card').some(card => card.dataset.teamGoal === 'goal-new-23'));

    // No team configuration (or team.enabled false): complete legacy behaviour.
    await sleep(60);
    for(const entry of windows){
      try{entry.win.__abortFetches();}catch{}
      try{entry.win.__clearTimers();}catch{}
      try{entry.win.close();}catch{}
    }
    windows.length = 0;
    await sleep(100);
    team = undefined;
    runs = initialRuns();
    const legacy = await openWindow(base);
    windows.push(legacy);
    const l$ = legacy.$;
    await legacy.until(() => !l$('#launch').disabled && l$('#headline').textContent.includes('最近的工作'),
      'legacy explore default');
    assert.equal(l$('#team').hidden, true);
    assert.equal(l$('#mode-explore').getAttribute('aria-pressed'), 'true');
    assert.equal(l$('#mode-chat').textContent, '日常交流');
    assert.equal(l$('#explore-shortcut').hidden, true);
    assert.equal(l$('#team-chat-help').hidden, true);
    assert.equal(l$('#explore-help').hidden, false);
    assert.equal(legacy.win.document.body.classList.contains('team-enabled'), false);
    assert.ok(l$('#page-footer').textContent.includes('自主探索只读资料，不派发研发任务'));
    assert.ok(!l$('#page-footer').textContent.includes('Paperclip'));
    assert.ok(!l$('#learn-hint').textContent.includes('不学习不等于不派单'));
    assert.equal(l$('#mode-chat').textContent, '日常交流');
    l$('#mode-chat').click();
    await legacy.until(() => l$('#mode-chat').classList.contains('active'), 'legacy chat mode');
    assert.equal(l$('#chat-help').hidden, false);
    assert.equal(l$('#team-chat-help').hidden, true);
    assert.ok(l$('#headline').textContent.includes('想聊点什么'));
    assert.ok(l$('#destination').textContent.includes('不读取目录'));
    assert.ok(!l$('#learn-hint').textContent.includes('不学习不等于不派单'));
    assert.equal(l$('#explore-shortcut').hidden, true);

    // team:{enabled:false} with leftovers is also treated as off: no cards, no team copy.
    const legacyPolls = explorationGets;
    team = {enabled:false, goals:[{id:'hidden', run:999, goal:'不应显示', status:'running', summary:'不应显示',
      updated:1766070000, decisions:[], tasks:[]}]};
    legacy.win.document.dispatchEvent(new legacy.win.Event('profile-refresh'));
    await legacy.until(() => explorationGets > legacyPolls, 'legacy refresh with disabled team');
    await sleep(80);
    assert.equal(l$('#team').hidden, true);
    assert.equal(legacy.$('#team-goals').textContent, '');
    assert.equal(legacy.$('#mode-chat').textContent, '日常交流');
    assert.ok(!legacy.$('#destination').textContent.includes('Paperclip'));

    for(const entry of windows){
      assert.equal(entry.errors.length, 0, 'jsdom errors: ' + entry.errors.map(error => error.message).join(' | '));
    }
    console.log('PASS unified chief team UI: default chat, task cards, receipt, pause/resume, polling, chat payload, legacy');
  }finally{
    await sleep(80);
    for(const entry of windows){
      try{entry.win.__abortFetches();}catch{}
      await sleep(30);
      try{entry.win.__clearTimers();}catch{}
      try{entry.win.close();}catch{}
    }
    server.closeAllConnections?.();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
