"""Deployment settings. Never accept model endpoints or secrets from HTTP clients."""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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

    @property
    def configured(self):
        return bool(self.base_url and self.model)

    def validate(self):
        if self.host not in ('localhost', '127.0.0.1') and len(self.token) < 16:
            raise ValueError('对外监听时请设置至少 16 位的 APP_TOKEN')
        if self.token and (not self.token.isascii() or not self.token.isprintable() or ' ' in self.token):
            raise ValueError('APP_TOKEN 仅支持不含空格的可打印 ASCII 字符')
        if not (0 <= self.port <= 65535 and 1 <= self.timeout <= 600 and 0 <= self.brief_hour <= 23):
            raise ValueError('请检查端口、模型超时和简报时间')
        if bool(self.model) != bool(self.base_url):
            raise ValueError('请同时配置 OPENAI_BASE_URL 和 OPENAI_MODEL')
        return self


def load(root=ROOT):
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
    try:
        port = int(env.get('APP_PORT', '8787'))
        timeout = int(env.get('MODEL_TIMEOUT', '90'))
        hour = int(env.get('BRIEF_HOUR', '18'))
    except ValueError:
        raise ValueError('端口、模型超时和简报小时应为整数') from None
    return Config(data=root / env.get('DATA_DIR', 'data'),
                  host=env.get('APP_HOST', '127.0.0.1'), port=port,
                  token=env.get('APP_TOKEN', ''), base_url=env.get('OPENAI_BASE_URL', ''),
                  api_key=env.get('OPENAI_API_KEY', ''), model=env.get('OPENAI_MODEL', ''),
                  timeout=timeout, brief_hour=hour).validate()
