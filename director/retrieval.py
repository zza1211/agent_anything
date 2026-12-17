"""Offline retrieval experiment over wholly synthetic Chinese tender clauses.

This module has no file, network, model, or credential dependencies.  Every
clause and query below was written for this deterministic experiment.
"""

import math
import re
import unicodedata
from collections import Counter
from typing import NamedTuple


class _Document(NamedTuple):
    identifier: str
    title: str
    body: str


class _Query(NamedTuple):
    text: str
    target: str


_TOP_K = 1
_BM25_K1 = 1.5
_BM25_B = 0.75

_DOCUMENTS = (
    _Document(
        "C01",
        "机房环境监测",
        "精密空调应维持温度与湿度稳定，并设置漏水感应线；异常时联动告警并保留曲线记录。",
    ),
    _Document(
        "C02",
        "不间断电源",
        "配置在线式 UPS 与蓄电池组，后备供电时间不少于 60 分钟；市电中断时自动切换并记录事件。",
    ),
    _Document(
        "C03",
        "气体灭火系统",
        "消防控制室、配电间和电池间设置烟感与温感探测器，火警确认后启动气体灭火并联动排风。",
    ),
    _Document(
        "C04",
        "出入门禁管理",
        "重要区域实行刷卡加人脸的双因子验证，人员离场后权限立即失效，进出记录保存至少 180 天。",
    ),
    _Document(
        "C05",
        "视频监控留存",
        "高清摄像机覆盖主要通道，录像存储周期不少于 90 天，前端设备通过 NTP 与统一时钟同步。",
    ),
    _Document(
        "C06",
        "网络边界防护",
        "互联网出口部署下一代防火墙，默认拒绝非必要端口，访问策略按业务申请审批并每季度复核。",
    ),
    _Document(
        "C07",
        "日志集中审计",
        "服务器、网络设备和安全设备日志统一汇聚，原始记录不可篡改，在线保存不少于 180 天。",
    ),
    _Document(
        "C08",
        "数据备份与恢复",
        "核心数据库每日增量备份、每周全量备份，重要数据复制到异地灾备中心，每半年开展恢复演练。",
    ),
    _Document(
        "C09",
        "运维通道加密",
        "远程维护须通过 TLS VPN 接入，采用国密算法完成双向身份认证，禁止明文协议穿越边界。",
    ),
    _Document(
        "C10",
        "漏洞扫描与修补",
        "每月开展一次自动化漏洞扫描，高危缺陷在 7 日内完成修补并复测，逾期须提交风险说明。",
    ),
    _Document(
        "C11",
        "运维堡垒机",
        "第三方人员维护核心主机必须经堡垒机跳转，敏感命令实行双人复核，全过程会话录屏保存半年。",
    ),
    _Document(
        "C12",
        "恶意代码防护",
        "办公终端安装防病毒软件，恶意代码库每日更新，检出高危样本后立即断网隔离并上报。",
    ),
    _Document(
        "C13",
        "双路市电与配电",
        "生产机房引入两路独立市电，通过 ATS 自动切换，机柜 PDU 分接不同母线，单路检修不断电。",
    ),
    _Document(
        "C14",
        "温湿度告警阈值",
        "机房温度保持在 18 至 27 摄氏度，相对湿度维持在 35% 至 65%，越限后五分钟内短信通知值班员。",
    ),
    _Document(
        "C15",
        "访客预约与陪同",
        "外来访客须提前一日在线预约，经被访部门审批后领取临时证，进入机房全程由接待人员陪同。",
    ),
    _Document(
        "C16",
        "数据脱敏",
        "测试环境不得直接使用生产数据，姓名、手机号和证件号码须完成遮蔽替换，避免恢复原值。",
    ),
    _Document(
        "C17",
        "接口访问控制",
        "开放 API 须先登记用途，采用令牌鉴权并按调用方限流，超限请求返回拒绝码且记录审计日志。",
    ),
    _Document(
        "C18",
        "终端准入检查",
        "个人电脑接入内网前须通过补丁、杀毒和口令检查，不合规终端进入隔离区整改，复查通过后放行。",
    ),
    _Document(
        "C19",
        "用户身份认证",
        "管理后台启用统一身份认证，管理员须使用动态口令加数字证书登录，连续五次失败锁定账号。",
    ),
    _Document(
        "C20",
        "资产台账管理",
        "所有信息设备应粘贴唯一资产标签，新增、调拨和报废在三个工作日内登记，季度盘点账实差异。",
    ),
    _Document(
        "C21",
        "故障报修响应",
        "一般故障 30 分钟内响应、4 小时内到场；重大故障 15 分钟内响应，备件从本地库房调拨。",
    ),
    _Document(
        "C22",
        "入侵检测与告警",
        "核心交换机旁路镜像流量接入入侵检测平台，发现攻击特征后立即阻断并通知安全值班人员。",
    ),
    _Document(
        "C23",
        "系统变更审批",
        "生产系统变更须提交回退方案，经变更负责人批准并在维护窗口实施，结束后两小时内验证业务。",
    ),
    _Document(
        "C24",
        "数据导出管控",
        "批量导出客户明细须说明用途并经部门负责人审批，文件加密后通过专用通道传送，禁止上传网盘。",
    ),
    _Document(
        "D01", "机房空调巡检",
        "每日检查精密空调过滤网与排水管，发现滤网积尘应清洗，巡检结果录入维护工单。",
    ),
    _Document(
        "D02", "市电切换测试",
        "每季度模拟市电断电，检查 ATS 切换时间与发电机启动情况，测试后恢复双路供电。",
    ),
    _Document(
        "D03", "消防排烟风机",
        "消防排烟风机由消防控制室远程启动，排烟阀开启后应将信号反馈至消防主机，厨房油烟管道另行清洗。",
    ),
    _Document(
        "D04", "门禁卡补办流程",
        "员工遗失门禁卡应及时挂失，填写补办申请后领取新卡，旧卡在系统中注销，补办期间由前台发放访客临时证。",
    ),
    _Document(
        "D05", "录像机存储扩容",
        "录像机硬盘按容量滚动覆盖，扩容时保留原有阵列配置，录像文件导出须审批并登记。",
    ),
    _Document(
        "D06", "互联网入口带宽",
        "互联网入口链路按峰值流量扩容，出口带宽按月统计，网络访问策略变更须提出申请并登记工单。",
    ),
    _Document(
        "D07", "设备台账留存",
        "设备维修记录应录入资产台账，原始凭证按月装订，离线保存三年，销毁须审批。",
    ),
    _Document(
        "D08", "数据库备份窗口",
        "数据库备份任务安排在业务低峰期，全量备份期间限制报表查询，完成后校验文件校验和并归档。",
    ),
    _Document(
        "D09", "远程维护审批",
        "远程维护须先提交申请，由运维负责人批准后开放临时账号，维护结束立即注销并归档操作记录。",
    ),
    _Document(
        "D10", "漏洞台账管理",
        "漏洞发现后应登记台账并评估业务影响，重大漏洞提交整改计划，延期修复须说明原因。",
    ),
    _Document(
        "D11", "主机维护登记",
        "主机维护前须通知业务人员并填写操作单，普通命令由维护人员直接执行，操作完成后电话确认。",
    ),
    _Document(
        "D12", "终端补丁更新",
        "办公终端每月检查系统补丁，重启前提示保存文件，更新失败时可回退到上一个稳定版本。",
    ),
    _Document(
        "E01", "配电检修计划",
        "配电室年度检修须提前发布停电通知，倒闸操作使用工作票，检修结束后核对相位并逐路恢复供电。",
    ),
    _Document(
        "E02", "机房温度记录",
        "机房每日抄录温度与湿度，月度汇总能耗报表，发现空调滤网堵塞后安排清洗并登记维护工单。",
    ),
    _Document(
        "E03", "访客登记说明",
        "访客到达前台后出示证件，填写来访登记表并领取访客证，由接待人员引导至会议室，不得自行进入办公区。",
    ),
    _Document(
        "E04", "测试数据申请",
        "测试数据由业务部门提出申请，说明字段范围和使用期限，经数据用户负责人批准后从生产库抽取并归档。",
    ),
    _Document(
        "E05", "接口日志统计",
        "接口网关每小时统计调用次数并生成容量报表，异常调用由值班人员登记，日志保存三十天。",
    ),
    _Document(
        "E06", "办公电脑补丁安装",
        "办公电脑下班前自动安装系统补丁，安装完成后提示重启，连续三次失败转人工处理并登记设备编号。",
    ),
    _Document(
        "E07", "后台账号权限",
        "后台账号按岗位授予最小权限，离岗人员账号立即停用，每季度复核授权清单并清理长期未登录账号。",
    ),
    _Document(
        "E08", "资产盘点计划",
        "资产管理员每年组织盘点，核对标签与实物位置，盘盈盘亏形成报告，差异经财务负责人审批后调整账面。",
    ),
    _Document(
        "E09", "故障工单归档",
        "故障处理完毕须填写原因和解决步骤，工单经值班长审核后归档，月度统计重复故障并制定预防措施。",
    ),
    _Document(
        "E10", "交换机端口巡检",
        "交换机端口每月检查错包与光衰，空闲端口及时关闭，堆叠链路异常时由值班人员切换至备用设备。",
    ),
    _Document(
        "E11", "生产发布流程",
        "生产发布前完成代码评审与测试报告，发布过程按步骤执行，失败后优先恢复服务，发布结果通知项目负责人。",
    ),
    _Document(
        "E12", "客户资料归档",
        "客户资料按年度整理归档，纸质合同由档案管理员登记保管，查阅须填写申请单，复制件盖章后交回。",
    ),
)

