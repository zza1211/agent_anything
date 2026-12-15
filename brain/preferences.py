"""Local rule-based extraction. A suggestion never grants permission."""
from __future__ import annotations

import re

MAX_RULE_CHARS = 120

_SENSITIVE = (
    re.compile(r"(?i)\bsk-[a-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\b(?:ghp|gho|ghs|ghu)_[a-z0-9]{20,}\b"),
    re.compile(r"(?i)\bgithub_pat_[a-z0-9_]{20,}\b"),
    re.compile(r"(?i)\b(?:AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)(?:api[-_ ]?key|access[-_ ]?key|access[-_ ]?token|password|passwd|"
        r"pwd|secret|token|cookie)\s*(?:[:=]|是|为)\s*[^\s，,。；;]{4,}"
    ),
    re.compile(r"(?:密码|口令|密钥|令牌|验证码)\s*(?:是|为|[:=：])\s*[^\s，,。；;]{3,}"),
    re.compile(r"(?:密码|口令|PIN|pin)\s*(?:设为|设成|改成|设置为)\s*[^\s，,。；;]{3,}"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),
    re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
)


def _contains_sensitive(text) -> bool:
    return isinstance(text, str) and any(pattern.search(text) for pattern in _SENSITIVE)


_SENTENCE = re.compile(r"[^。！？!?；;\r\n]+[。！？!?；;]*")
_SPACE = re.compile(r"\s+")


def _sentences(text: str):
    for match in _SENTENCE.finditer(text):
        value = _SPACE.sub(" ", match.group(0)).strip()
        if value:
            yield value


_QUESTION_END = re.compile(
    r"(?:[?？]|吗|嘛|呢|好吗|行吗|可以吗|好不好|行不行|对不对|可不可以|能不能|"
    r"如何|怎么样|怎样|是不是|要不要)\s*[。.!！]*$"
)
_QUESTION_START = re.compile(
    r"^(?:(?:那|那么|请问|问一下|想问|想知道|我想知道)[，,\s]*)?"
    r"(?:能不能|可不可以|能否|可否|是否|为什么|为啥|怎么|怎样|如何|好不好|"
    r"行不行|要不要|有没有|是不是|谁|哪(?:个|里|儿)?|多少|几点|什么时候|何时|"
    r"干嘛|干什么)"
)
_QUESTION_ALT = re.compile(r"能不能|可不可以|能否|可否|要不要|好不好|行不行|是不是")


def _is_question(sentence: str) -> bool:
    if "?" in sentence or "？" in sentence:
        return True
    if _QUESTION_END.search(sentence) or _QUESTION_START.search(sentence):
        return True
    for match in _QUESTION_ALT.finditer(sentence):
        before = sentence[max(0, match.start() - 6):match.start()]
        if re.search(r"(?:无论|不管|不论|决定|判断|确认|看|考虑|评估|确定)$", before):
            continue
        return True
    return False


_DENIAL = re.compile(
    r"(?:我)?(?:没|没有|并没有|从未|不曾|并未)(?:说过?|讲过|要求过?|让你|希望你|"
    r"表示过?|主张过?|这个意思|这样的(?:要求|偏好|习惯|意思))|"
    r"(?:我)?(?:不是|并不是|并非)(?:说|要你|让你|要求|这个意思|我的(?:偏好|要求|习惯))|"
    r"(?:别|不要|不用)(?:误会|误解|以为|当成|当作)|"
    r"(?:开(?:个)?玩笑|说着玩|随口说|反话|气话)|"
    r"(?:不|并不)(?:代表|意味着)(?:我)?(?:要求|同意|希望|偏好|以后|每次|默认)"
    r"|(?:我)?(?:并不|不|没|没有)(?:认为|觉得|同意|赞成)"
    r"|(?:先给结论|先写结论|以后|每次|默认).{0,20}"
    r"(?:是错的|是不对的?|不对|不好|不合适|没必要|没有用|并非必须|不是必须|不一定|未必)"
    r"(?=$|[，,。；;])"
)
_THIRD_PARTY = re.compile(
    r"^(?:据说|听说|有人说|别人说|同事说|老板说|领导说|对方说|他说|她说|他们说|"
    r"书上说|资料里说|文档里说|材料里说|邮件里说|评论里说|网上说|"
    r"(?:你(?:之前|刚才|上次)?|刚才|之前|上次)(?:说|提到|要求|建议))"
)
_ONEOFF = re.compile(
    r"这次|此次|本轮|本次|这一版|这个版本|这一回|这一次|今天(?:先|只|暂时)|"
    r"当前(?:先|只)|暂时|临时|暂且|只此一次|下不为例|就这一次|今天|本周|当日|"
    r"这(?:份|段|篇|张|本|条)|(?:给(?:我|你)?|写|做|整理|生成|输出|来)一?份"
)


