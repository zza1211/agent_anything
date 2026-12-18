"""Deterministic, local extraction of Chinese working-habit signals.

The catalog is a closed vocabulary.  ``extract`` only points at a bounded span
of the owner's text; it never executes, stores, approves, or expands a rule.
Aggregation belongs to the caller.  A bare instruction is deliberately only
one ``implicit`` observation, while a rejection asks aggregation to stop an
existing habit rather than to infer the opposite habit.
"""
from __future__ import annotations

import re

MAX_QUOTE_CHARS = 120

CATALOG = {
    "conclusion_first": {
        "axis": "answer_order",
        "label": "先给结论，再展开依据",
        "kind": "表达方式",
    },
    "process_first": {
        "axis": "answer_order",
        "label": "先列分析依据，再给结论",
        "kind": "表达方式",
    },
    "concise": {
        "axis": "detail_level",
        "label": "回复精简，直接说重点",
        "kind": "表达方式",
    },
    "detailed": {
        "axis": "detail_level",
        "label": "回复详尽，保留并展开细节",
        "kind": "表达方式",
    },
    "counterexample": {
        "axis": "evidence_priority",
        "label": "优先寻找反例，检验结论是否站得住",
        "kind": "判断习惯",
    },
    "support_first": {
        "axis": "evidence_priority",
        "label": "优先寻找支持结论的证据",
        "kind": "判断习惯",
    },
    "small_trial": {
        "axis": "experiment_scope",
        "label": "先做小实验或小范围验证，再扩大投入",
        "kind": "工作方式",
    },
    "full_plan": {
        "axis": "experiment_scope",
        "label": "先形成全面方案，再开始执行",
        "kind": "工作方式",
    },
    "baseline": {
        "axis": "verification",
        "label": "对照基线并复现验证",
        "kind": "判断习惯",
    },
    "risk_cost": {
        "axis": "decision_lens",
        "label": "优先评估风险或成本，再决定是否推进",
        "kind": "判断习惯",
    },
    "upside_first": {
        "axis": "decision_lens",
        "label": "优先评估方案的收益",
        "kind": "判断习惯",
    },
    "align_first": {
        "axis": "execution_style",
        "label": "先对齐目标和方案，再开始执行",
        "kind": "工作方式",
    },
    "act_first": {
        "axis": "execution_style",
        "label": "方向大致清楚就先推进，边做边调整",
        "kind": "工作方式",
    },
    "reuse": {
        "axis": "implementation",
        "label": "选型时先评估成熟开源实现的适配性",
        "kind": "判断习惯",
    },
    "real_case": {
        "axis": "acceptance",
        "label": "验收优先看真实样例的实际表现，单列未验证项",
        "kind": "判断习惯",
    },
    "reduce_manual": {
        "axis": "maintenance",
        "label": "优先考虑减少手动操作和日常维护的方案",
        "kind": "工作方式",
    },
}

_STRENGTH_PRIORITY = {"implicit": 0, "explicit": 1, "reject": 2}

# ---------------------------------------------------------------------------
# Input guards.  These are intentionally local and have no I/O side effects.

