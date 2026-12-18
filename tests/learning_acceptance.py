"""Opt-in real provider test. Only generated prompts and temporary state."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from chief_acceptance import service, wait


@contextmanager
def loopback():
    """Inspect the actual OpenAI-compatible wire payload, without a live model."""
    received=[]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path=='/v1/chat/completions'
            data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert data['model']=='test-model' and 'tools' not in data
            assert [m['role'] for m in data['messages']]==['system','user']
            prompt=json.loads(data['messages'][1]['content'])
            assert not prompt['history']
            received.append(prompt['habits'])
            reply='乙，复验达标。' if '先给结论' in str(prompt['habits']) else '已复验达标，选乙。'
            msg=dict(role='assistant',content=json.dumps(dict(reply=reply),ensure_ascii=False))
            body=json.dumps(dict(choices=[dict(message=msg,finish_reason='stop')])).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as http:
        t=threading.Thread(target=http.serve_forever,daemon=True)
        t.start()
        try:
            with patch.dict(os.environ,PROFILE_BASE_URL=f'http://127.0.0.1:{http.server_port}/v1',
                            PROFILE_MODEL='test-model',PROFILE_LOCAL_ONLY='0',PROFILE_API_KEY='fixture'):
                yield
        finally:
            http.shutdown()
            t.join()
    assert len(received)==4 and not received[0] and not received[2]
    assert '先给结论' in received[1][0] and '先列分析依据' in received[3][0]


def talk(api,seq,message):
    api('/api/profile/chat',target=api()['target'],send=True,request_id='study-message-'+str(seq),message=message)
    r=wait(api)
    assert r['status']=='done' and r['kind']=='chat' and not r['previous'] and not r['actions']
    print(r['habits'],r['reply'][:175],flush=True)
    return r


def exercise(root):
    question='方案甲还没有复验，方案乙在独立复验中达标，成本一样。你会选哪个，为什么？'
    with service(root) as api:
        print('model',api()['target'][1],flush=True)
        talk(api,1,'以后请先给结论，再列依据。')
        assert api()['learning']['items'][0]['status']=='active'
    with service(root) as api:
        answer=talk(api,2,question)
        assert any('先给结论' in s for s in answer['habits']) and '乙' in answer['reply'][:50]
        talk(api,3,'纠正一下，以后不要先给结论，先说依据，再给结论。')
    with service(root) as api:
        answer=talk(api,4,question)
        assert len(answer['habits'])==1 and '先列分析依据' in answer['habits'][0]
        assert '乙' in answer['reply']
        print('PASS: restored evidence, changed direction, no chat history. Inspect reply order above.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live',action='store_true',help='Use the configured billable API')
    mode.add_argument('--loopback',action='store_true',help='Check wire payloads against a local test double')
    args=parser.parse_args()
    with TemporaryDirectory() as tmp:
        if args.live:
            exercise(Path(tmp)/'state')
        else:
            with loopback():
                exercise(Path(tmp)/'state')
