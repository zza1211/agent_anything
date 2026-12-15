import sys

from brain.config import load
from brain.server import serve

if __name__ == '__main__':
    try:
        serve(load())
    except ValueError as exc:
        sys.exit(str(exc))
    except OSError as exc:
        sys.exit(f'服务启动失败，请检查数据目录与端口。{type(exc).__name__}')