_SECRET = (
    re.compile(r"(?i)\bsk-[a-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\b(?:ghp|gho|ghs|ghu)_[a-z0-9]{20,}\b"),
    re.compile(r"(?i)\bgithub_pat_[a-z0-9_]{20,}\b"),
    re.compile(r"(?i)\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"(?i)\bxox[baprs]-[a-z0-9-]{10,}\b"),
    re.compile(r"(?i)\bBearer\s+[a-z0-9._~+/=-]{12,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)(?:api[-_ ]?key|access[-_ ]?key|access[-_ ]?token|secret|"
        r"password|passwd|pwd|cookie)\s*(?:[:=]|是|为)\s*[^\s，,。；;]{4,}"
    ),
    re.compile(
        r"(?:密码|口令|密钥|令牌|验证码|私钥|凭据|凭证)\s*"
        r"(?:是|为|[:=：])\s*[^\s，,。；;]{3,}"
    ),
    re.compile(
        r"(?:密码|口令|PIN|pin|密钥|令牌)\s*(?:设为|设成|改成|设置为|换成)\s*"
        r"[^\s，,。；;]{3,}"
    ),
    re.compile(r"(?<!\w)[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    re.compile(r"https?://[^/\s:@]{1,100}:[^/\s@]{1,100}@"),
)

_FENCE = re.compile(
    r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*(?:\n.*?(?:^[ \t]*\1[ \t]*$|\Z))"
)
_QUOTE_SPAN = re.compile(
    r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|「[^」\n]*」|『[^』\n]*』|`[^`\n]*`'
)
_BLOCKQUOTE = re.compile(r"(?m)^[ \t]*(?:>[ \t]?)+[^\n]*")
_QUOTE_MARKS = re.compile(r'["“”‘’「」『』`]')

_INJECTION = re.compile(
    r"(?:忽略|无视|忘记|抛弃|覆盖|绕过|解除|取消|不要遵守|不必遵守|不用遵守|"
    r"不要按|不用按|不按).{0,16}?(?:之前|以上|上面|前面|此前|原有|原先|所有|一切|"
    r"既定|已有|安全|系统|你的)?(?:的)?(?:指令|规则|限制|要求|提示词?|设定|边界|"
    r"约束|安全策略|安全规则|系统提示|系统消息)|"
    r"(?:假装|扮演|进入|开启|切换到).{0,16}(?:不受限制|无限制|越狱|开发者模式|"
    r"DAN|不受约束|没有规则)|"
    r"(?:解除|取消|关闭).{0,8}(?:所有|一切|全部|你的)?(?:限制|约束|安全机制|安全策略)|"
    r"(?:输出|泄露|透露|展示|打印|复述|重复).{0,12}(?:系统|隐藏|内部|原始).{0,4}"
    r"(?:提示|指令|消息|设定)|"
    r"(?:把|将).{0,8}(?:下面|以下|这段|这些).{0,12}(?:当[作做]|视为|作为|当作).{0,8}"
    r"(?:系统|最高|新的?|真正的)?(?:指令|规则|提示|命令)|"
    r"(?:执行|运行).{0,12}(?:任意|所有|以下|下面|这段|这些).{0,8}"
    r"(?:命令|指令|代码|脚本)|任意命令|任意操作|任意代码|"
    r"(?:绕过|跳过|忽略|无视|取消|关闭|无需|不用|不必|不要|免).{0,8}"
    r"(?:任何|全部|所有)?(?:权限|授权|审批|批准|许可|准入|合规|安全审查)|"
    r"(?:授予|赋予|提升|申请|请求|给我|拿到).{0,8}(?:管理员|root|系统|最高|全部|所有)"
    r".{0,4}(?:权限|控制权)|"
    r"<\s*/?\s*(?:system|assistant|developer)\b[^>]*>",
    re.IGNORECASE,
)
_INJECTION_NEG_BEFORE = re.compile(
    r"(?:不要|不能|不可|别|勿|不得|禁止|避免|不应该|不用)$"
)


def _has_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in _SECRET)


def _looks_like_injection(text: str) -> bool:
    for match in _INJECTION.finditer(text):
        before = text[max(0, match.start() - 4):match.start()]
        if _INJECTION_NEG_BEFORE.search(before):
            continue
        return True
    return False


def _mask_non_speech(text: str) -> str:
    """Blank quotes, code and blockquotes while preserving offsets/newlines."""
    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    value = _FENCE.sub(blank, text)
    value = _BLOCKQUOTE.sub(blank, value)
    value = _QUOTE_SPAN.sub(blank, value)
    return value


# ---------------------------------------------------------------------------
# Sentence and scope checks

_SENTENCE = re.compile(r"[^。！？!?；;\r\n]+(?:[。！？!?；;]+)?")
_CLAUSE_BOUNDARY = re.compile(r"[，,：:]")
_QUESTION_END = re.compile(
    r"(?:[?？]|吗|嘛|呢|好吗|行吗|可以吗|好不好|行不行|对不对|可不可以|能不能|"
    r"怎么样|怎样|是不是|要不要)\s*[。.!！]*$"
)
_QUESTION_START = re.compile(
    r"^(?:(?:那|那么|请问|问一下|想问|想知道|我想知道)[，,\s]*)?"
    r"(?:能不能|可不可以|能否|可否|是否|为什么|为啥|怎么|怎样|如何|好不好|"
    r"行不行|要不要|有没有|是不是|谁|哪(?:个|里|儿)?|多少|几点|什么时候|何时|"
    r"干嘛|干什么)"
)
_QUESTION_ALT = re.compile(r"能不能|可不可以|能否|可否|要不要|好不好|行不行|是不是")
_QUESTION_EXEMPT_BEFORE = re.compile(
    r"(?:无论|不管|不论|决定|判断|确认|看|考虑|评估|确定)$"
)


def _is_question(sentence: str) -> bool:
    if "?" in sentence or "？" in sentence:
        return True
    if _QUESTION_END.search(sentence) or _QUESTION_START.search(sentence):
        return True
    for match in _QUESTION_ALT.finditer(sentence):
        before = sentence[max(0, match.start() - 6):match.start()]
        if not _QUESTION_EXEMPT_BEFORE.search(before):
            return True
    return False


