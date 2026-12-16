"""No network or OpenCode installation required."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from brain import opencode, team
from brain.config import load
from brain.model import ModelError
from brain.store import Store, Problem


class Execution(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.root/'demo'
        self.work.mkdir()
        (self.work/'source.py').write_text('original')
        self.env = dict(OPENAI_BASE_URL='http://chief.test/v1',OPENAI_MODEL='chief',
                        OPENAI_API_KEY='main-secret',OPENCODE_BIN=sys.executable,
                        WORKER_CODE_EXECUTOR='opencode',WORKER_CODE_MODEL='coder',
                        WORKER_CODE_BASE_URL='http://worker.test/v1',WORKER_CODE_API_KEY='worker-secret',
                        WORKER_CODE_PROJECT_ID='1',WORKER_CODE_WORKSPACE=str(self.work))
        self.cfg = self.config()
        self.worker = self.cfg.workers[0]

    def config(self, **changes):
        with patch.dict(os.environ,{**self.env,**changes},clear=True):
            return load(self.root)

    def simulate(self, action, **settings):
        def fake(argv,cwd,env,data,timeout):
            self.assertNotEqual(cwd,self.work)
            self.assertEqual(argv[0],str(self.worker.binary))
            self.assertNotIn('worker-secret',str(argv))
            self.assertNotIn('main-secret',str(env))
            self.assertNotIn('APP_TOKEN',env)
            self.assertIn('portable/coder',argv)
            self.assertIn('worker-secret',env['OPENCODE_CONFIG_CONTENT'])
            self.assertIn('完成任务',data.decode())
            action(cwd)
            return 0, (b'{"type":"text","part":{"messageID":"m","text":"result worker-secret"}}\n'
                       b'{"type":"step_finish","part":{"messageID":"m","reason":"stop"}}')
        with patch('brain.opencode.process',side_effect=fake):
            return team.run_worker(replace(self.worker,**settings),'完成任务')

    def test_roster_and_dispatch(self):
        self.assertEqual(self.worker.mode,'read')
        self.assertFalse(team.eligible(self.cfg,1,'auto'))
        self.assertFalse(team.eligible(self.cfg,2,'all'))
        self.assertIn('code',team.eligible(self.cfg,1,'all'))
        self.assertIn('code',team.eligible(self.config(WORKER_CODE_AUTO='true'),1,'auto'))
        public = str(team.roster(self.cfg))
        for private in ('worker.test','worker-secret',str(self.work),str(self.worker.binary)):
            self.assertNotIn(private,public)
        with patch('brain.team.invoke',return_value='bad plan'), patch('brain.opencode.execute') as execute:
            store = Store(self.cfg)
            with self.assertRaises(Problem) as err:
                store.chat(2,'hello','code')
            self.assertEqual(err.exception.code,400)
            with self.assertRaises(Problem) as err:
                store.chat(1,'hello','all')
            self.assertEqual(err.exception.code,502)
            execute.assert_not_called()

    def test_bad_config(self):
        for key,value in [('MODE','shell'),('WORKSPACE','relative'),('WORKSPACE',str(self.root)),
                          ('PROJECT_ID','0'),('AUTO','maybe'),('CHECK','unittest'),('EXECUTOR','unknown')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.config(**{'WORKER_CODE_'+key:value})

    def test_filtered_copy_and_write(self):
        for name in ['.git/config','.env','id.key','opencode.json','node_modules/test','auth.json']:
            path = self.work/name
            path.parent.mkdir(exist_ok=True)
            path.write_text('sensitive')
        def edit(path):
            self.assertEqual([p.name for p in path.iterdir()],['source.py'])
            (path/'source.py').write_text('new')
            (path/'a').mkdir()
            (path/'a/file').write_text('created')
            (path/'.env').write_text('ignored')
        result = self.simulate(edit,mode='edit')
        self.assertEqual(result['status'],'ok')
        self.assertNotIn('worker-secret',result['output'])
        self.assertEqual(result['changed'],['a/file','source.py'])
        self.assertEqual((self.work/'.env').read_text(),'sensitive')
        self.assertEqual((self.work/'source.py').read_text(),'new')

    def test_no_write_on_delete_or_readonly_change(self):
        for mode in ('edit','read'):
            def edit(path):
                if mode=='edit':
                    (path/'source.py').unlink()
                (path/'other').write_text('wrong')
            step = self.simulate(edit,mode=mode)
            self.assertEqual(step['status'],'failed')
            self.assertFalse(step['changed'])
            self.assertFalse((self.work/'other').exists())
            self.assertEqual((self.work/'source.py').read_text(),'original')

    def test_concurrent_human_change_blocks_all_writes(self):
        def edit(path):
            (path/'a').write_text('additional')
            (path/'source.py').write_text('proposal')
            (self.work/'source.py').write_text('human edit')
        step = self.simulate(edit,mode='edit')
        self.assertEqual(step['status'],'failed')
        self.assertFalse((self.work/'a').exists())
        self.assertEqual((self.work/'source.py').read_text(),'human edit')

    def test_missing_or_modified_test_suite(self):
        step = self.simulate(lambda p:None,mode='edit',check='unittest')
        self.assertIn('缺少',step['output'])
        (self.work/'tests').mkdir()
        suite = self.work/'tests/test_original.py'
        suite.write_text('original')
        step = self.simulate(lambda p:(p/'tests/test_original.py').write_text('changed'),
                             mode='edit',check='unittest')
        self.assertEqual(step['status'],'failed')
        self.assertEqual(suite.read_text(),'original')

    def test_overlapping_worker_folders(self):
        child = self.work/'child'
        child.mkdir()
        with self.assertRaises(ValueError):
            self.config(WORKER_ALT_MODEL='other',WORKER_ALT_EXECUTOR='opencode',
                        WORKER_ALT_PROJECT_ID='2',WORKER_ALT_WORKSPACE=str(child))

    def test_size_limit(self):
        with patch.object(opencode,'MAX_BYTES',1),self.assertRaises(ModelError):
            opencode.snapshot(self.work)
