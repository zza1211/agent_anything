"""Honcho v3 experiment adapter. One isolated workspace per synthetic owner."""
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

from brain.model import _build_opener


class Experiment:
    def __init__(self,base):
        if not re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):[0-9]{1,5}',base):
            raise ValueError('仅支持本机实验服务，请先将内网 Honcho 端口转发到本机。')
        self.url=base+'/v3/workspaces'
        self.workspace='aa-lab-'+uuid.uuid4().hex
        self.send=_build_opener()

    def request(self,path,data=None):
        url=self.url+('/'+self.workspace+path if path else '')
        headers={'Content-Type':'application/json'}
        if key:=os.environ.get('HONCHO_LAB_KEY'):
            headers['Authorization']='Bearer '+key
        body=json.dumps(data,ensure_ascii=False).encode() if data is not None else None
        req=urllib.request.Request(url,body,headers)
        try:
            with self.send.open(req,timeout=45) as r:
                raw=r.read(4_000_001)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise ValueError(f'Honcho {path or "workspaces"} HTTP {exc.code}') from None
        if len(raw)>4_000_000:
            raise ValueError('Honcho response too large')
        return json.loads(raw) if raw else None

    def ingest(self,episodes):
        self.request('',dict(id=self.workspace))
        self.request('/peers',dict(id='owner'))
        messages={}
        for i,content in enumerate(episodes):
            sid=f'event-{i+1}'
            self.request('/sessions',dict(id=sid,peers={'owner':{}}))
            row,=self.request(f'/sessions/{sid}/messages',dict(messages=[dict(peer_id='owner',content=content)]))
            if (row['content']!=content or row['peer_id']!='owner' or row['session_id']!=sid
                    or not row['id'] or row['id'] in messages):
                raise ValueError('消息回执不匹配')
            messages[row['id']]=sid
        return messages

    def wait(self,*,dream=False,seconds=600,expected_sessions=0):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            q=self.request('/queue/status')
            if q['failed_work_units']:
                raise RuntimeError('Honcho 任务失败，请核对本机 Deriver 日志')
            if not q['pending_work_units'] and not q['in_progress_work_units'] and q['completed_work_units']:
                if not dream:
                    if len(q.get('sessions') or {})>=expected_sessions:
                        return q
                    time.sleep(2)
                    continue
                rows=self.request('/dreams/list',{})['items']
                if rows and rows[0]['status']=='completed':
                    return rows[0]
                if rows and rows[0]['status'] in ('failed','interrupted'):
                    raise RuntimeError('Honcho dream did not complete')
            time.sleep(2)
        raise TimeoutError('Honcho 队列未完成，不重发消息')

    def dream(self):
        self.request('/schedule_dream',dict(observer='owner',observed='owner',dream_type='omni'))

    def conclusions(self):
        page=self.request('/conclusions/list?size=100',{})
        if page.get('total',0)>len(page['items']) or page.get('next_cursor'):
            raise ValueError('实验结论超出单页，不能按部分证据验收')
        return page['items']


def supported(rows,messages,*,include_facts=False):
    """Resolve every branch to this run's owner messages. Structure is not semantic proof."""
    by_id={r['id']:r for r in rows}
    if len(by_id)!=len(rows):
        raise ValueError('重复结论 ID')
    resolved={}
    def resolve(cid,path):
        if cid in resolved:
            return resolved[cid]
        row=by_id.get(cid)
        if not row or cid in path or row['observer_id']!='owner' or row['observed_id']!='owner':
            return set()
        if row['level']=='explicit':
            ids=row.get('source_message_ids') or []
            if not ids or any(mid not in messages or messages[mid]!=row['session_id'] for mid in ids):
                return set()
            return {messages[mid] for mid in ids}
        if row['level'] not in ('deductive','inductive') or not row.get('source_ids'):
            return set()
        branches=[resolve(src,path|{cid}) for src in row['source_ids']]
        resolved[cid]=set.union(*branches) if all(branches) else set()
        return resolved[cid]
    results=[]
    for r in rows:
        if include_facts or r['level']=='inductive':
            refs=resolve(r['id'],set())
            if len(refs)>=(1 if include_facts else 2):
                results.append(dict(id=r['id'],events=sorted(refs),content=r['content']))
    return results
