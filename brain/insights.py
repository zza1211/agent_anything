"""Local experience and links. No inference endpoint or background requests."""
import re
from itertools import combinations

from .preferences import _contains_sensitive

TOPICS = {
    '积压排期': ('积压', '排期', '净消化', '每日新增', '消化时间'),
    '模型接入': ('模型接入', '模型配置', '模型鉴权', '模型调用'),
    '验收口径': ('验收线', '退回率', '合格率', '通过率', '验收标准', '验收口径'),
    '分层抽样': ('分层', '分组差异', '抽样', '组间差异'),
    '重复记录': ('去重', '重复记录', '重复数据'),
    '条款抽取': ('条款抽取', '条款提取', '漏抽'),
    '资料核对': ('数据源', '文献引用', '来源核对', '事实核查'),
    '服务部署': ('服务部署', '容器部署', '内网部署', '离线安装'),
}
METHODS = {
    '积压排期': '用每日完成量减去新增量。差值为正时，积压量除以差值向上取整，再单列验收用时。',
    '验收口径': '核对分母和验收线，分组比例按样本数加权，并说明距离达标还差多少。',
    '分层抽样': '先确定分层条件，再检查各组样本量和少数组异常。',
    '重复记录': '先定义唯一标识，再用重复和同名异物两类样例回放。',
    '条款抽取': '先列全对象，再逐个核对参数、原文依据和边界，复测历史漏项。',
    '资料核对': '逐条标明来源版本，区分已核实的事实与假设。',
    '服务部署': '在干净环境复测启动、配置注入、健康检查和重启后的数据持久化。',
    '算术纠错': '独立复算中间值，并把结果代入原式检查。',
    '模型接入': '先核对模型地址、模型名和鉴权状态，再用短消息检查连通性。',
    '运行超时': '先核对已有产物和回执，再缩小单次输入，避免重复提交。',
}


def tags(text):
    found = {name for name, terms in TOPICS.items() if any(x in text for x in terms)}
    found.update(re.findall(r'(?:^|\s)#([\w-]{2,24})(?![\w-])', text))
    if re.search(r'误算|算术错误|计算错误|减法算错', text):
        found.add('算术纠错')
    if '超时' in text:
        found.add('运行超时')
    return found


def lesson(title, detail, status):
    if status not in ('success', 'failure'):
        return []
    text = title + '\n' + detail
    if _contains_sensitive(text):
        return []
    explicit = re.search(r'(?m)^\s*(?:经验|下次|做法|教训)[：:]\s*([^\n]{2,180})', detail)
    result = []
    if explicit:
        result.append((title[:36], explicit[1].strip()))
    for topic in sorted(tags(text)):
        if topic in METHODS:
            result.append((topic, METHODS[topic]))
    if not result and detail:
        action = '可参考的成功记录' if status == 'success' else '复查上次失败原因'
        result.append((title[:36], action + ' · ' + ' '.join(detail.split())[:150]))
    return result[:3]


def opportunities(work, projects):
    names = {p['id']:p['name'] for p in projects}
    entries = []
    for w in work[:240]:
        text = w['title'] + '\n' + w['detail']
        if w['status'] == 'resolved' or _contains_sensitive(text):
            continue
        refs = set(re.findall(r'\bW-\d+\b', text))
        entries.append((names[w['project_id']], f"W-{w['id']}", tags(text), refs, w['status']))
    pairs = {}
    for a,b in combinations(entries,2):
        if a[0] == b[0]:
            continue
        common = sorted(a[2] & b[2])
        links = sorted(a[3] & b[3])
        direct = a[1] in b[3] or b[1] in a[3]
        if not (common or links or direct):
            continue
        key = tuple(sorted((a[0],b[0])))
        score = 5 * direct + 3 * bool(links) + len(common) + int('success' in (a[4],b[4]))
        if key in pairs and pairs[key][0] >= score:
            continue
        reason = '记录有直接引用' if direct else ('共同引用 '+links[0] if links else '共同主题为'+'、'.join(common[:2]))
        suggestion = METHODS.get(next(iter(common), ''), '对照两次工作的前提，核实能否复用已有方法。')
        pairs[key] = (score, dict(projects=[a[0],b[0]], refs=[a[1],b[1]], text=reason+'。'+suggestion))
    return [v[1] for v in sorted(pairs.values(), key=lambda x:-x[0])[:5]]
