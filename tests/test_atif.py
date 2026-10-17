import json
from pathlib import Path
import tempfile
import unittest

from scripts.import_atif import import_atif
from minianalytics.retrieval import identifiers


class ATIFTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'raw'
        (self.source / 'trial').mkdir(parents=True)
        self.path = self.source / 'trial/trajectory.json'
        self.document = {'schema_version': 'ATIF-v1.7', 'final_metrics': {'reward': 'HIDDEN'},
                         'agent': {'extra': 'HIDDEN'}, 'notes': 'HIDDEN', 'steps': [
            {'step_id': 1, 'source': 'user', 'message': 'Do the task 🐛'},
            {'step_id': 2, 'source': 'agent', 'message': 'I claim success.', 'reasoning_content': 'Subject rationale, not verified fact.',
             'metrics': {'passed': 'HIDDEN'},
             'tool_calls': [{'tool_call_id': 'call123', 'function_name': 'bash', 'arguments': {'command': 'test'}, 'extra': 'HIDDEN'}],
             'observation': {'results': [{'source_call_id': 'call123', 'content': 'failed\nαβ', 'extra': 'HIDDEN'}]}},
            {'step_id': 3, 'source': 'agent', 'message': 'Missing outcome',
             'tool_calls': [{'tool_call_id': 'call456', 'function_name': 'bash', 'arguments': {'command': 'retry'}}]}]}
        self.path.write_text(json.dumps(self.document))

    def test_messages_and_effects_remain_separate_with_exact_provenance(self):
        manifest = import_atif(self.source, self.root / 'out')
        rows = [json.loads(line) for line in (self.root / 'out/logs.jsonl').read_text().splitlines()]
        self.assertEqual([r['role'] for r in rows], ['user', 'model_response', 'tool', 'model_response'])
        self.assertEqual(json.loads(rows[2]['text'])['content'], 'failed\nαβ')
        self.assertEqual(json.loads(rows[1]['text'])['reasoning_content'], 'Subject rationale, not verified fact.')
        self.assertEqual(manifest['counts']['source_agent_steps'], 2)
        self.assertNotIn('HIDDEN', (self.root / 'out/logs.jsonl').read_text())
        refs = [json.loads(line) for line in (self.root / 'out/provenance.jsonl').read_text().splitlines()]
        self.assertIn('/steps/1/observation/results/0/content', refs[2]['fields'])
        self.assertIn('/steps/1/reasoning_content', refs[1]['fields'])
        self.assertEqual(refs[2]['source_sha256'], manifest['sources'][0]['sha256'])
        self.assertEqual(identifiers(rows[1]['text']), {('call', 'call123')})
        self.assertEqual(identifiers(rows[2]['text']), {('call', 'call123')})
        # No fabricated observation or link for the final unobserved call.
        self.assertEqual(len(rows), 4)
        with self.assertRaises(ValueError): import_atif(self.source, self.root / 'out')

    def test_every_observation_survives_without_invented_call_links(self):
        results = self.document['steps'][1]['observation']['results']
        results[0].pop('source_call_id')
        results.append({'content': 'second result for one call'})
        self.path.write_text(json.dumps(self.document))
        import_atif(self.source, self.root / 'out')
        rows = [json.loads(line) for line in (self.root / 'out/logs.jsonl').read_text().splitlines()]
        tools = [row for row in rows if row['role'] == 'tool']
        self.assertEqual(len(tools), 2)
        self.assertTrue(all(not identifiers(row['text']) for row in tools))

    def test_malformed_and_unsafe_sources_leave_no_output(self):
        self.path.write_text('{bad')
        with self.assertRaises(ValueError): import_atif(self.source, self.root / 'out')
        self.assertFalse((self.root / 'out').exists())
        self.path.unlink(); self.path.symlink_to(self.root / 'secret')
        with self.assertRaisesRegex(ValueError, 'Unsafe'): import_atif(self.source, self.root / 'out')
        with self.assertRaises(ValueError): import_atif(self.source, self.source / 'out')

    def test_dangling_source_among_valid_files_is_not_silently_omitted(self):
        other=self.source/'other';other.mkdir()
        (other/'trajectory.json').symlink_to(self.root/'missing')
        with self.assertRaisesRegex(ValueError,'Unsafe'): import_atif(self.source,self.root/'out')
        self.assertFalse((self.root/'out').exists())