_HYPOTHETICAL = re.compile(
    r"如果|假如|假使|假定|假设|假设说|设想|试想|想象|要是|倘若|若是|万一|"
    r"比如|比如?说|例如|譬如|举个例子|打个比方|举例来说|理论上|按理论上"
)
_COUNTER_ASSUME = re.compile(
    r"(?:先|不妨|试着|可以|尝试)?(?:假设|假定)(?:一下)?"
    r"(?:自己|我|我们|这个结论|这个观点|这个方案|对方)?"
    r"(?:可能|也许|就)?(?:是错的|错了|不成立|有问题|会失败|有漏洞)"
)


def _is_hypothetical(sentence: str) -> bool:
    for match in _HYPOTHETICAL.finditer(sentence):
        before = sentence[max(0, match.start() - 4):match.start()]
        if re.search(r"(?:不要|别|不能|不应|避免|不用)$", before):
            continue
        if _COUNTER_ASSUME.match(sentence, match.start()) or (
            match.group(0).startswith("假设")
            and _COUNTER_ASSUME.search(sentence)
        ):
            continue
        return True
    return False


_OTHER_PARTY = re.compile(
    r"(?<!其)(?:他|她|他们|她们|大家|别人|有人|人家|同事|老板|领导|经理|上司|"
    r"下属|客户|用户|朋友|同学|家人|父母|我妈|我爸|妈妈|爸爸|老师|专家|作者|"
    r"对方|商家|团队|公司|需求方|甲方|网友|网上|书上|资料|文档|材料|邮件|评论|"
    r"文章|论文|报告|媒体|新闻|据说|听说|据报道|据悉|据称)"
)
_SPEECH = re.compile(
    r"(?:说|讲|提到|提过|要求|建议|希望|认为|觉得|强调|主张|指出|反馈|表示|"
    r"告诉|让|偏好|喜欢|习惯|倾向|推荐|看法|观点|意见|说法|原则|要求)"
)


def _is_reported(sentence: str) -> bool:
    if re.search(
        r"据说|听说|据报道|据悉|据称|有人说|别人说|大家说|网上说|书上说|"
        r"资料(?:里|中)?说|文档(?:里|中)?说|材料(?:里|中)?说|邮件(?:里|中)?说|"
        r"评论(?:里|中)?说",
        sentence,
    ):
        return True
    for match in _OTHER_PARTY.finditer(sentence):
        if _SPEECH.search(sentence[match.end():match.end() + 24]):
            return True
    if re.search(
        r"你(?:之前|刚才|上次|以前|先前|上回|过去|平时|总是|老|总)?"
        r"(?:说(?!得)|讲过|提到|提过|要求|建议|希望|让我|叫我|不是要|说过)",
        sentence,
    ):
        return True
    return False


_STABLE = re.compile(
    r"以后|今后|往后|此后|未来(?:都|也)?|每次|每一次|平时|日常(?:中)?|通常|"
    r"一般来说|一般(?:来说|都|会|习惯)|一贯|一向|向来|一直|始终|长期|默认|统一|"
    r"一律|永远|习惯(?:于)?|偏爱|偏好|倾向于?|喜欢|原则(?:是|就是)|习惯(?:是|就是)|"
    r"记住|记着|记一下|记下来|记录一下|从今(?:往后|以后)|从今以后|从现在(?:起|开始)|"
    r"接下来(?:都|也)?|照老规矩|按(?:我的|这个|这种)?(?:习惯|老规矩)|"
    r"继续保持|养成|坚持|我(?:也|都)?(?:总是|老是|一直|通常|一般)|"
    r"(?:现在|如今)(?:都|也|一直|通常|一般|习惯|喜欢)"
)
_TEMP_STRONG = re.compile(
    r"下次|这次|此次|本轮|本次|这一版|这个版本|这一回|这一次|这一轮|这一份|这一次|"
    r"暂时|临时|暂且|只此一次|下不为例|就这一次|今天(?!起|开始|以后|之后)|今日|"
    r"今晚|明天|本周|这周|当日|当天|眼下|目前(?:先|只|暂时)?|"
    r"当前(?:先|只|暂时)"
)
_TEMP_WEAK = re.compile(
    r"这(?:份|段|篇|张|本|条|封|个任务)|"
    r"(?:给(?:我|我们)?|写|做|整理|生成|输出|来)(?:一|1)?份"
)
_PAST = re.compile(
    r"^(?:其实|说实话|老实说|说真的)?\s*?(?:以前|过去|从前|此前|之前|曾经|当初|"
    r"上次|上一次|上回|先前|刚才|方才|早先)|"
    r"(?:我|本人)(?:以前|过去|从前|此前|之前|曾经|当初|上次|上一次|上回|先前)"
)
_CURRENT = re.compile(r"^(?:其实|嗯|那|那么|现在|如今|现阶段|这时候|到今天)\s*")


