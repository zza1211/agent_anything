"""Paperclip process adapter. No model-supplied commands, paths or credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

from . import board, chief_runtime, indexer, profile
from .state import encode, require


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def write_json(path,value):
    tmp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(encode(value),encoding='utf8')
    tmp.replace(path)


def read_json(path):
    return json.loads(path.read_text('utf8'))


def uid(value):
    require(isinstance(value,str) and re.fullmatch('[0-9a-f-]{36}',value),'invalid ID')
    return value


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def agent_api(run,token):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),LocalOnly())
    def call(path,data=None,method=None):
        headers={'Content-Type':'application/json','X-Paperclip-Run-Id':run}
        if token:
            headers['Authorization']='Bearer '+token
        req=urllib.request.Request(board.SITE+'/api'+path,headers=headers,method=method,
                                   data=encode(data).encode() if data is not None else None)
        with opener.open(req,timeout=15) as res:
            return json.load(res)
    return call


def run_worker(spool,key):
    run=uid(os.environ['PAPERCLIP_RUN_ID'])
    agent=uid(os.environ['PAPERCLIP_AGENT_ID'])
    cfg=read_json(spool/'binding.json')
    member=cfg['workers'][key]
    require(agent==member['id'] and os.environ['PAPERCLIP_COMPANY_ID']==cfg['company'],'identity')
    # The process adapter supplies a run ID, not necessarily a task ID.
    receipt=board.api('/heartbeat-runs/'+run)
    ctx=receipt.get('contextSnapshot') or {}
    require(receipt['agentId']==agent and receipt['companyId']==cfg['company'] and
            receipt['status']=='running','inactive run')
    issue_id=ctx.get('issueId') or ctx.get('taskId') or receipt.get('issueId')
    if not issue_id:
        print('No assigned issue for this wake')
        return
    folder=spool/uid(issue_id)
    if not (folder/'request.json').is_file():
        print('No matching Director assignment')
        return
    request=read_json(folder/'request.json')
    task=request['task']
    require(request['agent']==agent and request['issue']==issue_id and task['worker']==key,'binding')
    path='/issues/'+issue_id
    token=os.environ.get('PAPERCLIP_API_KEY')
    require(token,'missing run token')
    call=agent_api(run,token)
    def check():
        i=call(path)
        require(i['companyId']==cfg['company'] and i['projectId']==cfg['project'] and
                i['assigneeAgentId']==agent and i['status'] in ('todo','in_progress') and
                i.get('executionRunId') in (None,run) and i.get('checkoutRunId') in (None,run)
                and request['marker'] in (i.get('description') or ''),'ownership')
        return i
    issue=check()
    if issue.get('checkoutRunId')!=run:
        call(path+'/checkout',dict(agentId=agent,expectedStatuses=[issue['status']]))
    check()
    # Never re-execute an expensive model call after an uncertain exit.
    with (folder/'claim.json').open('x',encoding='utf8') as f:
        f.write(encode(dict(run=run,agent=agent,start=time.time(),request=digest(request))))
    from .team_evidence import produce
    route=list(profile.provider())
    require(route[0]==cfg['route'][0],'provider mismatch')
    if route[1]!=member['model']:
        if not os.getenv('PROFILE_BASE_URL'):
            os.environ['PROFILE_API_KEY']=profile.provider_key()
            os.environ['PROFILE_BASE_URL']=route[0]
        os.environ['PROFILE_MODEL']=member['model']
        route=list(profile.provider())
    usage=[]
    def complete(system,prompt):
        require(not indexer.SECRET.search(prompt),'unsafe input')
        messages=[dict(role='system',content=system),dict(role='user',content=prompt)]
        result=chief_runtime.complete(route,messages,[])
        usage.append(result['usage'])
        return result['message']['content']
    from . import project_work
    if task['kind'] in project_work.ROLES:
        artifact=project_work.produce(spool,task,route,usage,
                                     lambda data:write_json(folder/'progress.json',data))
    else:
        artifact=produce(task,complete)
    require(usage and not indexer.SECRET.search(encode(artifact)),'invalid output')
    result=dict(run=run,agent=agent,issue=issue_id,request=digest(request),model=route[1],
                usage=usage,artifact=artifact,finished=time.time())
    check()
    write_json(folder/'result.json',result)
    marker='director-result '+digest(result)
    call(path,dict(status='done',comment=artifact['report'][:1800]+'\n\n'+marker),'PATCH')
    print(marker)


if __name__=='__main__':
    try:
        run_worker(Path(sys.argv[1]),sys.argv[2])
    except Exception as exc:
        error=(str(exc)[:90] if type(exc) is ValueError else type(exc).__name__)
        if isinstance(exc,urllib.error.HTTPError):
            error+=' '+str(exc.code)
        print('Worker failed:',error,file=sys.stderr)
        sys.exit(1)