_DEV_QUERIES = (
    _Query("空调漏水如何及时报警", "C01"),
    _Query("市电断了以后电池能撑多久", "C02"),
    _Query("感烟探头发现火情后如何启动灭火并排风", "C03"),
    _Query("忘带门禁卡还能刷脸进机房吗", "C04"),
    _Query("摄像头录像保存三个月，时钟怎么校准", "C05"),
    _Query("外网入口只开放必要端口，策略多久审一次", "C06"),
    _Query("设备日志集中存放，原始记录不能改动要留多久", "C07"),
    _Query("数据库每天增量备份，异地副本半年怎么验证能恢复", "C08"),
    _Query("远程运维走什么加密隧道，能不能明文传", "C09"),
    _Query("扫出高危缺陷后几天内要补好并复查", "C10"),
    _Query("外部工程师登录主机要两人确认并录屏吗", "C11"),
    _Query("电脑中病毒后要立刻断网隔离吗，病毒库多久升级", "C12"),
)

_CONFIRM_QUERIES = (
    _Query("两路市电切换时怎样保证机柜不停电", "C13"),
    _Query("计算机房温度湿度超标，值班人员多久能收到短信", "C14"),
    _Query("来宾进机房前要提前一天预约并由谁陪着", "C15"),
    _Query("测试库不能照搬生产数据，姓名手机号怎样隐藏", "C16"),
    _Query("API 调得太频繁会不会被拦截，怎么确认调用方身份", "C17"),
    _Query("私人电脑连内网前，补丁和杀毒不合格会怎么处理", "C18"),
    _Query("后台管理员登录要动态口令和证书吗，输错几次会锁住", "C19"),
    _Query("设备调走报废后几天内改台账，资产标签怎么核对", "C20"),
    _Query("普通故障多久到现场，重大故障的备件从哪里拿", "C21"),
    _Query("交换机流量复制给检测平台，发现攻击后能自动拦截吗", "C22"),
    _Query("上线改动要有回退计划吗，完成后多久做业务验证", "C23"),
    _Query("导出大量客户资料要谁批准，文件通过什么途径发送", "C24"),
)

