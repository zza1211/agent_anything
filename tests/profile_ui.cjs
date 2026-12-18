// Run from the repository root with Node 22+ and jsdom installed.
const {JSDOM} = require('jsdom');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {strict:assert} = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(),'profile-ui-'));
const root = path.join(dir,'docs');
fs.mkdirSync(root);
const plan = path.join(root,'plan.md');
fs.writeFileSync(plan,'验证目标 #plan <img src=x onerror=alert(1)>');
const server=spawn(process.env.PYTHON || 'python',['-B','-X','utf8','-c',`
import json,sys,os
from pathlib import Path
from director.__main__ import create
import director.profile as profile
from director import chief_runtime,learning
os.environ['HONCHO_BASE_URL']='http://127.0.0.1:1'
observe=learning.observe
def simulate_review(db,run,**kwargs):
    observe(db,run,**kwargs)
    if run.get('kind')=='chat' and '结论' in run['question']:
        event=db.execute("SELECT * FROM h_events WHERE investigation=?",(run['id'],)).fetchone()
        learning.publish(db,event['space'],'先给结论',[event['uid']],'active','fixture')
learning.observe=simulate_review
os.environ.update(PROFILE_BASE_URL='http://127.0.0.1:1/v1',PROFILE_MODEL='ui-fixture',PROFILE_LOCAL_ONLY='0')
def fake(payload,*args,**kwargs):
    request=json.loads(payload)
    d=json.loads(payload)['excerpts'][0]
    return json.dumps(dict(cards=[dict(kind='工作方向',body='在验证方案',refs=[d['id']])]))
profile.call_model=fake
def assistant(route,messages,tools):
    prompt=json.loads(messages[1]['content'])
    if 'message' in prompt:
        assert not tools
        reply='参考了习惯' if prompt['habits'] else '正在讨论方案'
        return dict(message=dict(content=json.dumps(dict(reply=reply)),tool_calls=[]),usage={'total_tokens':100})
    if not any(m['role']=='tool' for m in messages):
        call=dict(id='ui_call',type='function',function=dict(name='doc_search',arguments=json.dumps({'query':'新版本'})))
        return dict(message=dict(content='',tool_calls=[call]),usage={'total_tokens':100})
    ref=json.loads(messages[-1]['content'])['excerpts'][0]['id']
    answer=prompt['dialogue'][-1]['answer'] if prompt['dialogue'] else None
    body='本人负责'+answer.removeprefix('我负责') if answer else '发现新版本'
    ask=None if answer else dict(question='你负责复核吗？',refs=[ref])
    content=json.dumps(dict(cards=[dict(kind='关键判断',body=body,refs=[ref])],ask=ask),ensure_ascii=False)
    return dict(message=dict(content=content,tool_calls=[]),usage={'total_tokens':150})
chief_runtime.complete=assistant
with create(Path(sys.argv[1]),0,True) as http:
    print("http://127.0.0.1:"+str(http.server_port),flush=True)
    http.serve_forever()
`,path.join(dir,'runtime')],{stdio:['ignore','pipe','inherit']});
(async()=>{
  let win;
  try{
    const base=(await once(server.stdout,'data'))[0].toString().trim();
    const dom=await JSDOM.fromURL(base+'/',{resources:'usable',runScripts:'dangerously',beforeParse(w){
      w.fetch=(url,opts)=>fetch(new URL(url,base),opts);
      w.scrollTo=()=>{};
      const proto=w.HTMLDialogElement.prototype;
      if(!proto.showModal)proto.showModal=function(){this.open=true};
      if(!proto.close)proto.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'))};
    }});
    win=dom.window;
    const $=s=>win.document.querySelector(s);
    const click=t=>{
      const b=[...win.document.querySelectorAll('button')].find(e=>e.textContent===t);
      assert.ok(b,'missing button '+t);
      b.click();
    };
    async function until(fn){
      for(let i=0;i<300;i++){
        if(fn())return;
        await new Promise(r=>setTimeout(r,50));
      }
      throw Error(String(fn)+' timed out. '+$('#message').textContent+' '+$('#error').textContent);
    }
    await until(()=>$('#questions button'));
    $('[data-note]').click();
    $('#panel textarea').value='本人负责方案取舍';
    click('确认并记住');
    await until(()=>$('#records').textContent.includes('本人负责'));
    $('[data-add]').click();
    $('#panel [name=path]').value=root;
    click('预览范围');
    await until(()=>$('#panel pre'));
    assert.ok($('#panel pre').textContent.includes('plan.md'));
    click('确认读取');
    await until(()=>$('#results input'));
    assert.equal($('#results img'),null);
    $('#results input').click();
    $('#prepare').click();
    await until(()=>$('#panel pre'));
    assert.ok(!$('#panel pre').textContent.includes('本人负责'));
    click('确认发送本次内容');
    await until(()=>$('#records').textContent.includes('在验证方案'));
    click('核对并确认');
    $('#panel textarea').value='改为对照实验';
    click('确认并保存');
    await until(()=>$('#records').textContent.includes('改为对照实验'));
    fs.writeFileSync(plan,'新版本');
    click('更新');
    await until(()=>$('#records').textContent.includes('依据已变化'));
    $('#sources .danger').click();
    click('确认移除');
    await until(()=>!$('#sources .box'));
    assert.ok(!$('#records').textContent.includes('改为对照实验'));
    assert.ok($('#records').textContent.includes('本人负责'));
    await until(()=>!$('#launch').disabled);
    $('#instruction').value='去看看 "'+root+'"，最近在推进什么？不读 Git。';
    $('#launch').click();
    await until(()=>$('#investigations textarea'));
    assert.ok($('#investigations').textContent.includes('你负责复核吗'));
    $('#investigations textarea').value='我负责设计';
    click('回复并继续');
    await until(()=>$('#investigations').textContent.includes('本人负责设计'));
    await until(()=>$('#records').textContent.includes('本人负责设计'));
    assert.ok($('#investigations').textContent.includes('4 次模型调用'));
    await until(()=>$('#investigations textarea[data-mode=correction]'));
    const scope=$('#investigations .correction select');
    assert.equal(scope.value,'');
    scope.selectedIndex=1;
    scope.dispatchEvent(new win.Event('change',{bubbles:true}));
    assert.ok($('#investigations .correction').textContent.includes('整条回答'));
    $('#investigations textarea[data-mode=correction]').value='我负责复核';
    click('提交纠正');
    await until(()=>$('#records').textContent.includes('本人负责复核'));
    assert.equal(win.document.querySelectorAll('#investigations .memory').length,2);
    assert.ok($('#investigations .memory').textContent.includes('跟随项目'));
    click('更正记忆');
    $('#panel textarea').value='本人只负责校准';
    click('保存记忆');
    await until(()=>$('#investigations .memory').textContent.includes('本人只负责校准'));
    assert.ok($('#investigations .memory').textContent.includes('跟随项目'));
    click('撤回');
    click('确认撤回');
    await until(()=>win.document.querySelectorAll('#investigations .memory').length===1);
    assert.ok($('#investigations').textContent.includes('依据已变'));
    console.log('PASS one-message inquiry, clarification and grounded report');
    $('#mode-chat').click();
    $('#instruction').value='以后请先给结论，再列依据。';
    $('#launch').click();
    await until(()=>$('#learning-list .is-active')&&$('#investigations').textContent.includes('正在讨论方案'));
    assert.ok($('#learning-list .learning-quote').textContent.includes('结论'));
    $('#new-chat').click();
    $('#instruction').value='请比较甲乙。';
    $('#launch').click();
    await until(()=>$('#investigations').textContent.includes('参考了习惯'));
    assert.ok($('#investigations .habit-chip'));
    $('[data-learning-action=dismiss]').click();
    await until(()=>$('#learning-list .is-dismissed'));
    $('[data-learning-action=restore]').click();
    await until(()=>$('#learning-list .is-active'));
    $('#learning-toggle').click();
    await until(()=>$('#learning-summary').textContent.includes('已关闭'));
    click('删除这段对话');
    click('确认删除对话');
    await until(()=>!$('#investigations').textContent.includes('参考了习惯'));
    assert.ok($('#investigations').textContent.includes('正在讨论方案'));
    console.log('PASS chat, new conversation, automatic recall, dismiss, restore and pause');
    console.log('PASS onboarding UI with isolated local server');
  }finally{
    if(win)win.close();
    if(server.exitCode===null){server.kill();await once(server,'exit')}
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:4,retryDelay:200});
  }
})().catch(e=>{console.error(e);process.exitCode=1});
