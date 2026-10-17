import json
from pathlib import Path
import tempfile
import unittest
from scripts.build_swarm_dataset import release_text, remap_citation, build, sha


class DatasetTests(unittest.TestCase):
    def test_actor_and_runtime_paths_remain_but_host_names_are_removed(self):
        text='/home/mica. /home/node, /Users/actual-person/private /home/private-person/file'
        released, edits=release_text(text,{'mica'})
        self.assertTrue(released.startswith('/home/mica. /home/node,'))
        self.assertNotIn('actual-person',released)
        self.assertNotIn('private-person',released)
        self.assertEqual(len(edits),2)

    def test_offsets_after_redaction_and_partial_intersections(self):
        text='Start /Users/name/file then quote.'
        released,edits=release_text(text,set())
        cite={'event_id':'e','start':text.index('then'),'end':len(text),'quote':'then quote.'}
        result=remap_citation(cite,text,released,edits)
        self.assertEqual(released[result['start']:result['end']],result['quote'])
        with self.assertRaisesRegex(ValueError,'boundary'):
            remap_citation({'start':text.index('name'),'end':len(text),'quote':text[text.index('name'):]},text,released,edits)

    def test_release_separates_questions_and_answers_and_validates_source(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source';source.mkdir()
            event={'event_id':'e','trace_id':'t','agent_id':'a','role':'service',
                   'text':json.dumps({'seq':1,'author':'a','op':'publish','result':{'receipt':'ok'}})}
            logs=json.dumps(event)+'\n';(source/'logs.jsonl').write_text(logs)
            provenance=json.dumps({'event_id':'e','trace_id':'t','source':'service-artifacts.tar.gz','member':'events.jsonl','line':1,'field':'','observed_at':1,'collapsed':False})+'\n'
            (source/'provenance.jsonl').write_text(provenance)
            manifest={'logs_sha256':sha(logs.encode()),'provenance_sha256':sha(provenance.encode()),
                      'runs':[{'trace_id':'t','sources':[],'counts':{'model_records':0,'service_records':1}}]}
            (source/'manifest.json').write_text(json.dumps(manifest))
            semantic=root/'semantic.jsonl';semantic.write_text('')
            info=build(source,semantic,root/'out')
            questions=[json.loads(l) for l in (root/'out/questions/validation.jsonl').read_text().splitlines()]
            answers=[json.loads(l) for l in (root/'out/answers/validation.jsonl').read_text().splitlines()]
            self.assertEqual(len(questions),3)
            self.assertFalse(any('expected_event_ids' in q or 'rationale' in q for q in questions))
            self.assertEqual(sum(bool(a['expected_event_ids']) for a in answers),1)
            self.assertEqual(info['configs']['events']['rows'],1)
            (source/'logs.jsonl').write_text(logs+'\n')
            with self.assertRaisesRegex(ValueError,'hash changed'):build(source,semantic,root/'bad')
            self.assertFalse((root/'bad').exists())


if __name__=='__main__':unittest.main()
