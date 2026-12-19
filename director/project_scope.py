"""Bind a named project to one immutable Git tree and one chat authorization."""
import argparse
from pathlib import Path, PurePosixPath
import re
import subprocess

from . import chief_runtime, indexer, profile, recent_git
from .state import encode, require
from .team_worker import digest, read_json, write_json


def prepare(home, root, folder, alias, edit, tests, deps, request_id=None, acceptance=None, discover=False):
    root = root.resolve(strict=True)
    require(re.fullmatch(r'[\w-]{2,50}', alias), '项目别名不合法')
    require(folder=='.' or folder and '\\' not in folder and not folder.startswith('/') and
            all(re.fullmatch(r'[.\w-]+', n) and n not in ('.', '..') for n in folder.split('/')),
            '需指定仓库内相对模块目录')
    exe = recent_git._find_git()
    require(exe, '未安装 Git')
    def git(*args):
        return subprocess.check_output([exe, '-c', 'core.fsmonitor=false', '-c', 'advice.graftFileDeprecated=false',
                                        '-C', str(root), *args],
                                       env=recent_git._minimal_env(exe), timeout=15)

    require(Path(git('rev-parse', '--show-toplevel').decode().strip()).resolve() == root, '请指定 Git 根目录')
    rev = git('rev-parse', 'HEAD').decode().strip()
    if discover:
        require(not (edit or tests or deps), '目录授权和逐文件授权不能混用')
        tree = rev if folder=='.' else rev+':'+folder
        records = git('ls-tree','-z',tree).split(b'\0')
        edit, tests = [], []
        for row in records:
            header, _, raw = row.partition(b'\t')
            if not header.startswith((b'100644 blob ',b'100755 blob ')) or not raw.endswith(b'.py'):
                continue
            name = raw.decode('utf8')
            require(not re.search(r'(?i)secret|credential|password|private|settings|config|token|api_key',name),
                    '目录可能包含私有配置，请使用逐文件授权')
            (tests if name.startswith('test_') else edit).append(name)
    names = edit + tests + deps
    require(edit and tests and len(names) == len({n.casefold() for n in names}) <= 80 and
            all(re.fullmatch(r'[a-zA-Z_]\w*\.py', n) for n in names) and
            all(n.startswith('test_') for n in tests) and
            not any(n.startswith('test_') for n in edit) and
            not {'test_director_probe.py','test_director_audit.py','test_director_gate.py'}.intersection(names), '模块白名单无效')
    files = {}
    for name in names:
        rel = str(PurePosixPath(folder) / name)
        row = git('ls-tree', rev, '--', rel)
        require(row.startswith((b'100644 blob ', b'100755 blob ')), '仓库文件缺失或非普通文件')
        blob = row.split()[2].decode()
        require(int(git('cat-file', '-s', blob)) <= 400000, '文件超限')
        value = git('cat-file', 'blob', blob).decode('utf8')
        require('\0' not in value and not indexer.SECRET.search(value), '文件包含疑似敏感内容')
        files[name] = value
    require(sum(len(s.encode()) for s in files.values()) <= 2000000, '快照过大')
    snap = dict(alias=alias, rev=rev, folder=folder, files=files, edit=edit, tests=tests,
                route=list(profile.provider()))
    if acceptance is not None:
        code = acceptance.read_text(encoding='utf8')
        require(0 < len(code) <= 20000 and not indexer.SECRET.search(code), '验收测试无效')
        snap['acceptance'] = code
    key = digest(snap)
    base = home/'team-work'/'snapshots'
    base.mkdir(exist_ok=True, parents=True)
    write_json(base/(key+'.json'), snap)
    write_json(home/'project-grant.json', dict(alias=alias, snapshot=key, request_id=request_id))
    return key


def snapshot(spool, key):
    require(isinstance(key, str) and re.fullmatch('[a-f0-9]{64}', key), '项目编号不合法')
    snap = read_json(spool/'snapshots'/(key+'.json'))
    require(digest(snap) == key and snap['route'] == list(profile.provider()), '快照或模型路由发生变化')
    return snap


def authorization(home, message, nonce):
    path = home/'project-grant.json'
    if path.is_file():
        grant = read_json(path)
        if (grant.get('request_id') in (None, nonce)
                and re.search(r'(?<![A-Za-z0-9_-])'+re.escape(grant['alias'])+r'(?![A-Za-z0-9_-])', message)):
            return dict(alias=grant['alias'], snapshot=grant['snapshot'])
    return None


