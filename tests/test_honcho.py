"""No provider, host service, or personal storage required."""
from unittest import TestCase
from unittest.mock import patch

from director.honcho import Experiment,supported
from honcho_actions import report,run_check
from honcho_pilot import accepted,digest


def node(key,level='explicit',parents=(),mid=None):
    return dict(id=key,content='此前没有定义过的判断',level=level,source_ids=list(parents),
                source_message_ids=[mid] if mid else [],session_id=mid,observer_id='owner',observed_id='owner')


class HonchoTests(TestCase):
    def setUp(self):
        self.roots={'x':'x','y':'y'}
        self.rows=[node('1',mid='x'),node('2',mid='y'),node('3','deductive',['1']),
                   node('4','inductive',['3','2'])]

    def test_open_text_and_complete_provenance(self):
        row,=supported(self.rows,self.roots)
        self.assertEqual(row['events'],['x','y'])
        self.assertEqual(row['content'],self.rows[-1]['content'])
        with self.assertRaises(ValueError):
            supported(self.rows+self.rows,self.roots)

    def test_no_amplification(self):
        self.rows[-1]['source_ids']=['3','1','3']
        self.assertFalse(supported(self.rows,self.roots))

    def test_cycles_missing_roots_and_wrong_owner(self):
        for src in ('4','missing'):
            self.assertFalse(supported(self.rows[:-1]+[node('4','inductive',['1','2',src])],self.roots))
        for change in [dict(observer_id='worker'),dict(observed_id='worker'),
                       dict(session_id='foreign'),dict(source_message_ids=[])]:
            self.assertFalse(supported([dict(self.rows[0],**change),*self.rows[1:]],self.roots))

    def test_reviewer_cannot_invent_an_observation(self):
        rows=supported(self.rows,self.roots)
        check=dict(id='4',accept=True,reason='引用支持')
        for changes in [dict(id='missing'),dict(reason=''),dict(accept='false')]:
            with self.assertRaises(ValueError):
                accepted(rows,dict(source=digest(rows),checks=[dict(check,**changes)]))
        self.assertEqual(accepted(rows,dict(source=digest(rows),checks=[dict(check,accept=False)])),[])

    def test_no_remote_or_url_credentials(self):
        for base in ('http://remote:8000','http://localhost:80@remote','http://127.0.0.1:8000/path'):
            with self.assertRaises(ValueError):
                Experiment(base)
        self.assertNotEqual(Experiment('http://127.0.0.1:8000').workspace,Experiment('http://127.0.0.1:8000').workspace)

    def test_failed_queue_and_partial_read_fail_closed(self):
        e=Experiment('http://127.0.0.1:8000')
        with patch.object(e,'request',return_value={'failed_work_units':1}),self.assertRaises(RuntimeError):
            e.wait()
        with patch.object(e,'request',return_value=dict(items=[],total=20)),self.assertRaises(ValueError):
            e.conclusions()

    def test_recompute_receipt_no_tool_markup_execution(self):
        trace=dict(answer='<｜｜DSML｜｜ invoke>latency',actions=[dict(check='quality',result=run_check('quality'))])
        result=report(trace)
        self.assertFalse(result['model_report_present'])
        self.assertNotIn('latency',result['summary'])
        self.assertIn('0.932',result['summary'])
        trace['actions'][0]['result']={}
        with self.assertRaises(ValueError):
            report(trace)
        with self.assertRaises(ValueError):
            run_check('shell')
