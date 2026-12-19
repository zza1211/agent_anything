"""Owner-side adapter for the dedicated, loopback-only Paperclip project."""
import time

from .board import api,SITE
from .state import require
from .team_worker import digest,read_json,uid,write_json
from .team_evidence import inspect_result


class Dispatch:
    def __init__(self,home,cfg,call=api):
        self.cfg=cfg
        self.call=call
        self.spool=home/'team-work'
        self.base='/companies/'+uid(cfg['company'])

    def draft(self,t):
        require(time.time()-t['created']<6*86400,'派工回执超出可安全重试时间，需先核对工单')
        issue=self.call(self.base+'/issues',dict(title=t['title']+' · '+t['key'][:10],
            projectId=self.cfg['project'],status='backlog',idempotencyKey='director-team-'+t['key'],
            description=t['instruction']+'\n\n任务绑定 '+t['key']))
        require(issue['status']=='backlog' and not issue.get('assigneeAgentId'),'草稿已被意外指派')
        self.check(t,issue)
        return dict(remote=uid(issue['id']),issue=issue['identifier'],status='draft',
                    url=SITE+'/'+self.cfg['prefix']+'/issues/'+issue['identifier'])

    def check(self,t,issue):
        require(issue['companyId']==self.cfg['company'] and issue['projectId']==self.cfg['project']
                and t['key'] in (issue.get('description') or '') and not issue.get('parentId')
                and (not t.get('remote') or issue['id']==t['remote']),'工单范围或版本已变更')

    def envelope(self,t):
        info=self.cfg['workers'][t['worker']]
        return dict(agent=info['id'],issue=t['remote'],marker=t['key'],
                    task={k:t[k] for k in ('worker','title','instruction','params','min_hits','kind')})

    def assign(self,t):
        path='/issues/'+uid(t['remote'])
        issue=self.call(path)
        self.check(t,issue)
        req=self.envelope(t)
        if issue['status']=='backlog' and not issue.get('assigneeAgentId'):
            folder=self.spool/t['remote']
            folder.mkdir(exist_ok=True)
            write_json(folder/'request.json',req)
            issue=self.call(path,dict(status='todo',assigneeAgentId=req['agent']),'PATCH')
        self.check(t,issue)
        require(issue['assigneeAgentId']==req['agent'],'指派未生效或被改派')
        return dict(status='running',assigned=time.time())

    def collect(self,t):
        issue_id=uid(t['remote'])
        path='/issues/'+issue_id
        issue=self.call(path)
        self.check(t,issue)
        req=self.envelope(t)
        require(issue['assigneeAgentId']==req['agent'],'工单改派，不能采用原回执')
        folder=self.spool/issue_id
        if (t.get('params',{}).get('snapshot') and issue['status'] in ('in_progress','todo','blocked')
                and (folder/'claim.json').is_file() and not (folder/'result.json').exists()):
            claim=read_json(folder/'claim.json')
            run=self.call('/heartbeat-runs/'+uid(claim['run']))
            ctx=run.get('contextSnapshot') or {}
            require(claim['request']==digest(req) and claim['agent']==req['agent']==run['agentId']
                    and run['companyId']==self.cfg['company'] and (ctx.get('issueId') or ctx.get('taskId'))==issue_id,
                    '异常运行与任务不符')
            if run['status']=='failed' and run.get('finishedAt'):
                require(all(issue.get(k) in (None,claim['run']) for k in ('checkoutRunId','executionRunId')),
                        '工单存在其他执行，暂停核对')
                reason='Paperclip 成员进程失败，未提交产物'
                if '模型输出被截断' in (run.get('stderrExcerpt') or ''):
                    reason+='，模型输出被截断，请精简交付'
                failed=dict(run=claim['run'],agent=req['agent'],issue=issue_id,failed=True,
                            artifact=dict(report=reason,evidence={}))
                return dict(status='submitted',result=failed,inspection=dict(valid=False,meets=False,reason=reason),
                            sha256=digest(failed),start=run['startedAt'],finish=run['finishedAt'])
        require(issue['status'] not in ('cancelled','blocked'),'成员工单已取消或阻塞')
        if issue['status']!='done':
            require(time.time()-t['assigned']<360,'成员超时，需核对运行状态')
            return
        require((folder/'result.json').exists(),'缺少与运行绑定的交付物')
        result=read_json(folder/'result.json')
        run=self.call('/heartbeat-runs/'+uid(result['run']))
        require(run['companyId']==self.cfg['company'] and run['agentId']==req['agent']
                and result['agent']==req['agent'] and result['issue']==issue_id
                and result['request']==digest(req) and result['model']==self.cfg['workers'][t['worker']]['model'],
                '证据与委托不匹配')
        ctx=run.get('contextSnapshot') or {}
        require((ctx.get('issueId') or ctx.get('taskId') or run.get('issueId'))==issue_id,'执行记录不属于本单')
        if run['status'] in ('queued','running'):
            require(time.time()-t['assigned']<360,'运行尚未退出，请核查')
            return
        require(run['status']=='succeeded','执行未成功退出')
        comments=self.call(path+'/comments')
        marker='director-result '+digest(result)
        require(any(c.get('authorAgentId')==req['agent'] and marker in c.get('body','')
                    for c in comments),'缺少成员签收的产物摘要')
        from . import project_work
        if t['kind'] in project_work.ROLES:
            inspection=project_work.inspect(self.spool,t,result['artifact'])
        else:
            inspection=inspect_result(t,result['artifact'])
        return dict(status='submitted',result=result,inspection=inspection,sha256=digest(result),
                    start=run['startedAt'],finish=run['finishedAt'])
