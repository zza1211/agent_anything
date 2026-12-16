"""Deployment settings. Never accept model endpoints or secrets from HTTP clients."""
import os
import re
import shutil
import urllib.parse
from dataclasses import dataclass, field, replace
from pathlib import Path

from .model import ModelError, _endpoint_url

ROOT = Path(__file__).resolve().parents[1]
_WORKER_MODEL_KEY = re.compile(r'WORKER_([A-Z][A-Z0-9]{0,23})_MODEL')
_WORKER_ID = re.compile(r'[a-z][a-z0-9]{0,23}')
_RESERVED_WORKER_IDS = frozenset({'auto', 'none', 'all', 'chief'})


@dataclass(frozen=True)
class Worker:
    executor = 'chat'
    id: str
    name: str = ''
    description: str = ''
    model: str = ''
    base_url: str = ''
    api_key: str = field(default='', repr=False)
    timeout: int = 90


@dataclass(frozen=True, kw_only=True)
class OpenCodeWorker(Worker):
    executor = 'opencode'
    binary: Path
    workspace: Path
    project_id: int
    mode: str = 'read'
    check: str = 'none'
    auto: bool = False


@dataclass(frozen=True)
class Config:
    data: Path
    host: str = '127.0.0.1'
    port: int = 8787
    token: str = field(default='', repr=False)
    base_url: str = ''
    api_key: str = field(default='', repr=False)
    model: str = ''
    timeout: int = 90
    brief_hour: int = 18
    workers: tuple[Worker, ...] = ()

    @property
    def configured(self):
        return bool(self.base_url and self.model)

    def validate(self):
        if self.host not in ('localhost', '127.0.0.1') and len(self.token) < 16:
            raise ValueError('对外监听时请设置至少 16 位的 APP_TOKEN')
        if self.token and (not self.token.isascii() or not self.token.isprintable() or ' ' in self.token):
            raise ValueError('APP_TOKEN 仅支持不含空格的可打印 ASCII 字符')
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 0 <= self.port <= 65535:
            raise ValueError('请检查端口')
        if isinstance(self.brief_hour, bool) or not isinstance(self.brief_hour, int) or not 0 <= self.brief_hour <= 23:
            raise ValueError('请检查简报时间')
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, int) or not 1 <= self.timeout <= 600:
            raise ValueError('主脑模型超时须为 1–600 的整数')
        if not self.model and not self.base_url and not self.workers:
            return self
        if not isinstance(self.model, str) or not self.model.strip() or not isinstance(self.base_url, str) or not self.base_url.strip():
            raise ValueError('请配置主脑 OPENAI_BASE_URL 和 OPENAI_MODEL')
        if not isinstance(self.api_key, str):
            raise ValueError('主脑 API 密钥格式无效')
        try:
            _endpoint_url(self.base_url)
        except ModelError:
            raise ValueError('主脑模型服务地址无效') from None

        if not isinstance(self.workers, tuple):
            raise ValueError('Worker 配置须为元组')
        seen = set()
        workspaces = []
        for worker in self.workers:
            if not isinstance(worker, Worker):
                raise ValueError('Worker 配置无效')
            if (not isinstance(worker.id, str) or not _WORKER_ID.fullmatch(worker.id)
                    or worker.id in _RESERVED_WORKER_IDS):
                raise ValueError('Worker ID 无效或为保留名称')
            if worker.id in seen:
                raise ValueError('Worker ID 重复')
            seen.add(worker.id)
            if not isinstance(worker.name, str) or not isinstance(worker.description, str):
                raise ValueError('Worker 名称或说明格式无效')
            if not isinstance(worker.model, str) or not worker.model.strip():
                raise ValueError('Worker 缺少模型')
            if not isinstance(worker.api_key, str):
                raise ValueError('Worker API 密钥格式无效')
            if isinstance(worker.timeout, bool) or not isinstance(worker.timeout, int) or not 1 <= worker.timeout <= 600:
                raise ValueError('Worker 模型超时须为 1–600 的整数')
            try:
                _endpoint_url(worker.base_url)
            except ModelError:
                raise ValueError('Worker 模型服务地址无效') from None
            if isinstance(worker, OpenCodeWorker):
                folder = worker.workspace.resolve()
                if not worker.binary.is_file() or not os.access(worker.binary,os.X_OK):
                    raise ValueError('找不到可执行的 OpenCode，请设置 OPENCODE_BIN')
                if os.name == 'nt' and worker.binary.suffix.lower() != '.exe':
                    raise ValueError('Windows 下 OPENCODE_BIN 请指向原生 opencode.exe')
                if not folder.is_dir() or folder == Path(folder.anchor):
                    raise ValueError('OpenCode 需要独立的项目目录')
                for other in [ROOT.resolve(),self.data.resolve(),*workspaces]:
                    if folder.is_relative_to(other) or other.is_relative_to(folder):
                        raise ValueError('OpenCode 项目目录不能与服务、数据库或其他执行目录重叠')
                workspaces.append(folder)
                if worker.project_id < 1 or worker.mode not in ('read','edit'):
                    raise ValueError('OpenCode 需要正确的 PROJECT_ID 和 MODE (read/edit)')
                if worker.check not in ('none','unittest') or (worker.mode=='read' and worker.check!='none'):
                    raise ValueError('CHECK 仅允许 none，或在 edit 模式使用 unittest')
        return self


