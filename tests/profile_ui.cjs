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
os.environ.update(PROFILE_BASE_URL='http://127.0.0.1:1/v1',PROFILE_MODEL='ui-fixture',PROFILE_LOCAL_ONLY='0')
def fake(payload,*args):
    d=json.loads(payload)['excerpts'][0]
    return json.dumps(dict(cards=[dict(kind='工作方向',body='在验证方案',refs=[d['id']])]))
profile.call_model=fake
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
      for(let i=0;i<140;i++){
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
    console.log('PASS onboarding UI with isolated local server');
  }finally{
    if(win)win.close();
    if(server.exitCode===null){server.kill();await once(server,'exit')}
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:4,retryDelay:200});
  }
})().catch(e=>{console.error(e);process.exitCode=1});
