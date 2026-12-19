"""Loopback-only owner view for the local trusted Paperclip pilot."""
import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .board import Board
from .profile import Profile
from .explorations import Explorations
from . import learning
from .state import require

WEB = Path(__file__).parent/'web'
STATIC = {'/':('welcome.html','text/html'),'/work':('index.html','text/html'),
          '/explore.js':('explore.js','text/javascript'),
          '/welcome.css':('welcome.css','text/css'),'/welcome.js':('welcome.js','text/javascript'),
          '/index.html':('index.html','text/html'),
          '/app.js':('app.js','text/javascript'),'/style.css':('style.css','text/css')}


class Workspace:
    def __init__(self, board,home=None):
        self.board = board
        self.profile = Profile(home or board.j.home)
        learning.configure(self.profile.lib)
        self.explorations = Explorations(self.profile.lib)
        from .team import open_team
        self.team=open_team(self.profile.lib) if board else None
        self.explorations.team=self.team
        self._lock = threading.Lock()
        self._cached = None
        self._until = 0

    def state(self):
        require(self.board,'当前仅开启认知档案')
        with self._lock:
            if self._cached is None or self._until < time.monotonic():
                self._cached = self.board.state()
                self._until = time.monotonic()+1.5
            return self._cached

    def post(self,path,data):
        require(isinstance(data,dict),'请求应为 JSON 对象')
        if path=='/api/explore/forget':
            return self.explorations.forget(data)
        if path=='/api/explore/revise':
            return self.explorations.forget(data,revise=True)
        if path.startswith('/api/profile/'):
            try:
                if path=='/api/profile/explore':
                    return self.explorations.start(data)
                if path=='/api/profile/team':
                    require(self.team,'未绑定团队')
                    return self.team.control(data)
                if path=='/api/profile/chat':
                    return self.explorations.chat(data)
                if path=='/api/profile/remove-chat':
                    return self.explorations.remove_chat(data)
                if path=='/api/profile/learning':
                    return learning.control(self.profile.lib,data)
                if path=='/api/profile/respond':
                    return self.explorations.respond(data)
                if path=='/api/profile/stop':
                    return self.explorations.stop(data)
                return self.profile.post(path.split('/',3)[3],data)
            except OSError:
                raise ValueError('无法访问本地目录或数据库，请核对路径与权限') from None
        require(self.board,'当前仅开启认知档案')
        if path=='/api/goals':
            require(not self.team,'已切换统一主脑。请在首页对话中交办目标。')
            result = self.board.submit(data)
        elif path=='/api/rules':
            result = dict(ok=True,id=self.board.j.feedback(data))
        elif path=='/api/revoke':
            self.board.j.revoke(data.get('id'))
            result = dict(ok=True)
        else:
            raise ValueError('无效操作')
        with self._lock:
            self._until = 0
        return result


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def log_message(self,*args):
        pass

    def send(self,code,value,mime='application/json'):
        data = value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        host = f'127.0.0.1:{self.server.server_port}'
        path = urlsplit(self.path).path
        if self.headers.get('Host')!=host or self.headers.get('Origin','http://'+host)!='http://'+host:
            return self.send(403,dict(error='只允许从本机工作台访问'))
        try:
            app = self.server.app
            if self.command=='GET':
                if path=='/api/profile/explorations':
                    return self.send(200,app.explorations.state())
                if path=='/api/profile':
                    return self.send(200,dict(app.profile.overview(),work=bool(app.board)))
                if path=='/api/profile/sources':
                    return self.send(200,dict(sources=app.profile.lib.sources()))
                if path=='/api/profile/confirmed':
                    return self.send(200,dict(cards=[{k:r[k] for k in ('id','kind','body','revision')}
                        for r in app.profile.lib.cards('confirmed')]))
                if path=='/work' and app.team:
                    self.send_response(302)
                    self.send_header('Location','/#team')
                    self.end_headers()
                    return
                if path in STATIC:
                    file,mime = STATIC[path]
                    return self.send(200,(WEB/file).read_bytes(),mime)
                if path=='/api/state':
                    return self.send(200,app.state())
                return self.send(404,dict(error='未找到资源'))
            if self.headers.get('X-Director')!='1' or self.headers.get_content_type()!='application/json':
                return self.send(403,dict(error='请从工作台提交'))
            require(not self.headers.get('Transfer-Encoding') and
                    len(self.headers.get_all('Content-Length',[]))==1,'请求长度无效')
            length = int(self.headers['Content-Length'])
            require(0<length<=32768,'请求过长')
            data = json.loads(self.rfile.read(length).decode())
            self.send(200,app.post(path,data))
        except (UnicodeError,RecursionError,json.JSONDecodeError):
            self.send(400,dict(error='请输入有效的 UTF-8 JSON'))
        except ValueError as e:
            self.send(400,dict(error=str(e)[:200]))
        except (BrokenPipeError,ConnectionResetError,TimeoutError):
            pass
        except Exception as e:
            print('director',type(e).__name__,file=sys.stderr)
            self.send(500,dict(error='状态暂不可用，请检查本机 Paperclip 与工作台日志'))

    do_POST = do_GET


def create(home,port,profile_only=False):
    app = Workspace(None if profile_only else Board(home),home)
    server = ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.app = app
    return server


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('home',type=Path)
    parser.add_argument('--port',type=int,default=8791)
    parser.add_argument('--profile-only',action='store_true',help='仅启用本地认知档案，无需 Paperclip')
    args = parser.parse_args()
    with create(args.home,args.port,args.profile_only) as http:
        stop = threading.Event()
        if http.app.team:
            threading.Thread(target=http.app.team.run,args=(stop,),daemon=True).start()
        from .reflection import Worker
        threading.Thread(target=Worker(http.app.profile.lib).run,args=(stop,),daemon=True).start()
        def monitor():
            while not stop.is_set():
                try:
                    http.app.profile.lib.tick()
                except Exception as e:
                    print('profile refresh',type(e).__name__,file=sys.stderr)
                stop.wait(60)
        threading.Thread(target=monitor,daemon=True).start()
        print('http://127.0.0.1:'+str(http.server_port),flush=True)
        try:
            http.serve_forever()
        finally:
            stop.set()
