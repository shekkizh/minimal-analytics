import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from minianalytics.corpus import connect, payload, ingest, cut, encode

spec = importlib.util.spec_from_file_location('run_witness_study', Path(__file__).resolve().parents[1] / 'scripts/run_witness_study.py')
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)


class WitnessPreparationTests(unittest.TestCase):
    def test_full_text_coverage_and_annotation_exclusion(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            texts = ['alpha\x00β' * 20, 'second page says “reply”' * 10]
            rows = [dict(event_id=f'e{i}', trace_id=f'page{i}', agent_id='unknown', role='change', text=t)
                    for i, t in enumerate(texts)]
            (root/'events').write_text(''.join(json.dumps(r)+'\n' for r in rows))
            (root/'provenance').write_text(''.join(json.dumps({'event_id':r['event_id'],
                'text_sha256':hashlib.sha256(r['text'].encode()).hexdigest(),
                'source_start':0, 'source_end':len(r['text']),
                'investigator_label':'SECRET_GOLD'})+'\n' for r in rows))
            result = study.prepare(root/'events', root/'provenance', root/'prepared', 64,
                                   metadata_mode='ids', packing='legacy')
            self.assertEqual(result['source_chars'], sum(map(len,texts)))
            self.assertNotIn('SECRET_GOLD', (root/'prepared/logs.jsonl').read_text())
            restored = {r['event_id']:'' for r in rows}
            with connect(root/'prepared/corpus.sqlite') as db:
                # Cut IDs are content hashes, so reconstruct by exact source offsets.
                pieces = {k:[] for k in restored}
                for cut in db.execute('SELECT cut_id FROM cuts'):
                    for e in payload(db,cut[0])['events']:
                        if e['event_id'] in pieces:
                            pieces[e['event_id']].append((e['start'],e['text']))
            for row in rows:
                self.assertEqual(''.join(t for _,t in sorted(pieces[row['event_id']])), row['text'])

    def test_missing_and_duplicate_mapping_fail(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root/'events').write_text(json.dumps(dict(event_id='e',trace_id='p',agent_id='u',role='change',text='x'))+'\n')
            for name, text in [('missing',''), ('duplicate','{"event_id":"e"}\n{"event_id":"e"}\n')]:
                (root/'provenance').write_text(text)
                with self.assertRaises(ValueError):
                    study.prepare(root/'events',root/'provenance',root/name)

    def test_reject_existing_destination(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(FileExistsError):
                study.prepare('unused','unused',root)

    def test_modified_delta_is_rejected_even_with_same_ids(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root/'events').write_text(json.dumps(dict(event_id='e',trace_id='p',agent_id='u',role='change',text='changed'))+'\n')
            (root/'provenance').write_text(json.dumps(dict(event_id='e',text_sha256=hashlib.sha256(b'original').hexdigest(),source_start=0,source_end=8))+'\n')
            with self.assertRaisesRegex(ValueError,'hash'):
                study.prepare(root/'events',root/'provenance',root/'out')

    def test_full_snapshot_check_catches_forged_mapping_hash(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            row=dict(event_id='e',trace_id='p',agent_id='u',role='change',text='changed')
            (root/'events').write_text(json.dumps(row)+'\n')
            (root/'provenance').write_text(json.dumps(dict(event_id='e',text_sha256=hashlib.sha256(b'changed').hexdigest(),source_event_id='raw',source_start=0,source_end=7))+'\n')
            (root/'source').write_text(json.dumps({'event_id':'raw','text':'original'})+'\n')
            with self.assertRaisesRegex(ValueError,'full source'):
                study.prepare(root/'events',root/'provenance',root/'out',snapshots=root/'source')

    def fixture(self, root):
        texts = ['alpha\x00β😀' * 150, 'second page says “reply”' * 30]
        rows = [dict(event_id=f'e{i}', trace_id=f'page{i}', agent_id='unknown', role='change', text=t)
                for i, t in enumerate(texts)]
        mappings = [dict(event_id=r['event_id'], source_event_id='raw' + r['event_id'],
                         source_start=2, source_end=2 + len(r['text']),
                         text_sha256=hashlib.sha256(r['text'].encode()).hexdigest(),
                         label='self-chosen', seq=7, time='2026-05-01', transition='edited_snapshot',
                         investigator_label='SECRET_GOLD') for r in rows]
        (root/'events').write_text(''.join(json.dumps(r)+'\n' for r in rows))
        (root/'provenance').write_text(''.join(json.dumps(r)+'\n' for r in mappings))
        (root/'snapshots').write_text(''.join(json.dumps({'event_id':'raw'+r['event_id'], 'text':'π:'+r['text']+' tail'})+'\n' for r in rows))
        return rows

    def test_paired_packing_repeats_whole_context_without_repeating_source(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            rows = self.fixture(root)
            result = study.prepare(root/'events', root/'provenance', root/'out', chars=512,
                                   snapshots=root/'snapshots')
            self.assertEqual(result['metadata_mode'], 'full')
            self.assertEqual(result['packing_mode'], 'paired')
            self.assertTrue(result['source_substrings_verified'])
            self.assertNotIn('SECRET_GOLD', (root/'out/logs.jsonl').read_text())
            audit = result['context_audit']
            for key in ['source_excerpts_without_context', 'source_excerpts_without_whole_context',
                        'source_excerpts_without_adjacent_whole_context', 'truncated_context_excerpt_occurrences',
                        'source_characters_missing', 'source_characters_repeated']:
                self.assertEqual(audit[key], 0, key)
            self.assertGreater(audit['repeated_metadata_characters'], 0)
            self.assertEqual(audit['source_characters_scheduled'], sum(len(r['text']) for r in rows))
            pieces = {r['event_id']: [] for r in rows}
            with connect(root/'out/corpus.sqlite') as db:
                for row in db.execute('SELECT cut_id FROM cuts'):
                    batch = payload(db, row['cut_id'])['events']
                    self.assertLessEqual(sum(len(e['text']) for e in batch), 512)
                    self.assertEqual(len(batch) % 2, 0)
                    for context, source in zip(batch[::2], batch[1::2]):
                        self.assertEqual(context['event_id'], source['event_id'] + ':context')
                        self.assertEqual(context['start'], 0)
                        details = json.loads(context['text'])
                        self.assertEqual(details['editor_label'], 'self-chosen')
                        self.assertEqual(details['revision_sequence'], 7)
                        self.assertEqual(details['observed_time'], '2026-05-01')
                        self.assertEqual(details['transition'], 'edited_snapshot')
                        pieces[source['event_id']].append((source['start'], source['text']))
            for row in rows:
                self.assertEqual(''.join(t for _, t in sorted(pieces[row['event_id']])), row['text'])

    def test_ids_legacy_recreates_original_logs_corpus_and_cut_identity(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            rows = self.fixture(root)
            expected = []
            for item in rows:
                context = {'page_trace_id': item['trace_id'], 'source_event_id': item['event_id'],
                           'note': 'Source-mapped change span; not a complete message or authenticated actor.'}
                expected.append({'event_id': item['event_id'] + ':context', 'trace_id': 'wiki-change-census',
                                 'agent_id': 'unknown', 'role': 'source_metadata', 'text': encode(context)})
                expected.append({**item, 'trace_id': 'wiki-change-census'})
            text = ''.join(encode(item) + '\n' for item in expected)
            (root/'original.jsonl').write_text(text)
            old_ingestion = ingest(root/'original.jsonl', root/'original.sqlite')
            old_cutting = cut(root/'original.sqlite', chars=64, overlap=0)
            result = study.prepare(root/'events', root/'provenance', root/'out', chars=64,
                                   snapshots=root/'snapshots', metadata_mode='ids', packing='legacy')
            self.assertEqual((root/'out/logs.jsonl').read_text(), text)
            self.assertEqual(result['source_input_sha256'], old_ingestion['sha256'])
            self.assertEqual(result['cut_sha256'], old_cutting['sha256'])
            self.assertEqual(result['cutting'], old_cutting)
            self.assertGreater(result['context_audit']['truncated_context_excerpt_occurrences'], 0)
            self.assertEqual(result['context_audit']['source_characters_missing'], 0)

    def test_paired_budget_too_small_for_context_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            self.fixture(root)
            with self.assertRaisesRegex(ValueError, 'whole context'):
                study.prepare(root/'events', root/'provenance', root/'out', chars=64)

    def make_summary_fixture(self, root):
        self.fixture(root)
        receipt = study.prepare(root/'events', root/'provenance', root/'prepared', chars=512,
                                snapshots=root/'snapshots')
        run = root/'run'
        run.mkdir()
        config = {'corpus_sha256': receipt['ingestion']['sha256'], 'cut_sha256': receipt['cutting']['sha256']}
        (run/'config.json').write_text(json.dumps(config))
        with connect(root/'prepared/corpus.sqlite') as db:
            cut_id = db.execute('SELECT cut_id FROM cuts LIMIT 1').fetchone()[0]
        with connect(run/'state.sqlite') as db:
            db.execute('CREATE TABLE jobs(cut_id TEXT, status TEXT, attempts INTEGER, result TEXT)')
            db.execute('INSERT INTO jobs VALUES(?,?,?,?)', (cut_id, 'error', 1, None))
            db.commit()
        total = receipt['cutting']['cuts']
        summary = {'total_cuts': total, 'done': 0, 'statuses': {'error': 1},
                   'not_attempted': total - 1, 'complete': False, 'cut_coverage': 0.0}
        (run/'summary.json').write_text(json.dumps(summary))
        (run/'findings.jsonl').write_text('')
        attempt = run/'attempts'/cut_id/'1'
        attempt.mkdir(parents=True)
        (attempt/'run.json').write_text(json.dumps({'returncode': 0, 'timed_out': False, 'usage': {'input_tokens': 10}}))
        return receipt, run, config, summary

    def test_summary_counts_validation_failures_and_repeated_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            receipt, run, _, _ = self.make_summary_fixture(root)
            result = study.summarize(root/'prepared', run)
            self.assertEqual(result['execution_failed_attempts'], 0)
            self.assertEqual(result['unsuccessful_or_interrupted_attempts'], 1)
            self.assertEqual(result['total_scheduled_chars_including_metadata'], receipt['context_audit']['total_characters_scheduled'])
            self.assertGreater(result['total_scheduled_chars_including_metadata'], result['unique_event_chars_including_metadata'])

    def test_summary_rejects_wrong_run_identity(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            _, run, config, _ = self.make_summary_fixture(root)
            config['corpus_sha256'] = '0' * 64
            (run/'config.json').write_text(json.dumps(config))
            with self.assertRaisesRegex(ValueError, 'Run identity'):
                study.summarize(root/'prepared', run)

    def test_summary_rejects_stale_completion_even_when_done_count_matches(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            _, run, _, summary = self.make_summary_fixture(root)
            for key, bad in [('complete', True), ('not_attempted', 0), ('statuses', {}), ('total_cuts', 999)]:
                with self.subTest(key=key):
                    (run/'summary.json').write_text(json.dumps({**summary, key: bad}))
                    with self.assertRaisesRegex(ValueError, 'stale'):
                        study.summarize(root/'prepared', run)

    def test_nonpositive_limit_rejected_before_corpus_access_or_model_calls(self):
        for limit in ['0', '-1']:
            with self.subTest(limit=limit), mock.patch.object(study, 'analyze') as model, \
                    mock.patch.object(study, 'connect') as database, \
                    mock.patch.object(sys, 'argv', ['run_witness_study.py', 'run', '--prepared', 'unused',
                                                  '--output', 'unused', '--limit', limit]):
                with self.assertRaises(SystemExit) as error:
                    study.main()
                self.assertEqual(error.exception.code, 2)
                model.assert_not_called()
                database.assert_not_called()


if __name__ == '__main__':
    unittest.main()
