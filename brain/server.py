"""HTTP entry point for a single-owner, trusted-network trial."""
import hmac
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .config import ROOT
from .store import Problem, Store, now

STATIC = {
    '/': ('index.html', 'text/html'),
    '/index.html': ('index.html', 'text/html'),
    '/app.js': ('app.js', 'text/javascript'),
    '/style.css': ('style.css', 'text/css'),
}


class Handler(BaseHTTPRequestHandler):
    server_version = 'AgentAnything'
    sys_version = ''
    timeout = 20

    def log_message(self, *args):
        # Do not log query strings, request data, or access tokens.
        pass

    def send(self, code, value, mime='application/json'):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        store = self.server.store
        cfg = store.config
        parsed = urlsplit(self.path)
        path = parsed.path
        host = self.headers.get('Host','')
        origin = self.headers.get('Origin')
        if not cfg.token and host.split(':')[0].lower() not in ('127.0.0.1', 'localhost'):
            raise Problem('未配置令牌时仅允许本机访问',403)
        if origin and origin not in ('http://'+host, 'https://'+host):
            raise Problem('请使用同源页面访问',403)
        if self.command == 'GET':
            if path in STATIC:
                filename,mime = STATIC[path]
                return self.send(200,(ROOT/'web'/filename).read_bytes(),mime)
            if path == '/health':
                return self.send(200,{'status':'ok','configured':cfg.configured})
        if cfg.token and not hmac.compare_digest(self.headers.get('Authorization','').encode(),
                                                 ('Bearer '+cfg.token).encode()):
            raise Problem('请提供正确的服务访问令牌',401)
        if self.command == 'GET':
            if path == '/api/state':
                return self.send(200,store.state())
            if path == '/api/brief':
                query = parse_qs(parsed.query,keep_blank_values=True)
                return self.send(200,store.brief(query.get('date',[now()[:10]])[0]))
            raise Problem('接口不存在',404)
        if self.headers.get_content_type() != 'application/json':
            raise Problem('请使用 application/json',415)
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[])) != 1:
            raise Problem('需要有效的请求长度',411)
        try:
            size = int(self.headers['Content-Length'])
            if not 0 < size <= 65536:
                raise Problem('请求体须在 64 KiB 以内',413)
            payload = json.loads(self.rfile.read(size).decode('utf-8'))
        except (ValueError,RecursionError):
            raise Problem('无效的 JSON 请求') from None
        try:
            value = store.post(path,payload)
        finally:
            if path in ('/api/chat', '/api/work', '/api/resolve'):
                try:
                    store.publish()
                except Exception as exc:
                    print('Brief update failed:',type(exc).__name__,file=sys.stderr)
        return self.send(200,value)

    def do_GET(self):
        try:
            self.dispatch()
        except Problem as exc:
            payload = {'error':str(exc)}
            if exc.runs:
                payload['runs'] = exc.runs
            self.send(exc.code,payload)
        except (BrokenPipeError,ConnectionResetError,TimeoutError):
            pass
        except Exception as exc:
            print('Request failed:',type(exc).__name__,file=sys.stderr)
            self.send(500,{'error':'服务异常，请查看服务端状态'})

    do_POST = do_GET


def create(config):
    store = Store(config)
    http = ThreadingHTTPServer((config.host, config.port), Handler)
    http.store = store
    return http


def serve(config):
    with create(config) as http:
        stop = threading.Event()
        def daily():
            while not stop.is_set():
                try:
                    http.store.publish()
                except Exception as exc:
                    print('Brief update failed:',type(exc).__name__,file=sys.stderr)
                stop.wait(60)
        thread = threading.Thread(target=daily, daemon=True)
        thread.start()
        print(f'Agent Anything   http://{config.host}:{http.server_port}   '
              f"model={'configured' if config.configured else 'offline'}",flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            thread.join(timeout=3)