_SYNONYM_GROUPS = (
    ("蓄电池", "电池", "电池组"),
    ("摄像头", "摄像机", "摄像探头"),
    ("漏洞", "缺陷", "弱点"),
    ("修补", "修复", "打补丁"),
    ("门禁", "出入控制", "访问控制"),
    ("日志", "审计记录", "操作留痕"),
    ("备份", "副本", "备份件"),
    ("恢复", "还原", "复原"),
    ("加密", "密文", "加密保护"),
    ("病毒", "恶意代码", "恶意软件"),
    ("告警", "报警", "预警"),
    ("认证", "鉴别", "验证身份"),
    ("演练", "演习", "操练"),
    ("切换", "倒换", "转换"),
    ("审批", "批准", "审核"),
    ("脱敏", "去标识化", "匿名化"),
    ("限流", "流量限制", "速率限制"),
    ("资产", "财物", "设备资产"),
    ("故障", "失效", "异常"),
    ("培训", "授课", "教学"),
    ("接口", "API", "应用程序接口"),
    ("预约", "预订", "预定"),
    ("双人复核", "双人确认", "双授权"),
    ("刷脸", "人脸识别", "人脸"),
    ("校准", "对时", "同步"),
    ("来宾", "访客", "外来访客"),
    ("陪同", "陪着", "接待陪同"),
    ("隐藏", "遮蔽", "脱敏"),
    ("普通", "一般", "常规"),
    ("现场", "到场", "现场处理"),
    ("拦截", "阻断", "拒绝"),
    ("批量", "大量", "成批"),
    ("批准", "审批", "核准"),
    ("资料", "明细", "材料"),
    ("发送", "传送", "传输"),
    ("途径", "通道", "路径"),
    ("调走", "调拨", "转移"),
    ("计划", "方案", "规划"),
    ("上线", "发布", "投产"),
    ("改动", "变更", "修改"),
    ("电脑", "终端", "计算机"),
    ("病毒库", "恶意代码库", "特征库"),
    ("杀毒", "防病毒", "反病毒"),
    ("外部", "第三方", "外来"),
    ("两人", "双人", "双岗"),
    ("确认", "复核", "核验"),
)