_STABLE = re.compile(
    r"请?记住|记一下|记下来|记着|记录一下|"
    r"以后|今后|往后|未来都|从现在(?:起|开始)|"
    r"下次|每次|平时|日常|通常|一贯|一向|默认|始终|一律"
)
_PREFERENCE_VERB = re.compile(
    r"我(?:更|比较|还是)?(?:不(?:太)?)?(?:喜欢|偏好|倾向于?|习惯|宁愿|讨厌)"
)
_HOPE = re.compile(r"(?:我)?希望(?:你)?|我想要你")
_LENGTH_COMPLAINT = re.compile(
    r"(?:太|过于|有点(?:太)?|这么|那么)(?:长|冗长|啰嗦|啰唆|复杂|详细)(?:了|啦|啊|呀)?|"
    r"不够(?:简洁|简短|精炼)|废话(?:太|有点)?多|"
    r"(?:写|说|做)得?(?:太|过于|有点)?(?:长|啰嗦|冗长|啰唆|复杂|详细)(?:了|啦|啊|呀)?"
)
_OMISSION = re.compile(
    r"漏了|漏掉|遗漏了?|少写了|忘记写|忘了写|没写|没有写|没提到?|没有提到?|"
    r"没说明|没有说明|缺少|没给|没有给|没附上?|没有附上?"
)
_CORRECTION = re.compile(r"改成|改为|换成|改用")
_CONCLUSION_FIRST = re.compile(
    r"(?:先|优先)(?:给|说|写|讲|输出|汇报|展示|看|回复)?(?:结论|结果|答案)|"
    r"(?:结论|结果|答案)(?:先行|优先|放前面|写在前面)"
)
_METHOD_PREFERENCE = re.compile(
    r"先[^，。]{0,20}(?:验证|小样本|复算|核对|检查|确认|评估)"
    r"[^，。]{0,10}(?:再|然后|才)"
)

_STYLE_TERMS = re.compile(
    r"回复|回答|汇报|报告|周报|日报|总结|摘要|输出|表达|措辞|语气|格式|排版|"
    r"表格|图表|列表|清单|要点|条目|段落|字数|篇幅|结论|结果|答案|来源|引用|"
    r"依据|证据|假设|限制|风险|口径|数字|复算|重算|验算|核验|验证|验收|范围|"
    r"步骤|选项|建议|原因|细节|中文|英文|术语|行话|缩写|客套话|原文|全文|过程|"
    r"隐私|偏好|文档|资料|论文|想法|变化|决策|批准|授权|确认|发布|上线|汇总|"
    r"分类|对比|比较|优先级|结构|顺序|样例|示例|代码|附件|链接|通知|提醒|沟通"
    r"|数据|缺口|不确定|猜测|推断|事实|密码|密钥|凭据|敏感信息|材料|指令|"
    r"简洁|简短|精炼|重点|长段落|长文|长篇大论|废话|编造|瞎编|杜撰|"
    r"正式|客观|礼貌|友好|温和|专业|啰嗦|冗长|繁琐|繁杂"
)
_DIRECTIVE = re.compile(
    r"不要|不能|不得|(?<![特区分告级个识类差性辨鉴])别(?!人|的|处|样|墅|扭|名)|"
    r"勿|不用|禁止|避免|必须|务必|应当|应该|记得|优先|采用|统一|一律|"
    r"始终|控制|限制|保持|需要|都要|不想|尽量|"
    r"(?<![费使作采])用(?=\s*(?:中文|英文|表格|列表|要点|条目|段落|编号|结论|"
    r"数据|图表|口语|书面|简洁|简短|正式|重点))|"
    r"按照?(?=[^，。]{0,12}(?:格式|顺序|结构|要求|模板|标准|口径|中文|英文))|"
    r"只(?:给|写|说|列|保留|用|留)|"
    r"仅(?:给|写|说|列|用|留)|才能|方可|才可"
)
_CONDITIONAL = re.compile(
    r"如果|若|当|遇到|对于|凡是?|只要|只有|除非|一旦|"
    r"在[^，。]{0,20}(?:时|前|后)|[^，。]{1,12}(?:时|的话)[，,]"
)
_CONDITIONAL_ACTION = re.compile(
    r"先|再|才|不要|别|不能|不得|应|要|优先|才能|方可|才可|记得|必须"
)
_SOFT_REQUEST = re.compile(
    r"(?:简短|简洁|正式|直接|清楚|清晰|客观|礼貌|专业|具体|详细|精炼|简单|"
    r"友好|温和)(?:一点|一些|点|些|更好|较好)(?:吧|啊|呀)?\s*[。.!！]?$"
)
_CORRECTION_EFFECT = re.compile(
    r"自然日|工作日|排期|分母|样本范围|复算|"
    r"回复|回答|汇报|报告|周报|日报|总结|摘要|输出|表达|措辞|语气|格式|排版|"
    r"表格|图表|列表|清单|要点|条目|段落|字数|篇幅|结论|结果|答案|来源|引用|"
    r"依据|证据|假设|限制|风险|口径|中文|英文|术语|简洁|简短|精炼|正式|直接|"
    r"口语|书面|礼貌|客观|结构|顺序|控制|不超过|最多|"
    r"^[0-9一二三四五六七八九十两]+(?:点|条|句|段|字|行|项|个)"
)


