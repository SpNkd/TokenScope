import json
import tempfile
import unittest
from pathlib import Path
import metrics


class Signals(unittest.TestCase):
    def test_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'session.jsonl'
            def add(kind, **payload):
                with f.open('a') as out:
                    print(json.dumps(dict(timestamp='2026-01-01T12:00:00Z',
                                          type=kind, payload=payload)), file=out)
            add('session_meta', id='abc', cwd='/tmp/demo')
            add('turn_context', model='example')
            def run(command):
                add('event_msg', type='item_completed',
                    item=dict(type='CommandExecution', command=['bash','-c',command]))
            run('tail PRIVATE.log')
            r = metrics.scan(f, {'points': {}, 'pos': f.stat().st_size})
            run('tail PRIVATE.log')
            run('ls')
            r = metrics.scan(f,r)
            self.assertNotIn('PRIVATE', json.dumps(r))
            self.assertEqual([x[1:] for x in metrics.command_ids(r)],
                             [['example',0,True],['example',0,True],['example',1,False]])
            self.assertEqual(len(metrics.scan(f,r)['commands']),3)