def _gateway_key(endpoint):
    parts = urllib.parse.urlsplit(endpoint)
    port = parts.port if parts.port is not None else (443 if parts.scheme == 'https' else 80)
    return (parts.scheme, (parts.hostname or '').lower(), port, parts.path)


def _read_env(root):
    env = {}
    path = root / '.env'
    if path.is_file():
        for n, line in enumerate(path.read_text('utf-8-sig').splitlines(), 1):
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            key, sep, value = line.partition('=')
            if not key.strip() or not sep:
                raise ValueError(f'.env 第 {n} 行应为 NAME=value')
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                value = value[1:-1]
            env[key.strip()] = value
    env.update(os.environ)
    return env


def _execution_settings(env, prefix):
    kind = env.get(prefix+'EXECUTOR','chat').strip().lower()
    if kind == 'chat':
        return Worker, {}
    if kind != 'opencode':
        raise ValueError(prefix+'EXECUTOR 必须为 chat 或 opencode')
    command = env.get('OPENCODE_BIN') or shutil.which('opencode.exe' if os.name=='nt' else 'opencode')
    if not command and os.name=='nt':
        shim = shutil.which('opencode.cmd')
        if shim:
            command = Path(shim).parent/'node_modules/opencode-ai/node_modules/opencode-windows-x64/bin/opencode.exe'
    if not command or not Path(command).is_absolute():
        raise ValueError('请通过 OPENCODE_BIN 指定 OpenCode 可执行文件的绝对路径')
    folder = Path(env.get(prefix+'WORKSPACE',''))
    if not folder.is_absolute():
        raise ValueError(prefix+'WORKSPACE 必须指定项目目录绝对路径')
    project_id = env.get(prefix+'PROJECT_ID','')
    if not re.fullmatch(r'[1-9][0-9]{0,17}',project_id):
        raise ValueError(prefix+'PROJECT_ID 必须为工作台中的项目编号')
    auto = env.get(prefix+'AUTO','false').lower()
    if auto not in ('true','false'):
        raise ValueError(prefix+'AUTO 必须为 true 或 false')
    return OpenCodeWorker, dict(binary=Path(command).resolve(),workspace=folder.resolve(),
                                project_id=int(project_id),mode=env.get(prefix+'MODE','read'),
                                check=env.get(prefix+'CHECK','none'),auto=auto=='true')


def _worker_configs(env, main):
    models = {}
    for key, value in env.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        match = _WORKER_MODEL_KEY.fullmatch(key)
        if not match:
            continue
        raw_id = match.group(1)
        if raw_id.lower() in _RESERVED_WORKER_IDS:
            continue
        model = value.strip()
        if model:
            models[raw_id] = model

    if not models:
        return ()
    if not main.configured:
        raise ValueError('启用 Worker 前请配置主脑 OPENAI_BASE_URL 和 OPENAI_MODEL')
    main_gateway = _gateway_key(_endpoint_url(main.base_url))
    workers = []
    for raw_id in sorted(models):
        worker_id = raw_id.lower()
        prefix = 'WORKER_' + raw_id + '_'
        name = env.get(prefix + 'NAME', '')
        name = name.strip() if isinstance(name, str) else ''
        description = env.get(prefix + 'DESCRIPTION', '')
        description = description.strip() if isinstance(description, str) else ''
        raw_base = env.get(prefix + 'BASE_URL')
        if isinstance(raw_base, str) and raw_base.strip():
            base_url = raw_base.strip()
            try:
                worker_gateway = _gateway_key(_endpoint_url(base_url))
            except ModelError:
                raise ValueError('Worker 模型服务地址无效') from None
            same_gateway = worker_gateway == main_gateway
        else:
            base_url = main.base_url
            same_gateway = True

        key_name = prefix + 'API_KEY'
        if key_name in env:
            api_key = env[key_name]
            if not isinstance(api_key, str):
                raise ValueError('Worker API 密钥格式无效')
        elif same_gateway:
            api_key = main.api_key
        else:
            # A different endpoint must never receive the main gateway's secret.
            api_key = ''

        raw_timeout = env.get(prefix + 'TIMEOUT')
        if raw_timeout is None or (isinstance(raw_timeout, str) and not raw_timeout.strip()):
            timeout = main.timeout
        else:
            try:
                timeout = int(raw_timeout)
            except (TypeError, ValueError):
                raise ValueError('Worker 模型超时须为 1–600 的整数') from None
        cls, execution = _execution_settings(env, prefix)
        workers.append(cls(
            id=worker_id,
            name=name or worker_id,
            description=description,
            model=models[raw_id],
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            **execution,
        ))
    return tuple(workers)


def load(root=ROOT):
    root = Path(root)
    env = _read_env(root)
    try:
        port = int(env.get('APP_PORT', '8787'))
        timeout = int(env.get('MODEL_TIMEOUT', '90'))
        hour = int(env.get('BRIEF_HOUR', '18'))
    except (TypeError, ValueError):
        raise ValueError('端口、模型超时和简报小时应为整数') from None
    main = Config(
        data=root / env.get('DATA_DIR', 'data'),
        host=env.get('APP_HOST', '127.0.0.1'),
        port=port,
        token=env.get('APP_TOKEN', ''),
        base_url=env.get('OPENAI_BASE_URL', ''),
        api_key=env.get('OPENAI_API_KEY', ''),
        model=env.get('OPENAI_MODEL', ''),
        timeout=timeout,
        brief_hour=hour,
    ).validate()
    return replace(main, workers=_worker_configs(env, main)).validate()
