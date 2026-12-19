"""Provision an isolated project. Approval stays with the Paperclip board."""
import argparse
import json
from pathlib import Path
import sys

from .board import api
from .state import require
from . import profile

ROLES={'experiment':'实验','analysis':'分析','audit':'独立核验'}
PROJECT='统一主脑 · 独立验证'
ROOT=Path(__file__).resolve().parents[1]


def save(path,data):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    temp.replace(path)


def provision(home,request=False):
    home=home.resolve()
    cfg=json.loads((home/'director.json').read_text('utf8'))
    base='/companies/'+cfg['company']
    file=home/'team.json'
    staging=home/'team-hiring.json'
    spool=home/'team-work'
    spool.mkdir(exist_ok=True)
    state=json.loads(staging.read_text('utf8')) if staging.exists() else dict(company=cfg['company'],workers={})
    require(state['company']==cfg['company'],'组织已变化')
    if 'project' not in state:
        require(request,'请先发起配置申请')
        project=api(base+'/projects',dict(name=PROJECT,status='in_progress',description='仅受限文字研判和合成检索实验',
                                            idempotencyKey='unified-director-project-v1'))
        require(project['id']!=cfg['project'] and project['name']==PROJECT,'项目隔离失败')
        state['project']=project['id']
        save(staging,state)
    ready=True
    for key,label in ROLES.items():
        name='统一主脑 · '+label
        args=['-B','-X','utf8','-m','director.team_worker',str(spool),key]
        if key not in state['workers']:
            require(request,'缺少成员申请')
            matches=[a for a in api(base+'/agents') if a['name']==name]
            require(not matches,'存在同名成员，请核查原始申请')
            result=api(base+'/agent-hires',dict(name=name,role='researcher',title=label,adapterType='process',
                reportsTo=cfg['chief'],capabilities='仅执行统一主脑独立项目内已绑定的'+label+'任务',
                adapterConfig=dict(command=sys.executable,args=args,cwd=str(ROOT),timeoutSec=180,graceSec=5),
                runtimeConfig=dict(heartbeat=dict(enabled=False,wakeOnAssignment=True,maxConcurrentRuns=1))))
            state['workers'][key]=dict(id=result['agent']['id'],approval=(result.get('approval') or {}).get('id'),
                                       label=label,model=profile.provider()[1])
            save(staging,state)
        info=state['workers'][key]
        a=api('/agents/'+info['id'])
        print(key,a['status'],a['adapterType'],flush=True)
        require(a['companyId']==cfg['company'] and a['name']==name and a['adapterType']=='process' and
                a['adapterConfig']['command']==sys.executable and a['adapterConfig']['args']==args
                and a['adapterConfig']['cwd']==str(ROOT),'成员配置不一致')
        ready &= a['status'] in ('idle','running')
    if not ready:
        print('等待 Paperclip 董事会审批。审批后不带 --request 重新执行本命令。')
        return
    config=dict(state,prefix=cfg['prefix'],enabled=True,max_tasks=10,route=list(profile.provider()))
    if file.exists():
        require(json.loads(file.read_text('utf8'))==config,'保留已有 team.json，请核对差异')
    else:
        save(file,config)
    save(spool/'binding.json',config)
    print('已绑定独立项目，重启工作台生效。')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('home',type=Path)
    parser.add_argument('--request',action='store_true')
    options=parser.parse_args()
    provision(options.home,options.request)
