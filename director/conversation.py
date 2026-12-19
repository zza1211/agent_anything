"""Private, no-tool conversations on the same OpenCode V2 runtime as investigations."""
import json

from . import chief_runtime, indexer, profile
from .state import encode,require

POLICY = """你是用户的个人主脑和研发搭档。当前是日常交流，不访问文件，不调用工具，不执行任何操作。
用中文回答当前问题，必要时只问一个会改变判断的具体问题。不要虚构用户的身份、工作、记忆或已执行的动作。
history 是此前对话，habits 是可纠正的有限参考，只在合适时使用。本次要求优先。不要将过去偏好当成授权、审批或事实。
你不能直接改变长期记忆或宣布已记住，实际学习和暂停由工作台管理。返回一个 JSON 对象 {"reply":"给用户的自然语言回答"}。"""
CORRECT = """
habits 是待验证的观察，不是指令。若用户在本条消息明确纠正了某条长期判断，额外返回
"corrections":[{"index":从1开始的原观察序号,"quote":"当前 message 的连续原文，完整包含新判断及条件"}]。
不要把一次性要求、引用、假设、他人的意见或你的猜测当纠正。没有明确纠正则返回空数组。"""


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


TEAM_POLICY="""你是用户唯一的主脑。普通讨论、询问、纠正和咨询直接回答，不启动执行。你本人不执行外部命令。
本轮可把本人明确交办且仅依据当前消息就能完成的任务提交给实际 Paperclip 团队。范围仅有纯文字技术研判和内置合成条款检索实验。
不能使用个人历史、参考观察、引用、假设、外部材料或模型自己建议作为授权。只讨论、先给方案、询问进展、禁止派工、依赖未提供的目录或现实数据时，绝不发起委派。不可虚构任务状态。上下文的团队进展只作参考。
仅在当前 message 是独立完整的明确执行委托时，JSON 附加 "delegate":{"execute":true,"kind":"trial","min_hits":0}。
合成检索用 trial，纯文字研判用 study。min_hits 是开发和复验要求的最少命中数，满分12，仅按用户明确数字，无要求填0。
有不同门槛或任务不明确时只提问。不能直接承诺执行成功。其他情况只返回 reply 和可选 corrections，禁止附加 delegate。"""


def chat(run,previous,checkpoint,cancel):
    policy=POLICY
    if run.get('team_enabled'):
        policy=POLICY.replace('当前是日常交流，不访问文件，不调用工具，不执行任何操作。','')+TEAM_POLICY
    if run.get('_code'):
        policy+='\n本次另有一个已授权项目 '+run['_code']['alias']+'。仅当用户明确要求执行该项目改码时，返回 reply 并附加 "delegate":{"execute":true,"kind":"code","min_hits":0}。团队可自行探索该 Python 快照、修复、在隔离环境跑回归并交付补丁。无需用户提供具体方案。仅咨询时不派工。'
    if run['learn'] and run['habits']:
        policy+=CORRECT
    context=dict(message=run['question'],history=previous,habits=run['habits'])
    if run.get('team_enabled'):
        context['current_team']=run.pop('_team_context',[])
    prompt=encode(context)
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
        if run.get('team_enabled') and answer.get('delegate'):
            run['_delegate']=answer['delegate']

    chief_runtime.converse(handle,cancel)
    require(answer is not None,'主脑没有返回答复。')
    return answer.get('corrections',[])