def _is_negated_before(sentence: str, position: int) -> bool:
    before = sentence[max(0, position - 3):position]
    return bool(re.search(r"(?:没有|没|未|别|不要|勿|避免|不能|不)再?$", before))


def _omission_hit(sentence: str):
    for match in _OMISSION.finditer(sentence):
        if not _is_negated_before(sentence, match.start()):
            return match
    return None


def _correction_ok(sentence: str) -> bool:
    match = _CORRECTION.search(sentence)
    if not match:
        return False
    effect = sentence[match.end():].strip()
    # A bare size constraint such as "改成三点以内" is also an answer rule.
    return bool(effect and _CORRECTION_EFFECT.search(effect))


def _general_rule(sentence: str) -> bool:
    if not _STYLE_TERMS.search(sentence):
        return False
    return bool(
        _DIRECTIVE.search(sentence)
        or (_CONDITIONAL.search(sentence) and _CONDITIONAL_ACTION.search(sentence))
        or _SOFT_REQUEST.search(sentence)
    )


def _hope_is_action(sentence: str) -> bool:
    return bool(re.match(
        r"^(?:我?希望(?:你)?|我想要你)(?:帮我|替我做|查|打开|创建|安排|发送|"
        r"预订|购买|删除|取消|修改|提交|运行|执行|发布|通知|提醒)",
        sentence,
    ))


def _leading_fill(sentence: str) -> str:
    fillers = (
        r"(?:主脑|你好|您好|嗨|嗯+|好的|好|那个|对了|还有|另外|不过|但是|而且|所以|"
        r"总之|说实话|其实|谢谢|多谢|辛苦了|收到|明白了?|知道了?)[，,：:\s]+",
        r"(?:我觉得|我认为|我想说|我建议|建议)[，,：:\s]*",
        r"(?:不行|不对|不好|错了|不是这样)[，,：:\s]+",
        r"(?:请|麻烦你?|劳驾)[，,]?\s*",
        r"(?:你)?(?:要)?(?:请)?(?:记住|记一下|记下来|记着|记录一下|记得)[，,：:\s]*",
        r"(?:以后|今后|往后|未来|从现在(?:起|开始))(?:都|每(?:次)?|一律)?[，,：:\s]*",
        r"(?:下次|每次|平时|日常|通常|一贯|一向|默认)(?:都)?[，,：:\s]*",
        r"(?:我希望|我希望你|你想要|我想要你|我想让你|我要求|要求|希望你?)(?:以后|今后|下次)?[，,：:\s]*",
        r"你(?=以后|今后|下次|每次|别|不要|漏|把|给|先|回复|回答|汇报|报告|要|应该|需要)",
        r"(?:这一版|这个版本|这一轮|这次|此次|本轮|本次|这一回|今天|当前)(?:的)?\s*",
    )
    previous = None
    while previous != sentence:
        previous = sentence
        for pattern in fillers:
            sentence = re.sub(r"^" + pattern, "", sentence).strip()
    return sentence


