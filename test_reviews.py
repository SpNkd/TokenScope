import json
from pathlib import Path
import tempfile
import unittest
import metrics


class ReviewTests(unittest.TestCase):
    def test_exact_turn_and_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/'demo.jsonl'
            def emit(kind, **payload):
                with f.open('a') as out:
                    print(json.dumps(dict(timestamp='2026-01-01T10:00:00Z',
                                          type=kind, payload=payload)),file=out)
            def count(n, linked=True):
                u=dict(input_tokens=n,cached_input_tokens=1,output_tokens=2)
                if linked:
                    emit('token_usage_record',turn_id='t',usage=u)
                emit('event_msg',type='token_count',info=dict(
                    last_token_usage=u,total_token_usage=dict(total_tokens=n)))
            emit('session_meta',id='sample',parent_thread_id='parent',cwd='/tmp/demo',
                 timestamp='2026-01-01T10:00:00Z')
            emit('turn_context',model='codex-auto-review')
            count(10,False)
            emit('event_msg',type='task_started',turn_id='t')
            for text in ['Planned action JSON:',json.dumps(dict(command=['bash','-lc','git push PRIVATE']))]:
                emit('response_item',type='message',role='user',content=[dict(text=text)])
            count(30)
            r=metrics.scan(f,{})
            count(40)
            r=metrics.scan(f,r)
            self.assertEqual(len(r['calls']),2)
            self.assertEqual(metrics.review_info(r,0,{}),[0,'git push',1])
            self.assertEqual(metrics.review_info(r,1,{}),[0,'git push',1])
            self.assertNotIn('PRIVATE',json.dumps(r))
            count(50,False)
            r=metrics.scan(f,r)
            self.assertEqual(r['reviews'],{})
            self.assertEqual(len(r['calls']),3)

    def test_no_arguments(self):
        self.assertEqual(metrics.action_label(dict(command=['bash','-lc',
            'git -C /PRIVATE push && python3 check.py PRIVATE'])), 'git push · python3 check.py')
        self.assertEqual(metrics.action_label(dict(server='demo',tool_name='get',
            arguments={'key':'PRIVATE'})), 'MCP · demo / get')
