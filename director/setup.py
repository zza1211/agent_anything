"""Bind an existing owner-operated pilot, without changing agent permissions."""
import argparse
import json
from pathlib import Path

from .board import api
from .state import Journal, require

NAME = '个人主脑 · 技术探索'


def setup(home, researcher=None):
    site = json.loads((home/'pilot.json').read_text('utf8'))
    dest = home/'director.json'
    cfg = {k:site[k] for k in ('company','prefix','chief','worker')}
    if dest.exists():
        old = json.loads(dest.read_text('utf8'))
        require(all(old[k]==v for k,v in cfg.items()),'请检查绑定的 Paperclip 组织')
        cfg.update(old)
    if researcher:
        require(researcher not in (cfg['chief'],cfg['worker']),'角色必须独立')
        cfg['researcher'] = researcher
    cfg['models'] = {}
    for role in ('chief','worker','researcher'):
        if role in cfg:
            a = api('/agents/'+cfg[role])
            require(a['companyId']==cfg['company'] and a['adapterType']=='opencode_local'
                    and a['adapterConfig'].get('dangerouslySkipPermissions') is False
                    and a['status'] not in ('pending_approval','terminated','paused'),'请先检查成员与权限')
            cfg['models'][a['id']] = a['adapterConfig']['model']
    base = '/companies/'+cfg['company']
    if not cfg.get('project'):
        projects = [p for p in api(base+'/projects') if p['name']==NAME]
        require(len(projects)<=1,'存在同名项目')
        p = projects[0] if projects else api(base+'/projects',dict(name=NAME,status='in_progress',
            description='个人研发协作，限公开或合成材料。由主脑管理、独立核验。',idempotencyKey='director-pilot-v1'))
        cfg['project'] = p['id']
    temp = dest.with_suffix('.tmp')
    temp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf8')
    temp.replace(dest)
    Journal(home).init()
    print('Paperclip project',cfg['project'],'agents',len(cfg['models']))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('home',type=Path)
    parser.add_argument('--researcher')
    args = parser.parse_args()
    setup(args.home,args.researcher)
