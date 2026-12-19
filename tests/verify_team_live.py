"""Read-only audit of one completed team goal against a live local Paperclip."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director.team_paperclip import Dispatch
from director.team_worker import read_json


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verify(home, run, require_rework=False):
    path = home / 'memory' / 'knowledge.sqlite3'
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        rows = db.execute('SELECT body FROM team_goals WHERE run=?', (run,)).fetchall()
        chat = db.execute('SELECT nonce,status,body FROM investigations WHERE id=?', (run,)).fetchone()
    finally:
        db.close()
    check(len(rows) == 1 and chat and chat[0] and chat[1] == 'done', '缺少唯一的对话与目标')
    goal = json.loads(rows[0][0])
    msg = json.loads(chat[2])
    check(msg['goal_id'] == goal['id'] and msg['question'] == goal['goal']
          and goal['status'] == 'done' and goal['run'] == run, '对话与已完成目标不匹配')
    cfg = read_json(home / 'team.json')
    adapter = Dispatch(home, cfg)
    tasks = goal['tasks']
    by_id = {t['id']: t for t in tasks}
    seen = set()
    for c in goal['cycles']:
        check(c['runtime'] == 'opencode-v2' and c['usage'] and c['model'] == goal['route'][1],
              '缺少主脑模型调用记录')
        seen.update(c['seen'])
    check(tasks and len(by_id) == len(tasks) and set(by_id) <= seen, '交付未全部进入主脑审阅')
    runs, agents, issues = set(), set(), set()
    for t in tasks:
        fresh = adapter.collect(t)
        check(fresh and all(fresh[k] == t[k] for k in ('result', 'inspection', 'sha256', 'start', 'finish')),
              '工单回执变化或缺失')
        result = fresh['result']
        check(t['status'] in ('accepted', 'rejected') and t['reason'], '缺少验收决定')
        if t['status'] == 'accepted':
            check(fresh['inspection']['valid'] and (t['kind'] == 'study' or fresh['inspection']['meets']),
                  '接受了无效或未达标的证据')
        runs.add(result['run'])
        agents.add(result['agent'])
        issues.add(t['remote'])
        e = result['artifact']['evidence']
        if goal.get('code'):
            check(t['params']['snapshot'] == goal['code']['snapshot'], '未使用目标的快照')
            score = {name: (v['ran'], v['failures'], v['errors']) for name,v in e.items()
                     if isinstance(v, dict) and 'ran' in v}
        else:
            score = (f"{e['split']} {e['baseline']['hits']} -> {e['candidate']['hits']}/{e['candidate']['total']}"
                     if e else 'study')
        print(t['issue'], t['id'], t['worker'], result.get('model','failed'), t['status'], score, t['start'], t['finish'])
    check(len(runs) == len(issues) == len(tasks), '重复运行或工单')
    overlap = any(a['result']['agent'] != b['result']['agent']
                  and max(a['start'], b['start']) < min(a['finish'], b['finish'])
                  for a in tasks for b in tasks)
    if goal.get('code'):
        audit = by_id[goal['delivery']]
        winner = by_id[audit['source']]
        red = by_id[winner['source']]
        check(any(x['tool']=='read_code' for c in goal['cycles'] for x in c['exploration']), '缺少主脑查阅记录')
        check([red['kind'], winner['kind'], audit['kind']] == ['reproduce','repair','audit_code']
              and all(t['status']=='accepted' for t in (red,winner,audit))
              and red['finish'] <= winner['start'] and winner['finish'] <= audit['start']
              and winner['result']['agent'] != audit['result']['agent']
              and red['result']['artifact']['proposal']['test'] == winner['params']['probe'] == audit['params']['probe']
              and winner['result']['artifact']['proposal']['edits'] == audit['params']['edits'],
              '独立复核未绑定到原始测试和通过的补丁')
        if require_rework:
            parent = by_id.get(winner['rework_of'])
            check(parent and parent['status']=='rejected' and parent['finish'] <= winner['start'],
                  '最终方案没有有效返工来源')
    elif goal['experiment'] or require_rework:
        audits = [t for t in tasks if t['kind'] == 'verify']
        check(len(audits) == 1, '需要且仅允许一次复验')
        audit = audits[0]
        winner = by_id[audit['source']]
        check(audit['worker'] == 'audit' and winner['kind'] == 'trial'
              and audit['result']['agent'] != winner['result']['agent']
              and winner['params'] == audit['params'] and winner['finish'] <= audit['start']
              and audit['status'] == winner['status'] == 'accepted'
              and audit['min_hits'] == winner['min_hits'] == goal['min_hits'], '独立复验或门槛不匹配')
        if require_rework:
            parent = by_id.get(winner['rework_of'])
            check(parent and parent['status'] == 'rejected' and not parent['inspection']['meets']
                  and parent['finish'] <= winner['start'] and parent['params'] != winner['params']
                  and parent['kind'] == 'trial' and overlap and len(agents) >= 3, '未验证并发、拒收及换方案')
    print(f"PASS chat={run} goals=1 cycles={len(goal['cycles'])} agents={len(agents)} runs={len(runs)} parallel={overlap}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('home', type=Path)
    parser.add_argument('run', type=int, help='聊天记录编号')
    parser.add_argument('--require-rework', action='store_true', help='要求成功返工，检索实验还需验证三个成员并行协作')
    args = parser.parse_args()
    verify(args.home.resolve(), args.run, args.require_rework)