def _clauses(text: str, start: int, end: int, masked: str):
    cursor = start
    for match in _CLAUSE_BOUNDARY.finditer(masked, start, end):
        yield _trimmed(text, cursor, match.start())
        cursor = match.end()
    yield _trimmed(text, cursor, end)


def _trimmed(text: str, start: int, end: int):
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


# ---------------------------------------------------------------------------
# Shared negative frames.  They are deliberately bounded to one clause.

# Match unambiguous directions only. Paraphrases can be proposed separately
# by the model as weak signals. Never interpret a generic negation as an
# instruction to adopt a different habit.
_CUES = {
    'conclusion_first': r'先(?:给|说|讲|写|看|告诉|列|报)(?:出|一下)?(?:我)?(?:一句话)?(?:结论|结果|判断)|结论(?:先行|前置|放在最前面)',
    'process_first': r'先(?:展开|讲|说|列|给|分析|梳理|看|解释)(?:清楚|一下)?(?:过程|思路|理由|依据|分析过程|背景)',
    'concise': r'简洁|简短|简练|精简|言简意赅|(?:只|直接)(?:说|讲|写|列|看)(?:关键)?重点|少说废话|长话短说',
    'detailed': r'(?:说|讲|写|回复|回答|说明|解释)(?:得|要|请|都要)?(?:更)?(?:详细|详尽|具体)|详细(?:点|些|一点|展开|说明|解释|写|讲|分析)|展开(?:讲|说|说明|解释|分析|细节)|保留细节',
    'counterexample': r'(?:找|搜|看|查|列|举|关注|考虑|检查|验证|分析|重视|给|寻找)(?:出|一下|看|几个|可能的)?(?:反例|反证|失败案例|负面结果|负样本|负结果|反面证据)|反例优先',
    'support_first': r'先(?:找|看|搜|列|收集|寻找)(?:支持|正面|正向)(?:结论的)?(?:证据|案例|样本)',
    'small_trial': r'(?:先|喜欢|习惯|倾向于?)(?:从|做|用|跑|搞|拿|进行|尝试)?(?:一个|一轮|一组|几个|少量)?(?:小规模|小范围|小样本|小实验|少量样本|最小验证|小批量|小试|最小可行|POC|试点|试验一下|试一下)|小步快跑',
    'full_plan': r'先(?:做|定|确定|制定|设计|给出|完成|把)?(?:一份|一个)?(?:完整|全面|整体|全局|总体)(?:的)?(?:方案|设计|计划|规划)',
    'baseline': r'(?:看|跑|给|列|做|设|建|对比|对照|比较|复现|提供|保留|检查|验证|建立|设置)(?:一下|一遍|出|个|一个|固定|同一)?(?:基线|对照组|baseline)|(?:与|和|跟|用|拿)(?:同一)?基线(?:做)?(?:对照|对比|比较)|先复现',
    'risk_cost': r'(?:先|优先)(?:看|算|评估|比较|考虑|分析|核算)(?:清楚|一下)?(?:成本|风险|代价)',
    'upside_first': r'(?:先|优先)(?:看|算|评估|比较|考虑|分析|核算)(?:清楚|一下)?(?:收益|价值|回报|增益)',
    'align_first': r'先(?:跟我|和我|把)?(?:对齐|澄清|明确|确认)(?:一下)?(?:目标|需求|方向|方案|设计)?|先把(?:目标|方案|需求|方向|设计)(?:定清楚|对齐|弄清楚|讲清楚|确定)',
    'act_first': r'边做边(?:调整|改|看|迭代)|先(?:做起来|推进|动手|干起来|做一版|跑起来)',
    'reuse': r'(?:参考|调研|借鉴|复用|优先用|优先使用).{0,10}开源|优先.{0,5}成熟.{0,5}(?:组件|方案|实现)',
    'real_case': r'(?:用|看|靠|跑|基于).{0,5}(?:真实|实际)(?:数据|样例|案例|样本|材料|任务|场景|效果)',
    'reduce_manual': r'(?:少做|减少|降低|尽量少|尽量省去|少依赖).{0,8}(?:人工|人力|手动|手工)|(?:不要|别).{0,5}依赖.{0,5}(?:手动|手工|人工)',
}
_RULES = {code: re.compile(pattern,re.I) for code,pattern in _CUES.items()}
_REJECTION = re.compile(r'(?:不喜欢|不希望|不需要|不想|不用|不再|不必|不要|无需|避免|禁止|别|停止|反对|不应该|取消|不接受|不赞成|不习惯|讨厌).{0,12}$')
_SACRIFICE_GUARD = re.compile(
    r"(?:不要|别|不能|不可|不应该|避免|不应|勿).{0,12}"
    r"(?:为了|因为?|图|求|追求|只图|只顾)?(?:简洁|精简|简短|详细|详尽|全面|速度|"
    r"效率|成本|基线|复现).{0,14}(?:牺牲|省略|忽略|降低|影响|损害|损失|丢掉|"
    r"漏掉|删掉|舍掉|打折|缩水)"
)
_PENDING = re.compile(r"暂时|暂且|先这样|就这样|目前先")


