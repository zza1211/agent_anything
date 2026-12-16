"""Run OpenCode v1 on a disposable copy of one operator-selected project."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

from .model import ModelError
from .oc_events import parse_events

SKIP = {'node_modules', '__pycache__', 'venv', 'target', 'dist', 'build', 'coverage',
        'credentials.json', 'secrets.json', 'auth.json', 'opencode.json', 'opencode.jsonc'}
SUFFIXES = ('.pem','.key','.pfx','.p12','.pyc','.env','.sqlite','.sqlite3','.db','.log')
MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 5000


def excluded(path):
    name = path.name.lower()
    return name.startswith('.') or name in SKIP or name.endswith(SUFFIXES)


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,'st_file_attributes',0) & 0x400)


def snapshot(root, target=None):
    """Hash the exact regular files exposed to this run, skipping links and local settings."""
    entries = {}
    total = 0
    def inaccessible(error):
        raise error
    for base, dirs, names in os.walk(root,followlinks=False,onerror=inaccessible):
        folder = Path(base)
        dirs[:] = [d for d in dirs if not excluded(folder/d) and not linked(folder/d)]
        for name in names:
            path = folder/name
            if excluded(path) or linked(path) or not path.is_file():
                continue
            total += path.stat().st_size
            if len(entries)>=MAX_FILES or total>MAX_BYTES:
                raise ModelError('执行目录过大，请单独指定需要处理的子项目（最多 5000 个文件、64 MiB）')
            rel = path.relative_to(root)
            if target is not None:
                dest = target/rel
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(path,dest)
                path = dest
            with path.open('rb') as f:
                entries[rel] = hashlib.file_digest(f,'sha256').digest()
    return entries


def publish_changes(root, staged, before, changes, applied):
    # Do not overwrite edits made by a human while the model was running.
    for rel in changes:
        dest = root/rel
        if not dest.resolve().is_relative_to(root) or any(
                os.path.lexists(root/p) and linked(root/p) for p in (rel,*rel.parents)):
            raise ModelError('目标含链接或超出工作区，未写回')
        if rel in before:
            if not dest.is_file():
                raise ModelError('目标已移动，未写回')
            with dest.open('rb') as f:
                if hashlib.file_digest(f,'sha256').digest()!=before[rel]:
                    raise ModelError('原文件已变化，未写回，请重新执行')
        elif os.path.lexists(dest):
            raise ModelError('新文件与现有路径冲突，未写回')
    for rel in changes:
        dest = root/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as tmp:
            temp = Path(tmp.name)
        try:
            shutil.copy2(staged/rel,temp)
            if rel in before:
                shutil.copymode(dest,temp)
            temp.replace(dest)
            applied.append(rel.as_posix())
        finally:
            temp.unlink(missing_ok=True)


def environment(home):
    allowed = {'PATH','SYSTEMROOT','WINDIR','SYSTEMDRIVE','COMSPEC','PATHEXT','LANG','LC_ALL','SSL_CERT_FILE'}
    env = {k:v for k,v in os.environ.items() if k.upper() in allowed}
    for key in ('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','TMPDIR','OPENCODE_TEST_HOME'):
        env[key] = str(home)
    for key in ('CONFIG','CACHE','DATA','STATE'):
        env['XDG_'+key+'_HOME'] = str(home/key.lower())
    for flag in ('AUTOUPDATE','SHARE','CLAUDE_CODE','PROJECT_CONFIG','MODELS_FETCH',
                 'EXTERNAL_SKILLS','DEFAULT_PLUGINS','LSP_DOWNLOAD'):
        env['OPENCODE_DISABLE_'+flag] = '1'
    return env


def cli_config(worker):
    provider = dict(npm='@ai-sdk/openai-compatible',name='Intranet',
                    options=dict(baseURL=worker.base_url.rstrip('/'),apiKey=worker.api_key),
                    models={worker.model:dict(name=worker.model,tool_call=True)})
    permission = {'*':'deny','read':'allow','glob':'allow','grep':'allow',
                  'edit':'allow' if worker.mode=='edit' else 'deny','external_directory':'deny'}
    return dict(provider={'portable':provider},enabled_providers=['portable'],permission=permission,
                lsp=False,formatter=False,share='disabled',autoupdate=False)


def process(argv, cwd, env, data, timeout):
    opts = {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {'start_new_session':True}
    with tempfile.TemporaryFile() as out, subprocess.Popen(
            argv,cwd=cwd,env=env,stdin=subprocess.PIPE,stdout=out,stderr=subprocess.DEVNULL,**opts) as proc:
        try:
            proc.communicate(input=data,timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name=='nt':
                try:
                    subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/taskkill.exe'),
                                    '/T','/F','/PID',str(proc.pid)],capture_output=True,timeout=5,**opts)
                except (OSError,subprocess.TimeoutExpired):
                    pass
                proc.kill()
            else:
                try:
                    os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait()
            raise ModelError('OpenCode 或测试执行超时，未写回') from None
        if out.seek(0,os.SEEK_END)>8*1024*1024:
            raise ModelError('执行结果过大，未写回')
        out.seek(0)
        return proc.returncode, out.read()


# Only this fixed test runner is available. Tests execute Python code; use a
# dedicated low-privilege account or container for trusted trial projects.
TEST_RUNNER = """
import os, sys, unittest
sys.path.insert(0,os.getcwd())
suite=unittest.defaultTestLoader.discover('tests')
result=unittest.TextTestRunner(verbosity=0).run(suite)
print('CHECK',result.testsRun,len(result.skipped))
sys.exit(0 if result.wasSuccessful() and result.testsRun>len(result.skipped) else 1)
"""


def execute(worker, task, step):
    step.update(tools=[],changed=[],check='未运行')
    try:
        with tempfile.TemporaryDirectory(prefix='brain-oc-') as temp:
            home = Path(temp)/'home'
            staged = Path(temp)/'project'
            home.mkdir()
            staged.mkdir()
            if Path(temp).resolve().is_relative_to(worker.workspace):
                raise ModelError('执行目录不能包含系统临时目录')
            if not worker.workspace.is_dir() or worker.workspace.resolve()!=worker.workspace:
                raise ModelError('执行目录已移动或不存在')
            before = snapshot(worker.workspace, staged)
            env = environment(home)
            env['OPENCODE_CONFIG_CONTENT'] = json.dumps(cli_config(worker),ensure_ascii=False)
            mode = '允许新增和编辑普通文件，禁止删除。' if worker.mode=='edit' else '只读分析，禁止修改。'
            instruction = (f'你是{worker.name}。{worker.description}。只在当前临时项目内完成子任务。{mode}'
                           '禁止访问外部路径、运行命令或转派。需要改动时实际调用工具。'
                           '仅报告实际操作、依据和局限，不要输出绝对路径、密钥或内部推理。'
                           '测试由服务端独立运行，不要自行声称测试通过。\n任务：'+task)
            argv = [str(worker.binary),'run','--pure','--format','json','--model',
                    'portable/'+worker.model,'--dir',str(staged)]
            code, raw = process(argv,staged,env,instruction.encode('utf8'),worker.timeout)
            if code:
                raise ModelError(f'OpenCode 退出码 {code}，请核对 CLI 版本、模型和工具调用支持')
            answer, step['tools'] = parse_events(raw)
            answer = answer.replace(str(staged),'.').replace(staged.as_posix(),'.')
            if worker.api_key:
                answer = answer.replace(worker.api_key,'[已隐藏]')
            after = snapshot(staged)
            changes = sorted(k for k in after if before.get(k)!=after[k])
            if before.keys()-after.keys():
                raise ModelError('检测到删除或移动操作，未写回')
            if changes and worker.mode!='edit':
                raise ModelError('只读执行出现文件变化，未写回')
            if worker.check=='unittest':
                if any(rel.parts[0].lower()=='tests' for rel in changes):
                    raise ModelError('验收用的 tests 目录不能由 Worker 修改，未写回')
                if not any(rel.parts[0]=='tests' and rel.match('test*.py') for rel in before):
                    raise ModelError('项目缺少 tests/test*.py 验收用例，未写回')
                step['check'] = '测试未通过'
                code, stdout = process([sys.executable,'-I','-B','-c',TEST_RUNNER],staged,
                                       environment(home),b'',worker.timeout)
                counts = re.search(rb'CHECK (\d+) (\d+)\s*$',stdout)
                if code or not counts:
                    raise ModelError('unittest 未通过或没有可运行的测试，未写回')
                step['check'] = f'unittest 通过，共 {int(counts[1])} 项，跳过 {int(counts[2])} 项'
                if snapshot(staged)!=after:
                    raise ModelError('测试期间文件发生变化，未写回')
            publish_changes(worker.workspace,staged,before,changes,step['changed'])
            return answer
    except OSError:
        raise ModelError('OpenCode 进程或文件操作失败，请检查目录权限和可执行文件') from None
