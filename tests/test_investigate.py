import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from minianalytics.corpus import ingest
from minianalytics.retrieval import build_index
from minianalytics.investigate import investigate


class InvestigationTests(unittest.TestCase):
    def test_blind_review_failure_usage_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'events').write_text(json.dumps(dict(event_id='e',trace_id='t',agent_id='a',role='tool',text='needle rejected'))+'\n')
            ingest(root/'events',root/'corpus'); build_index(root/'corpus',root/'index')
            prompts=[]
            def run(prompt,output,*args):
                prompts.append(prompt); output.mkdir()
                (output/'run.json').write_text(json.dumps({'usage':{'input_tokens':12},'elapsed_seconds':1}))
                if len(prompts)==2:
                    raise ValueError('verifier output invalid')
                return {'findings':[{'kind':'observation','claim':'analyst secret phrasing','evidence':[dict(event_id='e',start=0,end=6,quote='needle')]}], 'unknowns':[]}
            with patch('minianalytics.investigate.codex.run',side_effect=run):
                result=investigate(root/'index','t','needle',root/'run')
            self.assertEqual(len(prompts),2)
            self.assertNotIn('analyst secret phrasing',prompts[1])
            self.assertEqual(result['status'],'incomplete')
            self.assertEqual(result['reported_usage']['input_tokens'],24)
            self.assertTrue((root/'run/report.md').exists())
            self.assertEqual(result['stages'][0]['status'],'done')
            self.assertEqual(result['stages'][1]['status'],'error')
            with self.assertRaises(FileExistsError): investigate(root/'index','t','needle',root/'run')

    def test_first_failure_does_not_call_reviewer_or_invent_usage(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'events').write_text(json.dumps(dict(event_id='e',trace_id='t',agent_id='a',role='tool',text='needle'))+'\n')
            ingest(root/'events',root/'corpus'); build_index(root/'corpus',root/'index')
            with patch('minianalytics.investigate.codex.run',side_effect=RuntimeError('failed')) as run:
                result=investigate(root/'index','t','needle',root/'run')
            self.assertEqual(run.call_count,1)
            self.assertEqual(result['reported_usage'],{})
            self.assertFalse(result['usage_complete_for_attempted_calls'])

    def test_interrupt_finalizes_status_and_reported_usage(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'events').write_text(json.dumps(dict(event_id='e',trace_id='t',agent_id='a',role='tool',text='needle'))+'\n')
            ingest(root/'events',root/'corpus'); build_index(root/'corpus',root/'index')
            def interrupt(prompt,output,*args):
                output.mkdir()
                (output/'run.json').write_text(json.dumps({'usage':{'input_tokens':12},'returncode':-9}))
                raise KeyboardInterrupt()
            with patch('minianalytics.investigate.codex.run',side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
                investigate(root/'index','t','needle',root/'run')
            result=json.loads((root/'run/report.json').read_text())
            self.assertEqual(result['status'],'incomplete')
            self.assertEqual(result['stages'][0]['status'],'interrupted')
            self.assertEqual(result['reported_usage'],{'input_tokens':12})
            self.assertFalse(result['usage_complete_for_attempted_calls'])