_DOMAIN_TERMS = (
    "机房", "环境", "监测", "精密", "空调", "温度", "湿度", "温湿度",
    "漏水", "感应线", "曲线", "记录", "告警", "报警", "通知", "短信",
    "值班员", "值班", "持续", "稳定", "异常", "阈值", "超标", "越限",
    "摄氏度", "相对", "保持", "不间断", "电源", "在线式", "蓄电池",
    "电池", "电池组", "后备", "供电", "时间", "市电", "中断", "自动",
    "切换", "事件", "双路", "配电", "机柜", "母线", "检修", "不断电",
    "停电", "两路", "独立", "生产", "气体", "灭火", "消防", "控制室",
    "配电间", "电池间", "烟感", "温感", "感烟", "探测器", "探头",
    "火警", "火情", "确认", "启动", "排风", "排烟", "联动", "防火",
    "出入", "门禁", "管理", "重要", "区域", "刷卡", "人脸", "双因子",
    "验证", "人员", "离场", "离职", "权限", "失效", "进出", "摄像",
    "摄像机", "摄像头", "视频", "监控", "留存", "高清", "录像", "存储",
    "周期", "前端", "设备", "时钟", "同步", "校准", "通道", "主要",
    "覆盖", "网络", "边界", "防护", "互联网", "外网", "出口", "入口",
    "部署", "下一代", "防火墙", "默认", "拒绝", "非必要", "必要",
    "开放", "端口", "访问", "策略", "业务", "申请", "审批", "季度",
    "复核", "审计", "日志", "集中", "服务器", "安全", "统一", "汇聚",
    "存放", "原始", "不可篡改", "改动", "保存", "在线", "每天", "每日",
    "每周", "增量", "全量", "备份", "恢复", "副本", "数据库", "核心",
    "数据", "复制", "异地", "灾备", "中心", "半年", "演练", "运维",
    "远程", "维护", "加密", "隧道", "远程运维", "接入", "国密", "算法",
    "双向", "身份", "认证", "明文", "协议", "穿越", "远程维护", "每月",
    "自动化", "漏洞", "扫描", "高危", "缺陷", "修补", "补丁", "修复",
    "复测", "复查", "逾期", "风险", "说明", "堡垒机", "跳板机", "第三方",
    "工程师", "外部", "主机", "跳转", "敏感", "命令", "双人", "全程",
    "会话", "录屏", "恶意", "代码", "病毒", "防病毒", "杀毒", "终端",
    "办公", "电脑", "软件", "病毒库", "代码库", "更新", "升级", "检出",
    "样本", "断网", "隔离", "上报", "测试", "环境", "数据", "姓名",
    "手机号", "手机", "证件", "号码", "遮蔽", "隐藏", "替换", "脱敏",
    "原值", "标签", "资产", "台账", "清单", "粘贴", "新增", "调拨",
    "报废", "登记", "盘点", "账实", "差异", "接口", "登记", "用途",
    "令牌", "鉴权", "调用方", "限流", "超限", "请求", "返回", "拒绝码",
    "调用", "拦截", "管理后台", "后台", "管理员", "登录", "动态口令",
    "口令", "数字证书", "证书", "失败", "锁定", "账号", "故障", "一般",
    "普通", "响应", "到场", "现场", "重大", "备件", "本地", "库房",
    "入侵", "检测", "流量", "镜像", "交换机", "旁路", "平台", "攻击",
    "特征", "阻断", "变更", "系统", "提交", "回退", "方案", "负责人",
    "批准", "维护窗口", "实施", "结束", "客户", "明细", "部门", "批量",
    "导出", "文件", "专用", "传送", "发送", "上传", "网盘", "大量",
    "资料", "途径", "外来", "访客", "来访", "来宾", "提前", "预约",
    "领取", "临时证", "接待", "陪同", "条件", "工作", "工作日", "小时",
    "分钟", "次数", "需要", "完成", "放行", "整改", "不合规", "频繁",
    "身份认证", "访问控制", "资产管理", "恶意代码", "保密", "口令",
)

