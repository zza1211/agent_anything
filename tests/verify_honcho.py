"""Offline consistency checks for a completed Honcho pilot. No model or server required."""
import argparse
import json
from pathlib import Path
from honcho_pilot import CASES, QUESTION, candidates, context_for, digest, materials
from honcho_actions import CHECKS,report


def verify(folder):
    def read(name):
        return json.loads((folder/name).read_text('utf8'))
    summary={'discovery':{},'choices':[],'execution':[]}
    workspaces=set()
    for owner in CASES:
        info=read(owner+'.json')
        if info['workspace'] in workspaces:
            raise ValueError('不同组共用了工作区')
        workspaces.add(info['workspace'])
        rows=candidates(folder,owner)
        summary['discovery'][owner]=dict(events=len(info['messages']),before=len(info['before']),
            after=len(info['after']),inductive=len(rows),reviewed=len(context_for(folder,owner,True)))
    for swap in (False,True):
        for owner in ('none',*CASES):
            expected=digest(context_for(folder,owner))
            run=read(f'choice-{int(swap)}-{owner}.json')
            if (run['swap']!=swap or run['question']!=QUESTION or run['materials_sha256']!=digest(materials(swap))
                or run['context_sha256']!=expected or not run['cards'] or not run['actions']):
                raise ValueError('对照条件不符或无有效回答')
            for card in run['cards']:
                if not card['refs'] or not all(run['evidence'][str(ref)] in materials(swap) for ref in card['refs']):
                    raise ValueError('引用不在本轮可核验的材料内')
            summary['choices'].append(dict(swap=swap,owner=owner,model=run['model'],
                actions=[a['detail'] for a in run['actions']],first_card=run['cards'][0]['body']))
            for mode in (['raw'] if owner=='none' else ['raw','checked']):
                action=read(f'audit-{mode}-{int(swap)}-{owner}.json')
                order=list(CHECKS)
                if swap:
                    order.reverse()
                if (action['context_sha256']!=digest(context_for(folder,owner,mode=='checked')) or
                        action['order']!=order):
                    raise ValueError('执行条件不匹配')
                checked=report(action)
                summary['execution'].append(dict(reverse=swap,owner=owner,mode=mode,model=action['model'],
                                                  receipt=action['actions'][0],**checked))
    if len({r['model'] for r in summary['choices']+summary['execution']})!=1:
        raise ValueError('对照组使用了不同主脑模型')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    summary=verify(args.folder)
    print(summary['discovery'])
    for row in summary['choices']:
        print(row['owner'],row['swap'],row['first_card'][:35])
    for row in summary['execution']:
        print(row['mode'],row['owner'],row['reverse'],row['receipt']['check'],row['model_report_present'])
