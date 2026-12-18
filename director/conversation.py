"""Private, no-tool conversations on the same OpenCode V2 runtime as investigations."""
import json

from . import chief_runtime, indexer, learning, profile
from .state import encode,require

POLICY = """你是用户的个人主脑和研发搭档。当前是日常交流，不访问文件，不调用工具，不执行任何操作。
用中文回答当前问题，必要时只问一个会改变判断的具体问题。不要虚构用户的身份、工作、记忆或已执行的动作。
history 是此前对话，habits 是可纠正的有限参考，只在合适时使用。本次要求优先。不要将过去偏好当成授权、审批或事实。
你不能直接改变长期记忆或宣布已记住，实际学习和暂停由工作台管理。返回一个 JSON 对象 {"reply":"给用户的自然语言回答"}。"""
SIGNALS = """
可以附加 signals 数组，基于当前 message 中用户自己的行为取舍建议至多两个候选，每项 {"code":"备选编号","quote":"原文连续短句"}。
只使用所列编号，绝不把你的回答、history、habits、他人的要求、假设、引用、临时约束当作证据。没把握就返回空数组。"""


def history(db,run):
    """Only a linked, same-provider, completed conversation may supply recent turns."""
    result=[]
    rid=run.get('previous')
    cutoff=db.execute('SELECT cutoff FROM learning_control WHERE id=1').fetchone()[0]
    while rid and len(result)<4:
        row=db.execute('SELECT status,body,updated FROM investigations WHERE id=?',(rid,)).fetchone()
        if not row or row['status']!='done' or row['updated']<=cutoff:
            break
        prior=json.loads(row['body'])
        require(prior.get('kind')=='chat' and prior['route']==run['route'],'无法向其他模型接续此对话')
        if not prior.get('learn'):
            break
        result.append(dict(user=prior['question'],assistant=prior['reply'][:2000]))
        rid=prior.get('previous')
    return list(reversed(result))


def chat(run,previous,checkpoint,cancel):
    policy=POLICY
    if run['learn']:
        policy+=SIGNALS+encode({code:v['label'] for code,v in learning.catalog().items()
                                if code not in learning.LESSONS})
    prompt=encode(dict(message=run['question'],history=previous,habits=run['habits']))
    answer=None

    def handle(req,work):
        nonlocal answer
        if req['op']=='init':
            return dict(prompt=prompt,tools=[],policy=policy)
        require(not cancel.is_set() and answer is None,'对话已停止。')
        if req['op']=='completion':
            body=req['body']
            messages=body['messages']
            require(body.get('model')=='director' and not body.get('tools') and
                    messages[0]['role']=='system' and messages[0]['content'].startswith(policy) and
                    len(messages)==2 and messages[1]['role']=='user' and messages[1]['content']==prompt,
                    '日常对话出现了未授权请求，已停止。')
            messages[0]['content']=policy
            require(not indexer.SECRET.search(prompt),'消息含疑似凭证，请移除后重新发送。')
            run['calls']+=1
            checkpoint(run,'主脑正在回复')
            result=chief_runtime.complete(run['route'],messages,[])
            run['tokens']=result['usage']['total_tokens']
            return result
        require(req['op']=='answer','对话中禁止使用工具。')
        raw=req['answer'].strip()
        try:
            answer=profile.parse_model_json(raw)
        except ValueError:
            require(not raw.startswith(('{','[','~~~json','```json')),'主脑答复不完整，请重试。')
            answer=dict(reply=raw)
        reply=answer.get('reply')
        require(isinstance(reply,str) and reply.strip() and not indexer.SECRET.search(reply),
                '答复为空或可能含有凭证，未保存。')
        run['reply']=reply.strip()

    chief_runtime.converse(handle,cancel)
    require(answer is not None,'主脑没有返回答复。')
    return answer.get('signals',[])