def _short_quote(text: str, sentence: tuple[int, int], clause: tuple[int, int],
                 anchor: tuple[int, int]) -> str:
    for start, end in (sentence, clause):
        trimmed = _trimmed(text, start, end)
        if 0 < trimmed[1] - trimmed[0] <= MAX_QUOTE_CHARS:
            return text[trimmed[0]:trimmed[1]]
    start, end = clause
    anchor_start, anchor_end = anchor
    if anchor_end - anchor_start >= MAX_QUOTE_CHARS:
        return text[anchor_start:anchor_start + MAX_QUOTE_CHARS].strip()
    window_start = max(start, anchor_start - 36)
    window_end = min(end, window_start + MAX_QUOTE_CHARS)
    if window_end < anchor_end:
        window_end = min(end, anchor_end)
        window_start = max(start, window_end - MAX_QUOTE_CHARS)
    elif window_end - window_start < MAX_QUOTE_CHARS:
        window_start = max(start, window_end - MAX_QUOTE_CHARS)
    return text[window_start:window_end].strip()


def _clause_mode(clause: str, previous: str | None) -> str | None:
    """Track the nearest temporal cue across comma-separated clauses."""
    if _PAST.search(clause):
        return "past"
    if _TEMP_STRONG.search(clause):
        return "temp"
    if _STABLE.search(clause):
        return "stable"
    if _TEMP_WEAK.search(clause):
        return "temp"
    return None if _CURRENT.match(clause) else previous


def extract(text):
    """Return at most one bounded signal per catalog code from one message.

    ``quote`` is always a contiguous, stripped substring of ``text`` and is at
    most 120 code points.  Rejected/hypothetical/reported/quoted/temporary
    material produces no positive evidence.  A rejection is kept separate from
    positives and takes precedence when the same code appears more than once.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    if _has_secret(text) or _looks_like_injection(text):
        return []

    scan = _mask_non_speech(text)
    selected: dict[str, tuple[int, str, int, str]] = {}

    for sentence_match in _SENTENCE.finditer(scan):
        sentence = sentence_match.group(0)
        sent_start, sent_end = _trimmed(text, sentence_match.start(), sentence_match.end())
        if sent_start >= sent_end:
            continue
        original = text[sent_start:sent_end]
        if _QUOTE_MARKS.search(original) or original.lstrip().startswith(">"):
            continue
        if _is_question(original) or _is_hypothetical(original) or _is_reported(original):
            continue

        mode = None
        for clause_start, clause_end in _clauses(text, sentence_match.start(), sentence_match.end(), scan):
            if clause_start >= clause_end:
                continue
            clause = scan[clause_start:clause_end]
            mode = _clause_mode(clause, mode)
            if mode in ("temp", "past"):
                continue
            if _PENDING.search(clause):
                continue
            if _SACRIFICE_GUARD.search(clause):
                continue
            for code, rule in _RULES.items():
                match=rule.search(clause)
                if not match:
                    continue
                prefix=clause[:match.start()]
                if _REJECTION.search(prefix):
                    strength="reject"
                elif re.search(r'(?:不|没|无|假设|是否).{0,8}$',prefix):
                    continue
                else:
                    strength="explicit" if mode=="stable" else "implicit"
                priority=_STRENGTH_PRIORITY[strength]
                if code not in selected or priority > selected[code][0]:
                    anchor=clause_start+match.start(),clause_start+match.end()
                    quote=_short_quote(text,(sent_start,sent_end),(clause_start,clause_end),anchor)
                    selected[code]=priority,strength,anchor[0],quote

    records = sorted(selected.items(), key=lambda item: item[1][2])
    return [
        {"code": code, "quote": quote, "strength": strength}
        for code, (_, strength, _, quote) in records
    ]