_DOMAIN_TERM_SET = frozenset(_DOMAIN_TERMS)
_MAX_DOMAIN_TERM_LENGTH = max(map(len, _DOMAIN_TERMS))
_STOP_CHARS = frozenset("的了和及与并在为或须应需将按由对可等其之也即则于上内后前中时有要并且个次第条项")
_RUN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_SEPARATOR_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")

_SPACES = {
    "tokenizer": ("char_bigram", "domain_word", "hybrid"),
    "expansion": ("none", "synonyms"),
    "title_weight": (1, 3),
}
_BASELINE = {
    "tokenizer": "char_bigram",
    "expansion": "none",
    "title_weight": 1,
}
_PARAMETER_NAMES = ("tokenizer", "expansion", "title_weight")

SPEC = {
    "name": "synthetic_tender_clause_retrieval",
    "description": (
        "在全部虚构合成、非真实的中文招标技术条款上演示离线 BM25 检索和 Top-1 命中率。"
        "参数 tokenizer 取 char_bigram、domain_word 或 hybrid（字二元组、领域词最长匹配或混合切分）；"
        "expansion 取 none 或 synonyms（关闭或启用内置同义词扩展）；"
        "title_weight 取 1 或 3（标题词频相对正文的权重）；"
        "split 仅接受 dev 或 confirm。不调用模型、网络或真实文档。"
    ),
    "space": {name: list(values) for name, values in _SPACES.items()},
    "baseline": dict(_BASELINE),
    "metric": "Top-1 命中率（Recall@1，score=hits/total）",
    "direction": "max",
}


def _normalise(text: str) -> str:
    normalised = unicodedata.normalize("NFKC", text).casefold()
    return _SEPARATOR_RE.sub(" ", normalised).strip()


def _char_tokens(normalised: str) -> list[str]:
    tokens: list[str] = []
    for run in _RUN_RE.findall(normalised):
        if run[0].isascii():
            tokens.append("c:" + run)
        elif len(run) == 1:
            tokens.append("c:" + run)
        else:
            tokens.extend("c:" + run[index:index + 2] for index in range(len(run) - 1))
    return tokens


def _word_tokens(normalised: str) -> list[str]:
    tokens: list[str] = []
    for run in _RUN_RE.findall(normalised):
        if run[0].isascii():
            tokens.append("w:" + run)
            continue
        position = 0
        while position < len(run):
            longest = min(_MAX_DOMAIN_TERM_LENGTH, len(run) - position)
            matched = ""
            for length in range(longest, 1, -1):
                candidate = run[position:position + length]
                if candidate in _DOMAIN_TERM_SET:
                    matched = candidate
                    break
            if matched:
                tokens.append("w:" + matched)
                position += len(matched)
            else:
                character = run[position]
                if character not in _STOP_CHARS:
                    tokens.append("w:" + character)
                position += 1
    return tokens


def _tokenise(text: str, tokenizer: str) -> list[str]:
    normalised = _normalise(text)
    if tokenizer == "char_bigram":
        return _char_tokens(normalised)
    if tokenizer == "domain_word":
        return _word_tokens(normalised)
    return _char_tokens(normalised) + _word_tokens(normalised)


def _expanded_query(text: str, expansion: str) -> str:
    if expansion == "none":
        return text
    compact = _normalise(text).replace(" ", "")
    additions: list[str] = []
    for group in _SYNONYM_GROUPS:
        if any(_normalise(term).replace(" ", "") in compact for term in group):
            additions.extend(group)
    if not additions:
        return text
    return text + " " + " ".join(dict.fromkeys(additions))


