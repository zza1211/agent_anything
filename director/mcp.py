"""Stdio MCP server for a dedicated Paperclip/OpenCode team.

An existing pilot with a shared MCP server can route project assignments through
director.agent.assignment instead, preserving the original tools on other projects.
"""
import json
import os
from pathlib import Path
import sys
import urllib.request
import urllib.error
if not __package__:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from director.agent import assignment


def bind(home):
    company, agent, task, run, token = [os.environ.get('PAPERCLIP_'+name,'') for name in
                                       ('COMPANY_ID','AGENT_ID','TASK_ID','RUN_ID','API_KEY')]
    if not all([company,agent,task,run,token]):
        return None

    class LocalOnly(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly())
    def request(path,data=None,method=None):
        req = urllib.request.Request('http://127.0.0.1:3100/api'+path,
            data=None if data is None else json.dumps(data).encode(),method=method,
            headers={'Content-Type':'application/json','Authorization':'Bearer '+token,'X-Paperclip-Run-Id':run})
        try:
            with opener.open(req,timeout=20) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            raise ValueError('Paperclip HTTP '+str(exc.code)) from None
    return assignment(home,company,agent,task,run,request)


def handle(task,method,p):
    if method=='initialize':
        return dict(protocolVersion=p['protocolVersion'],capabilities=dict(tools={}),
                    serverInfo=dict(name='pilot',version='1.0'))
    if method=='tools/list':
        return dict(tools=task.tools if task else [])
    if method=='tools/call':
        try:
            if not task:
                raise ValueError('需要有效的 Paperclip 目标工单')
            data = task.call(p['name'],p.get('arguments',{}))
            return dict(content=[dict(type='text',text=json.dumps(data,ensure_ascii=False))])
        except Exception as exc:
            msg = str(exc)[:240] if type(exc) is ValueError else '工具执行失败，请核对工单和本机服务'
            return dict(isError=True,content=[dict(type='text',text=msg)])
    return {}


def main(home):
    task = bind(home)
    for line in sys.stdin.buffer:
        data = json.loads(line)
        if 'id' in data:
            reply = handle(task,data.get('method'),data.get('params',{}))
            print(json.dumps(dict(jsonrpc='2.0',id=data['id'],result=reply)),flush=True)


if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
