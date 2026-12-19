"""OpenCode SDK sidecar. The owner process alone has the provider credentials and evidence store."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from brain import model
from . import profile
from .state import encode, require

ROOT = Path(__file__).resolve().parent/'runtime'
SDK = 'opencode-v2'


def executable():
    local = ROOT/'node_modules/@oven/bun-windows-x64/bin/bun.exe'
    return str(local) if os.name == 'nt' and local.is_file() else shutil.which('bun')


def check_install():
    require(executable() and (ROOT/'node_modules/@opencode/sdk/package.json').is_file(),
            '请先在项目根目录运行 npm ci --prefix director/runtime --ignore-scripts 并检查 Bun。')


def status():
    try:
        check_install()
        profile.provider()
        profile.provider_key()
        return dict(runtime=SDK,ready=True,runtime_error='')
    except ValueError as exc:
        return dict(runtime=SDK,ready=False,runtime_error=str(exc))


def environment(work):
    keep = {'PATH','SYSTEMROOT','WINDIR','COMSPEC','SYSTEMDRIVE','PATHEXT','PROCESSOR_ARCHITECTURE',
            'NUMBER_OF_PROCESSORS','LANG','LC_ALL'}
    env = {k:v for k,v in os.environ.items() if k.upper() in keep}
    for name in ('HOME USERPROFILE APPDATA LOCALAPPDATA XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME '
                 'XDG_CACHE_HOME OPENCODE_HOME TEMP TMP TMPDIR').split():
        (work/name).mkdir()
        env[name] = str(work/name)
    return dict(env,DIRECTOR_PIPE='placeholder',OPENCODE_DISABLE_MODELS_FETCH='1')


class InvalidTool(ValueError):
    def __init__(self, usage):
        super().__init__('模型调用了未授权工具或工具格式不兼容。')
        self.usage = usage


def complete(route,messages,tools):
    """One model response. Do not follow redirects, forward provider errors or expose reasoning."""
    base,name = route
    require(list(profile.provider())==route,'模型配置已变化，请重新委托')
    key = profile.provider_key()
    project = any(t['name']=='list_project' for t in tools)
    payload = dict(model=name,messages=messages,stream=False,temperature=0,max_tokens=6000 if project else 2400)
    if tools:
        payload['tools'] = [dict(type='function',function=t) for t in tools]
    if base.rstrip('/')=='https://api.deepseek.com':
        payload['thinking'] = dict(type='disabled')
    headers = {'Content-Type':'application/json'}
    if key:
        headers['Authorization']='Bearer '+key
    request = urllib.request.Request(model._endpoint_url(base),encode(payload).encode(),headers)
    try:
        with model._build_opener().open(request,timeout=90) as reply:
            raw = reply.read(2_000_001)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code==402:
            raise ValueError('模型服务拒绝计费（HTTP 402），请检查账户余额或额度。未自动重试。') from None
        raise ValueError(f'模型请求失败（HTTP {exc.code}），请核对模型、密钥和工具调用支持。') from None
    except OSError:
        raise ValueError('无法连接模型或请求超时，请检查模型地址。') from None
    require(len(raw)<=2_000_000,'模型响应过大，已停止。')
    try:
        data = json.loads(raw)
        choice = data['choices'][0]
        msg = choice['message']
        calls = msg.get('tool_calls') or []
        content = msg.get('content') or ''
        usage = data.get('usage') or {}
        tokens = {k:int(usage.get(k) or 0) for k in ('prompt_tokens','completion_tokens','total_tokens')}
    except (ValueError,TypeError,AttributeError,IndexError,KeyError,OverflowError):
        raise ValueError('模型响应格式异常，需要支持 Chat Completions 和工具调用。') from None
    require(choice.get('finish_reason') not in ('length','content_filter'),'模型输出被截断，无法提交结论。')
    require(isinstance(calls,list) and isinstance(content,str) and (calls or content.strip()),'模型没有返回工具动作或结论。')
    for call in calls:
        if not (isinstance(call,dict) and isinstance(call.get('function'),dict) and
                call['function'].get('name') in {t['name'] for t in tools} and
                isinstance(call.get('id'),str) and isinstance(call['function'].get('arguments'),str)):
            raise InvalidTool(tokens)
    return dict(message=dict(content=content,tool_calls=calls),usage=tokens)


class LaunchError(ValueError):
    pass


def converse(handler,cancel,seconds=360):
    """Only retry startup. Never replay a tool or potentially billable model request."""
    check_install()
    dispatched = False

    def dispatch(req,work):
        nonlocal dispatched
        if req.get('op')!='init':
            dispatched = True
        return handler(req,work)

    end = time.monotonic()+seconds
    try:
        _session(dispatch,cancel,end)
    except LaunchError:
        if dispatched or cancel.is_set() or time.monotonic()>=end:
            raise
        _session(dispatch,cancel,end)


def _session(handler,cancel,end):
    """A watched pipe keeps directory access and provider routing in Python."""
    with tempfile.TemporaryDirectory(prefix='chief-') as temp:
        work = Path(temp)
        with subprocess.Popen([executable(),str(ROOT/'chief.mjs')],cwd=temp,env=environment(work),
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
            closed = threading.Event()

            def watch():
                while not closed.wait(.15):
                    if cancel.is_set() or time.monotonic()>=end:
                        if proc.poll() is None:
                            proc.kill()
                        return

            watcher = threading.Thread(target=watch,daemon=True)
            watcher.start()
            try:
                while True:
                    line = proc.stdout.readline(4_000_001)
                    if not line:
                        break
                    require(len(line)<=4_000_000,'主脑上下文过长，请缩小本次调查范围。')
                    require(not cancel.is_set(),'探索已停止')
                    request = json.loads(line)
                    value = handler(request,work)
                    proc.stdin.write((encode(dict(id=request['id'],value=value))+'\n').encode())
                    proc.stdin.flush()
                require(time.monotonic()<end,'本次探索超时，已停止。')
                if proc.wait()!=0:
                    raise LaunchError('OpenCode V2 启动或执行失败，请检查 Bun 和 SDK 安装。')
            except BrokenPipeError:
                raise LaunchError('OpenCode V2 进程异常退出。') from None
            finally:
                closed.set()
                watcher.join()
                if proc.poll() is None:
                    proc.kill()