_EPISODE_CLAUSE = re.compile(
    r"^(?:(?:这次|此次|本轮|本次|今天|当前|这一版|这一回)[^，,。]{0,36})[，,]\s*"
)
_LENGTH_PREFIX = re.compile(
    r"^(?:(?:你)?(?:上次|之前|刚才)?(?:写|说|做)得?(?:太|过于|有点|这么|那么)?(?:长|啰嗦|冗长|啰唆|复杂|详细)"
    r"(?:了|啦|啊|呀)?[，,：:\s]*|"
    r"(?:(?:你的?|这次(?:的)?|这一版(?:的)?|今天(?:的)?|当前(?:的)?|这份|这段|这篇|这个)?"
    r"(?:回复|回答|答案|汇报|报告|输出|内容|文字|总结|摘要))?\s*"
    r"(?:(?:有点|有些|过于|太|这么|那么)(?:长|冗长|啰嗦|啰唆|复杂|详细)(?:了|啦|啊|呀)?|"
    r"不够(?:简洁|简短|精炼)|废话(?:太|有点)?多|写得?(?:太长|太啰嗦))"
    r"(?:了)?[，,：:\s]*)"
)
_SHORT_COMPACT = re.compile(
    r"^(?:请)?(?:精简|简短|简洁|压缩|缩短|少写|短点|短一点)(?:一点|一些|点|些)?$"
)


def _ruleify_omission(sentence: str) -> str:
    for match in _OMISSION.finditer(sentence):
        if _is_negated_before(sentence, match.start()):
            continue
        token = match.group(0)
        if token.startswith("漏") or token.startswith("遗漏"):
            replacement = "不要漏"
        elif "写" in token:
            replacement = "要写"
        elif "提" in token:
            replacement = "要提"
        elif "说明" in token:
            replacement = "要说明"
        elif "附" in token:
            replacement = "要附"
        elif "给" in token:
            replacement = "要给出"
        elif token == "缺少":
            replacement = "要有"
        else:
            replacement = "不要漏"
        prefix = re.sub(r'^(?:上次|刚才|之前)(?:你)?$', '', sentence[:match.start()])
        suffix = re.sub(r'[，,]请?补上[。！!]*$', '', sentence[match.end():])
        return prefix + replacement + suffix
    return sentence


def _ruleify_correction(sentence: str) -> str:
    sentence = re.sub(
        r"^把(.{1,24}?)(?:改成|改为|换成|改用)(.+)$",
        lambda match: match.group(1) + "改为" + match.group(2),
        sentence,
    )
    sentence = re.sub(
        r"^(.{1,16}?)(?:改成|改为|换成|改用)(.+)$",
        lambda match: match.group(1) + "改为" + match.group(2),
        sentence,
    )
    match = re.match(r"^(?:改成|改为)(.+)$", sentence)
    if match:
        rest = match.group(1).strip()
        if _CORRECTION_EFFECT.search(rest):
            if re.match(r"^(?:控制在|限制在|不超过|最多|[0-9一二三四五六七八九十两]+(?:点|条|句|段|字|行|项|个))", rest):
                if re.match(r"^[0-9一二三四五六七八九十两]+(?:点|条|句|段|字|行|项|个)", rest):
                    return "回复控制在" + rest
                return "回复" + rest
            return rest
    return sentence


