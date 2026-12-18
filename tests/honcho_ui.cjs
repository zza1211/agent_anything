// Offline UI contract test for the open Honcho learning panel.
// Run from the repository root with Node 22+ and jsdom installed:
//   NODE_PATH=<path-to-jsdom-node_modules> node tests/honcho_ui.cjs
const {JSDOM, VirtualConsole} = require('jsdom');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const {strict:assert} = require('node:assert');

const web = path.join(__dirname, '..', 'director', 'web');
const mime = {'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const requests = [];
let failCorrect = false;
const correctError = '纠正没有保存，请稍后重试。';

function initialLearning(){
  return {
    enabled:true, engine:'honcho', pending:3, cleanup:2,
    error:'网关超时，后台会重试。', reflecting:false,
    endpoint:'http://127.0.0.1:58163', last_sync:1766060000,
    items:[
      {id:1,kind:'工作偏好',label:'汇报先给结论，再列依据',scope:'日常交流与目录探索',
        status:'active',count:3,updated:1766060000,examples:[
          {source:'日常交流 #21',quote:'以后先给结论，再列依据。',updated:1766060000},
          {source:'探索委托 #8',quote:'先说结论。',updated:1766050000}]},
      {id:2,kind:'判断倾向',label:'评审方案时更看重可撤回性',scope:'目录组合 · alpha / beta',
        status:'candidate',count:2,updated:1766055000,examples:[
          {source:'探索委托 #12',quote:'我希望结果能从下游训练集撤回。',updated:1766055000}]},
      {id:3,kind:'工作方式',label:'喜欢在夜间批量处理任务',scope:'研发目标 · study',
        status:'uncertain',count:1,updated:1766050000,examples:[
          {source:'研发目标 #4',quote:'也许晚上跑更合适，但还不确定。',updated:1766050000}]},
      {id:4,kind:'沟通偏好',label:'不必先征求意见',scope:'日常交流',
        status:'dismissed',count:1,updated:1766040000,examples:[
          {source:'日常交流 #3',quote:'以后不用问我。',updated:1766040000}]}
    ]
  };
}

const learning = initialLearning();
const overview = {sources:[], cards:[], kinds:[], recent:[], links:[], highlights:[], focus:'', work:false};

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

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  if(req.method === 'GET'){
    if(url.pathname === '/') return staticFile(res, 'welcome.html');
    if(['/welcome.css','/welcome.js','/explore.js'].includes(url.pathname)) return staticFile(res, url.pathname.slice(1));
    if(url.pathname === '/api/profile') return json(res, overview);
    if(url.pathname === '/api/profile/sources') return json(res, {sources:[]});
    if(url.pathname === '/api/profile/explorations') return json(res, {runs:[], memories:[], learning});
    res.writeHead(404);return res.end('not found');
  }
  if(req.method === 'POST' && url.pathname === '/api/profile/learning'){
    let raw = '';
    req.on('data', chunk => { raw += chunk; });
    req.on('end', () => {
      let body;
      try{body = JSON.parse(raw);}catch{return json(res, {error:'请求不是有效 JSON'}, 400);}
      requests.push({path:url.pathname, body});
      if(body.action === 'correct' && failCorrect) return json(res, {error:correctError}, 400);
      if(Object.prototype.hasOwnProperty.call(body, 'enabled')) learning.enabled = body.enabled === true;
      if(body.action === 'dismiss' || body.action === 'restore'){
        const item = learning.items.find(entry => entry.id === body.id);
        if(!item) return json(res, {error:'这条观察已不存在'}, 400);
        item.status = body.action === 'dismiss' ? 'dismissed' : 'active';
      }
      if(body.action === 'correct'){
        const item = learning.items.find(entry => entry.id === body.id);
        if(!item) return json(res, {error:'这条观察已不存在'}, 400);
        item.status = 'uncertain';
        item.label = '按原话核对：' + body.body;
        item.updated = 1766065000;
        item.examples = [{source:'本人纠正', quote:body.body, updated:1766065000}, ...item.examples].slice(0,3);
      }
      if(body.action === 'reflect'){
        learning.reflecting = true;
        learning.pending = Math.max(0, learning.pending - 1);
      }
      json(res, {ok:true});
    });
    return;
  }
  res.writeHead(404);res.end('not found');
});