def _rank(
    query_text: str,
    *,
    tokenizer: str,
    expansion: str,
    title_weight: int,
) -> tuple[str, ...]:
    query_tokens = _tokenise(_expanded_query(query_text, expansion), tokenizer)
    query_terms = sorted(set(query_tokens))

    indexed: list[tuple[str, Counter[str], int]] = []
    for document in _DOCUMENTS:
        counts = Counter(_tokenise(document.body, tokenizer))
        title_counts = Counter(_tokenise(document.title, tokenizer))
        if title_counts:
            counts.update({token: title_weight * count for token, count in title_counts.items()})
        indexed.append((document.identifier, counts, sum(counts.values())))

    if not indexed:
        return ()
    total_documents = len(indexed)
    average_length = sum(length for _, _, length in indexed) / total_documents
    document_frequencies = Counter(
        token for _, counts, _ in indexed for token in counts
    )
    scores: dict[str, float] = {}
    for identifier, counts, length in indexed:
        score = 0.0
        for term in query_terms:
            term_frequency = counts.get(term, 0)
            if not term_frequency:
                continue
            document_frequency = document_frequencies[term]
            inverse_document_frequency = math.log(
                1.0
                + (total_documents - document_frequency + 0.5)
                / (document_frequency + 0.5)
            )
            length_ratio = length / average_length if average_length else 1.0
            denominator = term_frequency + _BM25_K1 * (
                1.0 - _BM25_B + _BM25_B * length_ratio
            )
            score += (
                inverse_document_frequency
                * term_frequency
                * (_BM25_K1 + 1.0)
                / denominator
            )
        scores[identifier] = score
    ordered = sorted(scores, key=lambda identifier: (-scores[identifier], identifier))
    return tuple(ordered[:_TOP_K])


def _evidence(params: dict[str, object], hits: int, total: int) -> str:
    tokenizer_note = {
        "char_bigram": "字二元组保留连续字面",
        "domain_word": "领域词最长匹配压缩词项",
        "hybrid": "字二元组与领域词并行计分",
    }[params["tokenizer"]]
    expansion_note = (
        "同义扩展增加近义词项覆盖与碰撞"
        if params["expansion"] == "synonyms"
        else "关闭同义扩展"
    )
    weight_note = "标题三倍加权" if params["title_weight"] == 3 else "标题与正文等权"
    if hits == total:
        outcome = "全部查询排在首位，排序信号较充分"
    elif hits * 4 >= total * 3:
        outcome = "多数查询排在首位，个别表述仍有词面错配"
    elif hits * 2 >= total:
        outcome = "约半数查询排在首位，词项覆盖或排序不足"
    else:
        outcome = "多数查询未排在首位，词面信号稀疏"
    return (
        f"{tokenizer_note}、{expansion_note}、{weight_note}；"
        f"Top-1 命中 {hits}/{total}，{outcome}。"
    )


def evaluate(params: dict, split: str) -> dict:
    """Run the fixed retrieval experiment and return aggregate evidence."""
    if type(split) is not str or split not in ("dev", "confirm"):
        raise ValueError("split 必须是 dev 或 confirm")
    if not isinstance(params, dict):
        raise ValueError("params 必须是字典")
    if set(params) != set(_PARAMETER_NAMES):
        raise ValueError("params 必须且只能包含 tokenizer、expansion、title_weight")

    tokenizer = params["tokenizer"]
    expansion = params["expansion"]
    title_weight = params["title_weight"]
    if type(tokenizer) is not str or tokenizer not in _SPACES["tokenizer"]:
        raise ValueError("tokenizer 必须是 char_bigram、domain_word 或 hybrid")
    if type(expansion) is not str or expansion not in _SPACES["expansion"]:
        raise ValueError("expansion 必须是 none 或 synonyms")
    if type(title_weight) is not int or title_weight not in _SPACES["title_weight"]:
        raise ValueError("title_weight 必须是整数 1 或 3")

    validated = {
        "tokenizer": tokenizer,
        "expansion": expansion,
        "title_weight": title_weight,
    }
    queries = _DEV_QUERIES if split == "dev" else _CONFIRM_QUERIES
    hits = 0
    for query in queries:
        if query.target in _rank(query.text, **validated):
            hits += 1
    total = len(queries)
    return {
        "score": hits / total,
        "hits": hits,
        "total": total,
        "evidence": _evidence(validated, hits, total),
    }
