"""Owner-only interface to a local, single-user Paperclip instance."""
import json
import re
import threading
import urllib.request
from urllib.error import HTTPError, URLError

from .agent import LEAD
from .profile import bind_context,has_context,selected_cards,Library
from .state import Journal, now, public_input, require, text
from brain.preferences import preference

SITE = 'http://127.0.0.1:3100'


def api(path,data=None,method=None):
    req = urllib.request.Request(SITE+'/api'+path,method=method,
        data=None if data is None else json.dumps(data).encode(),
        headers={'Content-Type':'application/json','Origin':SITE})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=15) as reply:
            return json.load(reply)
    except HTTPError as e:
        raise ValueError(f'Paperclip 请求失败 HTTP {e.code}') from None
    except (URLError,OSError):
        raise ValueError('本机 Paperclip 未就绪，请检查服务') from None


class Board:
    def __init__(self, home, request=api):
        self.j = Journal(home)
        self.cfg = self.j.cfg
        self.base = '/companies/'+self.cfg['company']
        self.request = request
        self.lock = threading.Lock()
        self.answers = {}

    def answer(self,issue):
        if issue['status'] not in ('done','blocked','cancelled'):
            return ''
        key = (issue['id'],issue.get('updatedAt'))
        if key not in self.answers:
            rows = self.request('/issues/'+issue['id']+'/comments')
            comments = [r for r in rows if r.get('authorAgentId')==issue.get('assigneeAgentId')]
            if not comments:
                return ''
            self.answers[key] = max(comments,key=lambda r:r.get('createdAt',''))['body'][:6500]
        return self.answers[key]

    def state(self):
        c = self.cfg
        roles = {c[k]:label for k,label in [('chief','主脑'),('researcher','研究员'),('worker','核验员')] if c.get(k)}
        agents = []
        for agent in self.request(self.base+'/agents'):
            if agent['id'] in roles:
                agents.append(dict(name=agent['name'],role=roles[agent['id']],status=agent['status'],
                                   model=c['models'][agent['id']]))
        issues = self.request(self.base+'/issues?projectId='+c['project']+'&limit=100')
        issues = {i['id']:i for i in issues if i.get('projectId')==c['project']}
        with self.j.db() as db:
            ids = [r[0] for r in db.execute('SELECT id FROM goals ORDER BY rowid DESC LIMIT 25')]
        goals = []
        rules = self.j.rules()
        known = {r['text'] for r in rules}
        active = {r['id'] for r in rules if r['active']}
        for gid in ids:
            item = issues.get(gid) or self.request('/issues/'+gid)
            require(item['projectId']==c['project'],'目标已移出当前项目')
            g = self.j.goal(gid)
            g.pop('request_id')
            g.update(status=item['status'],answer=self.answer(item),children=[],note='')
            notes = []
            if g['mode']=='research' and g['trials']:
                notes.append('本页使用固定合成样本。重复实验不能作为新的独立复验。')
                dev = [t for t in g['trials'] if t['split']=='dev']
                lost = [str(t['round']) for t in dev[1:] if t['score']<dev[0]['score']]
                if lost:
                    notes.append('开发集第 '+'、'.join(lost)+' 轮低于基线，已保留反例供后续研究参考。')
            if set(g['used'])-active:
                notes.append('本次曾引用现已撤销的原则，仅保留历史依据。')
            candidate = preference(g['goal'])
            if candidate and candidate not in known:
                notes.append('可能的个人偏好（尚未采用，可在纠偏中确认或修改）　'+candidate)
            g['candidate'] = candidate if candidate not in known else ''
            for child in issues.values():
                if child.get('parentId')==gid and child.get('assigneeAgentId') in roles:
                    g['children'].append(dict(identifier=child['identifier'],role=roles[child['assigneeAgentId']],
                         status=child['status'],task=child['title'],answer=self.answer(child)))
            if g['status']=='blocked' and not g['answer']:
                notes.append('等待成员交付或解除依赖')
            g['note']='\n'.join(notes)
            goals.append(g)
        return dict(board=SITE+'/'+c['prefix'],model=c['models'][c['chief']],
                    agents=agents,goals=goals,rules=rules)

    def submit(self,data):
        key = text(data,'request_id',80,8)
        require(re.fullmatch(r'[a-zA-Z0-9-]+',key),'请求编号无效')
        goal = public_input(text(data,'goal',1800,5))
        mode = data.get('mode')
        require(mode in ('study','research'),'请选择工作类型')
        memory = data.get('memory',[])
        if memory!=[]:
            with Library(self.j.home).db() as db:
                selected_cards(db,memory)
        previous = data.get('previous') or ''
        prior, label = '', ''
        if previous:
            require(isinstance(previous,str),'目标编号无效')
            p = self.j.goal(previous)
            item = self.request('/issues/'+p['id'])
            require(item['status']=='done' and item['projectId']==self.cfg['project'],'只能接续已完成的本项目目标')
            label = p['identifier']
            carry = set(p['used']) <= {r['id'] for r in self.j.rules(mode)}
            prior = '\n前一轮 '+label+' 的材料，仅作参考。不得沿用旧授权或旧偏好。\n'+p['goal'][:450]
            if has_context(self.j,previous):
                prior += '\n上轮附带了个人认知，不自动接续答复。'
            elif carry:
                prior += '\n'+self.answer(item)[:1200]
            else:
                prior += '\n前次决策使用了已撤销或不适用的原则，请重新判断。'
        with self.lock:
            with self.j.db() as db:
                saved = db.execute('SELECT * FROM goals WHERE request_id=?',(key,)).fetchone()
            if saved:
                require((saved['goal'],saved['mode'],saved['previous'])==(goal,mode,label),'请求编号已用于其他目标')
                issue = self.request('/issues/'+saved['id'])
                bind_context(self.j,issue['id'],memory,retry=True)
            else:
                label_mode = '条款检索合成实验，执行 pilot_trial 后由核验员 pilot_verify' if mode=='research' else '技术研判，仅基于提交的材料，禁止虚构调查或实测'
                body = LEAD+'\n模式：'+label_mode+'\n目标：'+goal+prior
                issue = self.request(self.base+'/issues',dict(title=' '.join(goal.split())[:85],
                    projectId=self.cfg['project'],description=body,status='backlog',
                    idempotencyKey='director-'+key))
                bind_context(self.j,issue['id'],memory)
                with self.j.db(True) as db:
                    db.execute('INSERT INTO goals(id,identifier,request_id,goal,mode,previous,created_at) VALUES(?,?,?,?,?,?,?)',
                               (issue['id'],issue['identifier'],key,goal,mode,label,now()))
                from .learning import board_event
                board_event(self.j,issue['id'])
            if issue['status']=='backlog' and not issue.get('assigneeAgentId'):
                require(issue['projectId']==self.cfg['project'],'目标项目已改变')
                self.request('/issues/'+issue['id'],dict(status='todo',assigneeAgentId=self.cfg['chief']),'PATCH')
            return dict(ok=True,identifier=issue['identifier'])