def _clean_candidate(sentence: str) -> str:
    candidate = sentence.strip().strip("\"'“”‘’「」『』")
    candidate = _leading_fill(candidate)

    # Drop a leading episode-specific clause only when a general rule follows.
    match = _EPISODE_CLAUSE.match(candidate)
    if match and not re.search(r"如果|若|当|遇到|除非|只要|只有|时", match.group(0)):
        rest = candidate[match.end():].strip()
        if rest and (_STABLE.search(rest) or _LENGTH_COMPLAINT.search(match.group(0)) or _OMISSION.search(match.group(0))):
            candidate = rest
            candidate = _leading_fill(candidate)

    had_length = bool(_LENGTH_COMPLAINT.search(candidate))
    if had_length:
        candidate = _LENGTH_PREFIX.sub("", candidate, count=1).strip()
        candidate = _leading_fill(candidate)
        probe = candidate.strip(" \t\r\n，,。.!！；;：:")
        if not probe or _SHORT_COMPACT.fullmatch(probe):
            candidate = "回复更简短"
        elif re.match(r"^(?:控制在|限制在|不超过|最多|[0-9一二三四五六七八九十两]+(?:点|条|句|段|字|行|项|个))", probe):
            candidate = probe
            candidate = "回复" + candidate

    candidate = _ruleify_omission(candidate)
    if _CORRECTION.search(candidate):
        candidate = _ruleify_correction(candidate)
    candidate = _leading_fill(candidate)
    candidate = candidate.strip(" \t\r\n，,。.!！；;：:")
    candidate = re.sub(r"(?:[，,]\s*)?(?:谢谢|多谢|辛苦了|拜托了)$", "", candidate).strip(" ，,。.!！；;：:")
    candidate = re.sub(r"(?<=[\u4e00-\u9fff])(?:吧|哦|噢|哈|啦)$", "", candidate)
    return candidate


def _candidate_from_sentence(sentence: str) -> tuple[str, int]:
    """Return one cleaned rule and a priority score, or an empty pair."""
    if _is_question(sentence) or _DENIAL.search(sentence) or _THIRD_PARTY.search(sentence):
        return "", 0
    stable = bool(_STABLE.search(sentence))
    personal = bool(_PREFERENCE_VERB.search(sentence))
    length = _LENGTH_COMPLAINT.search(sentence)
    omission = _omission_hit(sentence)
    correction = bool(_CORRECTION.search(sentence)) and _correction_ok(sentence)
    conclusion = bool(_CONCLUSION_FIRST.search(sentence))
    general = _general_rule(sentence)
    method = bool(_METHOD_PREFERENCE.search(sentence))
    hope = bool(_HOPE.search(sentence)) and bool(_STYLE_TERMS.search(sentence)) and not _hope_is_action(sentence)
    directive = bool(_DIRECTIVE.search(sentence))

    # A one-off directive is not a reusable preference.  Past-output feedback
    # ("这次太长了"/"这一版漏了来源") is different: it is evidence for a candidate.
    if _ONEOFF.search(sentence) and not (stable or personal):
        if not (length or omission):
            return "", 0
    if _CORRECTION.search(sentence) and not correction and not (length or omission):
        return "", 0

    if stable and not (personal or hope or length or omission or correction or conclusion or general or method or directive or _STYLE_TERMS.search(sentence)):
        return "", 0
    signals = (stable, personal, bool(length), bool(omission), correction, conclusion, general, method, hope)
    if not any(signals):
        return "", 0

    score = 0
    if stable:
        score += 4
    if personal:
        score += 4
    if hope:
        score += 3
    if length:
        score += 3
    if omission:
        score += 3
    if correction:
        score += 3
    if conclusion:
        score += 3
    if general:
        score += 2
    if method:
        score += 2
    if stable and (length or omission or correction or conclusion or general or method):
        score += 1

    candidate = _clean_candidate(sentence)
    if not candidate or len(candidate) < 2 or len(candidate) > MAX_RULE_CHARS:
        return "", 0
    if _contains_sensitive(candidate):
        return "", 0
    return candidate, score


def preference(text) -> str:
    """Extract one short candidate rule from one owner-authored message.

    The result is only a candidate, not a confirmed preference.  Questions,
    denials, attributed speech, one-off directives and sensitive text yield "".
    Conditions and negations are kept; no sentence is concatenated with another.
    """
    if not isinstance(text, str) or not text.strip() or _contains_sensitive(text):
        return ""
    best_text = ""
    best_score = 0
    for sentence in _sentences(text):
        candidate, score = _candidate_from_sentence(sentence)
        if candidate and score > best_score:
            best_text, best_score = candidate, score
    return best_text
