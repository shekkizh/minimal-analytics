import json
from pathlib import Path
import tempfile
import unittest

from scripts.score_investigations import evaluate
from minianalytics.corpus import fingerprint


class InvestigationScoreTests(unittest.TestCase):
    def test_failed_stage_usage_is_counted_but_not_scored_as_a_negative(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            cite=dict(event_id='e',start=0,end=4,quote='TRUE')
            tables={'events':[dict(event_id='e',trace_id='t',ordinal=0,agent_id='a',role='service',text='TRUE')],
                    'questions':[dict(case_id='c',trace_id='t',question='Proposition',answer_type='verdict')],
                    'answers':[dict(case_id='c',trace_id='t',answer_type='verdict',expected_verdict='supported',expected_event_ids=[],evidence=[cite])]}
            for name,rows in tables.items():
                (root/name).mkdir();(root/name/'validation.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
            report={'trace_id':'t','question':'Proposition','stages':[
                dict(name='analyst',status='done',usage={'input_tokens':10},result={'findings':[dict(kind='supported',evidence=[cite])]}),
                dict(name='reviewer',status='error',usage={'input_tokens':20})]}
            for stage in report['stages']:
                stage['coverage']={'index':{'corpus_sha256':fingerprint(tables['events'])}}
            (root/'report.json').write_text(json.dumps(report))
            result=evaluate(root,[root/'report.json'])
            self.assertEqual(result['reported_usage_including_failures']['input_tokens'],30)
            self.assertEqual(result['stages']['analyst']['verdicts']['accuracy'],1)
            self.assertIsNone(result['stages']['reviewer']['verdicts']['accuracy'])
            self.assertEqual(result['stages']['reviewer']['missing_case_ids'],['c'])
            self.assertEqual(len(result['failed_or_unanswered_stages']),1)
            report['stages'][1]['coverage']['index']['corpus_sha256']='stale'
            (root/'report.json').write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError,'corpus differs'):
                evaluate(root,[root/'report.json'])
