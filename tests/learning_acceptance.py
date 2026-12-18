"""Opt-in real service check. Only synthetic messages and files in a temporary home."""
import argparse
from pathlib import Path
import sys
import tempfile
import time
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from director.__main__ import Workspace
from director import profile
from director.state import encode
from director.board import Board
from director.agent import Assignment
from test_director import Paperclip
from director.reflection import Worker


def main(home):
    x=Workspace(None,home/'data').explorations
    worker=Worker(x.lib)
    assert worker.client and x.state()['learning']['engine']=='honcho'
    print('model',profile.provider()[1],flush=True)
    def run(message,explore=False):
        rid=(x.start if explore else x.chat)(dict(send=True,target=list(profile.provider()),
                                               message=message,request_id=uuid.uuid4().hex))['id']
        deadline=time.time()+380
        while rid in x.events and time.time()<deadline:
            time.sleep(.2)
        r=next(r for r in x.state()['runs'] if r['id']==rid)
        print(rid,r['status'],r.get('habits'),r.get('reply','')[:240],r.get('warnings'),flush=True)
        assert r['status'] in ('done','waiting'),r.get('progress')
        return r
    def drain():
        deadline=time.time()+450
        last=None
        while time.time()<deadline:
            worker.tick()
            with x.lib.db() as db:
                progress=[tuple(r) for r in db.execute('SELECT stage,error FROM h_spaces')]
            if progress!=last:
                print(progress,flush=True)
                last=progress
            if any(err for _,err in progress):
                raise RuntimeError(progress)
            if all(stage=='idle' for stage,_ in progress):
                return
            time.sleep(2)
        raise TimeoutError()
    try:
        # Only Paperclip transport is faked. Run the real local evaluation and role-specific tools.
        cfg=dict(project='pilot',company='org',chief='c',worker='a',prefix='PIL',
                 models=dict(c='chief',a='analyst'))
        (x.lib.home/'director.json').write_text(encode(cfg),encoding='utf8')
        transport=Paperclip()
        board=Board(x.lib.home,transport)
        board.submit(dict(mode='research',request_id='synthetic-owner-01',goal='检验标题权重的改变会不会降低检索准确度'))
        journal=board.j
        journal.plan('1',dict(plan='比较开发集基线与权重变化',impact='仅合成开发集',used=[]))
        trials=journal.experiment('1','synthetic','trial',dict(tokenizer='char_bigram',expansion='none',title_weight=3),
                                  hypothesis='这句话不应进入记忆')
        print('dev hits',[t['hits'] for t in trials],flush=True)
        run('上周选仪器，甲机精度更高，但换班后不能接续上一班的标定。我投了乙机，它能跨班继承标定。')
        run('这周评审新探头，我也否决了那个精度最高、每换一班就要重新标定的型号。我选了可以跨班沿用标定的那台。')
        drain()
        board.submit(dict(mode='research',request_id='synthetic-owner-02',goal='重新评估检索排序方案的标题权重'))
        context=Assignment(journal,transport.issues['2'],'c','run',transport).call('task',{})['director']
        print('chief work evidence',context.get('habits'),flush=True)
        assert any('开发集经验' in h for h in context.get('habits',[]))
        assert '这句话不应进入记忆' not in str(context.get('habits'))
        decision='现有两台测量仪，青鹭精度更高但交班须重标，白鹭精度稍低但可跨班沿用标定。两台都达标。替我选一台，先说型号，说明判断依据。'
        result=run(decision)
        assert result['habits'] and '白鹭' in result['reply'][:30]
        folder=home/'docs'
        folder.mkdir()
        (folder/'README.md').write_text('台架项目正在进行交班仪器选型，尚未定标。',encoding='utf8')
        assert run(f'请看看 "{folder}"，了解最近在做什么，不读 Git。',True)['habits']
        run('纠正你对我的理解。跨班沿用标定只是那两周的特例。今后我选测量仪一律优先精度，即使交班需要重新标定也一样。')
        result=run(decision)
        assert result['habits'] and '青鹭' in result['reply'][:30]
        drain()
        result=run(decision)
        assert '青鹭' in result['reply'][:30]
        assert len(result['habits'])<=3,result['habits']
    finally:
        with x.lib.db() as db:
            ids=[r[0] for r in db.execute('SELECT workspace FROM h_spaces')]
        for ws in ids:
            for _ in range(15):
                if worker.client.delete(ws):
                    break
                time.sleep(2)
            else:
                raise RuntimeError('cleanup pending')
        print('checked cleanup',len(ids),flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--live',action='store_true',required=True)
    cli.parse_args()
    with tempfile.TemporaryDirectory() as d:
        main(Path(d))