class Research:
    """Keep a bounded, deduplicated evidence set for the final response."""
    def __init__(self, snap, trace):
        self.snap = snap
        self.trace = trace
        self.lines = {}
        self.known = set()
        self.growing = True
        self.repeated = False
        self.finishing = False

    def invoke(self, name, args):
        value = browse(self.snap, name, args, self.trace)
        key = digest(value)
        self.repeated |= key in self.known
        if name == 'read_code' and isinstance(value, str):
            target = self.lines.setdefault(args['file'], {})
            for raw in value.splitlines():
                number, _, line = raw.partition(' ')
                if number.isdigit():
                    self.growing |= int(number) not in target
                    target[int(number)] = line
        elif name == 'find_code' and isinstance(value, list):
            for hit in value:
                filename, _, row = hit.partition(':')
                self.growing |= int(row.partition(' ')[0]) not in self.lines.get(filename, {})
        self.known.add(key)
        return value

    def respond(self, route, messages, tools, usage, *, worker=False):
        spent = sum(u.get('total_tokens',0) for u in usage)
        read = any(self.lines.get(f) for f in self.snap['edit'])
        if spent > 120000:
            raise ValueError('本次项目会话超过保护预算，已停止继续请求模型')
        self.finishing |= (read and self.repeated and not self.growing) or spent >= 50000
        self.growing = self.repeated = False
        if self.finishing:
            if worker:
                # Reset the tool loop without discarding source or validation feedback.
                evidence = {name:'\n'.join(f'{n} {rows[n]}' for n in sorted(rows)) for name,rows in self.lines.items()}
                feedback = [m['content'] for m in messages[2:] if m['role']=='user']
                messages = [messages[0],dict(role='user',content=encode(dict(
                    request=messages[1]['content'], evidence=evidence, corrections=feedback)))]
            hint = '本轮已结束检索。仅依据已有证据输出严格 JSON 文本，禁止再调用函数。明确写出所做判断。'
            return chief_runtime.complete(route, messages+[dict(role='user',content=hint)], [])
        return complete(route,messages,tools,usage)


def complete(route, messages, tools, usage):
    try:
        return chief_runtime.complete(route, messages, tools)
    except chief_runtime.InvalidTool as exc:
        usage.append(exc.usage)
        hint = '上一次的工具请求无效，未执行。可用只读工具仅有 '+', '.join(t['name'] for t in tools)
        hint += '。若已获得足够信息，直接用普通文本输出最终 JSON，禁止把交付或派工当作函数调用。'
        return chief_runtime.complete(route, messages+[dict(role='user',content=hint)], tools)


def tool(name, description, args):
    return dict(name=name, description=description, parameters=dict(type='object',
                properties={k:dict(type=v) for k,v in args.items()}, required=list(args), additionalProperties=False))


TOOLS = [
    tool('list_project', '列出授权项目的目录、版本、可阅读模块和可编辑范围', {}),
    tool('find_code', '按字面量查找相关源码与测试，返回文件名和行号', {'query':'string'}),
    tool('read_code', '从指定文件的第 start 行开始看 count 行，单次上限 110 行',
         {'file':'string','start':'integer','count':'integer'}),
]


def browse(snap, name, args, trace):
    files = {f:snap['files'][f] for f in snap['edit'] + snap['tests']}
    if name == 'list_project':
        trace.append(dict(tool=name))
        return dict(directory=snap['folder'], commit=snap['rev'], editable=snap['edit'],
                    tests=snap['tests'], lines={f:len(s.splitlines()) for f,s in files.items()})
    if name == 'find_code':
        q = args.get('query')
        if not isinstance(q, str) or not 1 <= len(q) <= 80:
            return dict(error='请用短关键词')
        trace.append(dict(tool=name, query=q))
        return [f'{f}:{i} {line[:170]}' for f,s in files.items() for i,line in enumerate(s.splitlines(),1)
                if q.lower() in line.lower()][:28]
    f, start, n = (args.get(k) for k in ('file','start','count'))
    if name != 'read_code' or f not in files or type(start) != int or type(n) != int or min(start,n) < 1:
        return dict(error='请先 list_project 核对文件名和行号')
    lines = files[f].splitlines()[start-1:start-1+min(n,110)]
    if lines:
        trace.append(dict(tool=name, file=f, start=start, count=len(lines)))
    return '\n'.join(f'{i} {line}' for i,line in enumerate(lines,start))[:9500]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('home', type=Path)
    cli.add_argument('root', type=Path)
    cli.add_argument('folder')
    cli.add_argument('alias')
    cli.add_argument('--discover', action='store_true', help='授权该层全部 Python 模块，自动识别 test_*.py')
    cli.add_argument('--edit', nargs='+', default=[])
    cli.add_argument('--tests', nargs='+', default=[])
    cli.add_argument('--deps', nargs='*', default=[])
    cli.add_argument('--acceptance', type=Path, help='独立的本机验收模块，禁止作为模型输入')
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument('--request-id')
    group.add_argument('--allow-chat', action='store_true', help='持续允许在聊天中点名此快照并交办')
    opts = vars(cli.parse_args())
    opts.pop('allow_chat')
    print(prepare(**opts))