(async () => {
  let win, dom;
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = 'http://127.0.0.1:' + server.address().port;
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => console.error('jsdom:', error.message));
  try{
    dom = await JSDOM.fromURL(base + '/', {
      resources:'usable', runScripts:'dangerously', virtualConsole,
      beforeParse(w){
        const timers = new Set(), controllers = new Set();
        const nativeSetTimeout = w.setTimeout.bind(w), nativeClearTimeout = w.clearTimeout.bind(w);
        w.setTimeout = (fn, ms, ...args) => {
          const id = nativeSetTimeout(() => { timers.delete(id); if(typeof fn === 'function') fn(...args); }, ms);
          timers.add(id);
          return id;
        };
        w.clearTimeout = id => { timers.delete(id); return nativeClearTimeout(id); };
        w.__abortFetches = () => { for(const controller of controllers) controller.abort(); controllers.clear(); };
        w.__clearTimers = () => { for(const id of timers) nativeClearTimeout(id); timers.clear(); };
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
    win = dom.window;
    const $ = selector => win.document.querySelector(selector);
    const $$ = selector => [...win.document.querySelectorAll(selector)];
    async function until(fn, label){
      for(let i = 0; i < 500; i++){
        try{if(fn()) return;}catch{}
        await sleep(20);
      }
      throw Error('timed out: ' + label + ' | message=' + $('#message').textContent + ' | error=' + $('#error').textContent);
    }
    const listed = () => $$('#learning-list .learning-item').length === 4;
    await until(listed, 'learning items');
    await until(() => !$('#learning-status').hidden, 'learning status');

    // New fields are visible: engine, queue, remote cleanup, error, endpoint and last sync.
    const status = $('#learning-status').textContent;
    for(const part of ['Honcho', '待处理 3 条', '待远端清理 2 项', '服务地址 http://127.0.0.1:58163', '上次同步']){
      assert.ok(status.includes(part), 'status should include ' + part + ', got ' + status);
    }
    assert.equal($('#learning-error').hidden, false);
    assert.ok($('#learning-error').textContent.includes('网关超时'));
    const note = $('#learning-note').textContent;
    for(const part of ['跨服务', '默认只同步新授权内容', '不会补传旧记录', '不是事实', '费用', '权限', '无需手动操作',
      '停用', '远端清理']){
      assert.ok(note.includes(part), 'learning note should include ' + part + ', got ' + note);
    }
    const sectionText = $('#learning').textContent;
    assert.ok(!/16\s*类|90\s*天|两次/.test(sectionText), 'legacy fixed-window claims should be gone');
    assert.ok($$('#learning .learning-caveat').length === 2, 'candidate and uncertain need caveats');
    assert.ok($('.learning-item.is-uncertain').textContent.includes('存疑（待核实）'));
    assert.ok($('.learning-item.is-uncertain').textContent.includes('不作为事实'));
    assert.ok($('.learning-item.is-candidate').textContent.includes('候选线索（未确认）'));
    assert.ok($('.learning-item.is-candidate').textContent.includes('不作为事实'));
    assert.equal($$('#learning .learning-sources').length, 4, 'each item should show its source summary');
    assert.ok($('.learning-sources').textContent.includes('日常交流 #21'));
    assert.ok($('.learning-quote').textContent.includes('先给结论'));
    assert.equal($$('[data-learning-action=correct]').length, 4, 'every item needs a correction action');

    // Immediate reflection is optional, calls the bare reflect action, and disables while the backend reflects.
    const reflect = $('#learning-reflect');
    assert.equal(reflect.hidden, false);
    assert.equal(reflect.disabled, false);
    assert.ok(reflect.title.includes('无需手动操作'));
    reflect.click();
    await until(() => requests.some(entry => entry.body.action === 'reflect'), 'reflect request');
    const reflectRequest = requests.find(entry => entry.body.action === 'reflect');
    assert.deepEqual(reflectRequest.body, {action:'reflect'});
    await until(() => $('#learning-status').textContent.includes('后台正在反思'), 'reflecting status');
    assert.equal($('#learning-reflect').disabled, true);
    learning.reflecting = false;
    learning.pending = 0;
    learning.error = '';
    learning.last_sync = 1766069999;
    win.document.dispatchEvent(new win.Event('profile-refresh'));
    await until(() => $('#learning-status').textContent.includes('待处理 0 条') &&
      $('#learning-status').textContent.includes('后台空闲') && $('#learning-error').hidden, 'background settled');
    assert.equal($('#learning-reflect').disabled, false);
    assert.ok($('#learning-status').textContent.includes('上次同步'));

    // Natural-language correction reuses the dialog and error handling, and posts the owner's words unchanged.
    $('[data-learning-action=correct][data-id="3"]').click();
    await until(() => $('#modal').open, 'correction dialog');
    assert.ok($('#title').textContent.includes('纠正'));
    assert.ok($('#panel').textContent.includes('研发目标 · study'));
    $('#panel button.primary').click();
    await until(() => $('#error').textContent.includes('请先写下你的纠正'), 'empty correction validation');
    assert.equal($('#modal').open, true);
    assert.equal(requests.filter(entry => entry.body.action === 'correct').length, 0);
    const words = '不是这样。我其实是先在白天确认，再交给同事复核。';
    $('#panel textarea').value = words;
    $('#panel button.primary').click();
    await until(() => requests.some(entry => entry.body.action === 'correct'), 'correct request');
    const correction = requests.find(entry => entry.body.action === 'correct');
    assert.deepEqual(correction.body, {id:3, action:'correct', body:words});
    await until(() => !$('#modal').open, 'correction dialog closes');
    await until(() => $('#learning-list').textContent.includes('按原话核对：' + words), 'corrected item refreshes');
    assert.ok($$('[data-learning-id="3"] .learning-quote').some(node => node.textContent.includes(words)));

    // Server-side correction errors stay in the existing modal with the answer intact.
    failCorrect = true;
    $('[data-learning-action=correct][data-id="1"]').click();
    await until(() => $('#modal').open && $('#panel textarea'), 'second correction dialog');
    $('#panel textarea').value = '先给背景，再给结论也可以。';
    $('#panel button.primary').click();
    await until(() => $('#error').textContent.includes(correctError), 'correction error shown');
    assert.equal($('#modal').open, true);
    assert.equal($('#panel textarea').value, '先给背景，再给结论也可以。');
    assert.equal($('#panel button.primary').disabled, false);
    failCorrect = false;
    $('#close').click();
    await until(() => !$('#modal').open, 'error dialog closes');

    // Dismiss / restore and the master switch still work.
    $('[data-learning-action=dismiss][data-id="1"]').click();
    await until(() => requests.some(entry => entry.body.action === 'dismiss' && entry.body.id === 1), 'dismiss request');
    await until(() => $('[data-learning-id="1"]').classList.contains('is-dismissed'), 'dismissed rendering');
    $('[data-learning-action=restore][data-id="1"]').click();
    await until(() => requests.some(entry => entry.body.action === 'restore' && entry.body.id === 1), 'restore request');
    await until(() => $('[data-learning-id="1"]').classList.contains('is-active'), 'restored rendering');
    $('#learning-toggle').click();
    await until(() => requests.some(entry => entry.body.enabled === false), 'pause learning request');
    await until(() => $('#learning-summary').textContent.includes('已关闭'), 'paused summary');
    assert.ok($('#learning-note').textContent.includes('停用'));
    assert.ok($('#learning-note').textContent.includes('不等于删除'));
    assert.equal($('#learning-reflect').hidden, true);
    assert.ok($('[data-learning-id="1"] .learning-state').textContent.includes('已暂停'));
    await until(() => !$('#learning-toggle').disabled, 'toggle re-enabled');
    $('#learning-toggle').click();
    await until(() => requests.some(entry => entry.body.enabled === true), 'resume learning request');
    await until(() => $('#learning-summary').textContent.includes('已开启'), 'resumed summary');

    // Offline engine never claims that new content is accumulating.
    learning.engine = 'offline';
    learning.enabled = true;
    learning.pending = 0;
    learning.cleanup = 0;
    learning.error = '';
    learning.reflecting = false;
    learning.endpoint = '';
    learning.last_sync = null;
    win.document.dispatchEvent(new win.Event('profile-refresh'));
    await until(() => $('#learning-status').textContent.includes('离线'), 'offline status');
    await until(() => $('#learning-note').textContent.includes('不会同步'), 'offline note');
    assert.ok($('#learning-note').textContent.includes('不会积累'));
    assert.ok(!/在后台形成|会同步到/.test($('#learning-note').textContent));
    assert.equal($('#learning-reflect').hidden, true);
    assert.ok($('#learning-note').textContent.includes('纠正'));

    // Old responses without engine stay compatible: no new-only controls, existing actions still work.
    delete learning.engine;
    delete learning.pending;
    delete learning.cleanup;
    delete learning.error;
    delete learning.reflecting;
    delete learning.endpoint;
    delete learning.last_sync;
    learning.enabled = true;
    win.document.dispatchEvent(new win.Event('profile-refresh'));
    await until(() => $('#learning-status').hidden, 'legacy status hidden');
    assert.equal($('#learning-reflect').hidden, true);
    assert.equal($('#learning-details').hidden, true);
    assert.equal($$('[data-learning-action=correct]').length, 0);
    assert.equal($$('[data-learning-action=dismiss]').length >= 1, true);
    await until(() => $$('#learning-list .learning-quote').some(node => node.textContent.includes('先给结论')), 'legacy evidence');
    $('#learning-toggle').click();
    await until(() => requests.filter(entry => entry.body.enabled === false).length >= 2, 'legacy toggle request');
    await until(() => $('#learning-summary').textContent.includes('已关闭'), 'legacy paused summary');
    await until(() => $('#message').textContent.includes('已停用持续学习'), 'legacy pause notice');
    await sleep(80);
    assert.ok(!/16\s*类|90\s*天|两次/.test($('#learning').textContent));

    // The work workspace also carries the new cross-service / permission / fee explanation.
    const indexHtml = fs.readFileSync(path.join(web, 'index.html'), 'utf8');
    for(const part of ['Honcho', '跨服务', '新授权', '费用', '权限', '停用', '远端清理', '日常交流', '目录探索', '工作目标']){
      assert.ok(indexHtml.includes(part), 'index.html should mention ' + part);
    }
    console.log('PASS honcho learning UI: status, sources, caveats, correction, reflect, offline and legacy');
  }finally{
    await sleep(80);
    if(win){
      try{win.__abortFetches();}catch{}
      await sleep(50);
      try{win.__clearTimers();}catch{}
      win.close();
    }
    server.closeAllConnections?.();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
