#!/usr/bin/env python3
"""Pack all source-mapped wiki changes for a bounded, resumable discovery census.

No Hub annotations or retrieval targets enter analyst input. All generated
artifacts belong in ignored data/ or runs/. Uses the existing no-tools runner.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minianalytics.corpus import ingest, cut, connect, metadata, encode
from minianalytics.runner import analyze


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def paired_cut(corpus, chars):
    """Pack complete context plus a source excerpt, repeating context at splits."""
    with connect(corpus) as db:
        db.execute('DELETE FROM cuts')
        spans, size, count = [], 0, 0
        digest = hashlib.sha256()
        trace = 'wiki-change-census'

        def save():
            nonlocal spans, size, count
            body = encode({'trace_id': trace, 'spans': spans})
            cut_id = hashlib.sha256(body.encode()).hexdigest()
            db.execute('INSERT INTO cuts VALUES(?,?,?)', (cut_id, trace, encode(spans)))
            digest.update(cut_id.encode())
            count += 1
            spans, size = [], 0

        rows = iter(db.execute('SELECT event_id,role,text FROM events ORDER BY seq'))
        for context in rows:
            source = next(rows, None)
            if (source is None or context['role'] != 'source_metadata' or
                    context['event_id'] != source['event_id'] + ':context'):
                raise ValueError('Expected alternating context and source events')
            context_size, source_size = len(context['text']), len(source['text'])
            if context_size >= chars:
                raise ValueError('Character budget must fit a whole context and at least one source character')
            start = 0
            while start < source_size:
                if chars - size <= context_size:
                    if spans:
                        save()
                end = min(source_size, start + chars - size - context_size)
                spans.extend([
                    {'event_id': context['event_id'], 'start': 0, 'end': context_size},
                    {'event_id': source['event_id'], 'start': start, 'end': end},
                ])
                size += context_size + end - start
                start = end
                if start < source_size:
                    save()
        if spans:
            save()
        for key, value in {'cut_sha256': digest.hexdigest(), 'cut_chars': chars,
                           'overlap': 0, 'cuts': count}.items():
            db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, encode(value)))
        db.commit()
        return {'cuts': count, 'chars': chars, 'overlap': 0, 'sha256': digest.hexdigest()}


def context_coverage(corpus, source_ids):
    """Count actual scheduled character ranges, including repeated context."""
    with connect(corpus) as db:
        lengths = {r['event_id']: len(r['text']) for r in db.execute('SELECT event_id,text FROM events')}
        source_ranges = defaultdict(list)
        counts = Counter({key: 0 for key in (
            'source_excerpt_occurrences', 'context_excerpt_occurrences',
            'source_excerpts_without_context', 'source_excerpts_without_whole_context',
            'source_excerpts_without_adjacent_whole_context',
            'truncated_context_excerpt_occurrences', 'source_characters_scheduled',
            'metadata_characters_scheduled', 'source_characters_missing', 'source_characters_repeated',
        )})
        for row in db.execute('SELECT spans FROM cuts'):
            spans = json.loads(row['spans'])
            whole = {s['event_id'] for s in spans if s['start'] == 0 and s['end'] == lengths[s['event_id']]}
            present = {s['event_id'] for s in spans}
            for index, span in enumerate(spans):
                event_id = span['event_id']
                n = span['end'] - span['start']
                if event_id in source_ids:
                    context_id = event_id + ':context'
                    counts['source_excerpt_occurrences'] += 1
                    counts['source_characters_scheduled'] += n
                    counts['source_excerpts_without_context'] += context_id not in present
                    counts['source_excerpts_without_whole_context'] += context_id not in whole
                    prior = spans[index - 1] if index else None
                    counts['source_excerpts_without_adjacent_whole_context'] += not (
                        prior and prior['event_id'] == context_id and
                        prior['start'] == 0 and prior['end'] == lengths[context_id])
                    source_ranges[event_id].append((span['start'], span['end']))
                else:
                    counts['context_excerpt_occurrences'] += 1
                    counts['metadata_characters_scheduled'] += n
                    counts['truncated_context_excerpt_occurrences'] += span['start'] != 0 or span['end'] != lengths[event_id]
        for event_id in source_ids:
            cursor = 0
            for start, end in sorted(source_ranges[event_id]):
                counts['source_characters_missing'] += max(start - cursor, 0)
                counts['source_characters_repeated'] += max(min(end, cursor) - start, 0)
                cursor = max(cursor, end)
            counts['source_characters_missing'] += lengths[event_id] - cursor
        counts['source_events_covered'] = len(source_ranges)
        unique_metadata_chars = sum(n for event_id, n in lengths.items() if event_id not in source_ids)
        counts['repeated_metadata_characters'] = counts['metadata_characters_scheduled'] - unique_metadata_chars
        counts['total_characters_scheduled'] = counts['source_characters_scheduled'] + counts['metadata_characters_scheduled']
        return dict(counts)


def prepare(events, provenance, output, chars=120000, snapshots=None, metadata_mode='full', packing='paired'):
    """One global scheduling trace, retaining original event IDs and page metadata.

    Global order is adapter order, not asserted cross-agent chronology. Source
    text is unchanged. Exact provenance rows remain outside model input.
    """
    events, provenance, output = Path(events), Path(provenance), Path(output)
    if chars < 64:
        raise ValueError('chars must be at least 64')
    if metadata_mode not in {'ids', 'full'} or packing not in {'legacy', 'paired'}:
        raise ValueError('Invalid metadata or packing mode')
    if output.exists():
        raise FileExistsError('Use a new prepared corpus directory')
    mappings = {}
    for line in provenance.read_text().splitlines():
        item = json.loads(line)
        event_id = item['event_id']
        if event_id in mappings:
            raise ValueError('Duplicate provenance event ID')
        mappings[event_id] = item
    originals = None
    if snapshots is not None:
        originals = {}
        with Path(snapshots).open() as source:
            for line in source:
                item = json.loads(line)
                if item['event_id'] in originals:
                    raise ValueError('Duplicate full-source event ID')
                originals[item['event_id']] = item['text']
    output.mkdir(parents=True)
    count = source_chars = 0
    seen = set()
    with events.open() as source, (output / 'logs.jsonl').open('w') as dest:
        for line in source:
            item = json.loads(line)
            event_id = item['event_id']
            if event_id in seen or event_id not in mappings:
                raise ValueError('Duplicate event or missing source mapping')
            mapping = mappings[event_id]
            if hashlib.sha256(item['text'].encode('utf-8')).hexdigest() != mapping.get('text_sha256'):
                raise ValueError('Delta text hash disagrees with source mapping')
            start, end = mapping.get('source_start'), mapping.get('source_end')
            if type(start) is not int or type(end) is not int or not 0 <= start < end or end-start != len(item['text']):
                raise ValueError('Invalid source span length')
            if originals is not None:
                body = originals.get(mapping.get('source_event_id'))
                if body is None or body[start:end] != item['text']:
                    raise ValueError('Delta text differs from full source snapshot')
            seen.add(event_id)
            # Trace is the page identifier already emitted by the source adapter.
            # Do not copy arbitrary source annotations into model metadata.
            context = {'page_trace_id': item['trace_id'],
                       'source_event_id': event_id,
                       'note': 'Source-mapped change span; not a complete message or authenticated actor.'}
            if metadata_mode == 'full':
                context.update(editor_label=mapping.get('label'), revision_sequence=mapping.get('seq'),
                               observed_time=mapping.get('time'), transition=mapping.get('transition'))
            meta = {'event_id': event_id + ':context', 'trace_id': 'wiki-change-census',
                    'agent_id': 'unknown', 'role': 'source_metadata', 'text': encode(context)}
            dest.write(encode(meta) + '\n')
            dest.write(encode({**item, 'trace_id': 'wiki-change-census'}) + '\n')
            count += 1
            source_chars += len(item['text'])
    if seen != set(mappings):
        raise ValueError('Provenance includes missing events')
    corpus = output / 'corpus.sqlite'
    ingestion = ingest(output / 'logs.jsonl', corpus)
    cutting = cut(corpus, chars=chars, overlap=0) if packing == 'legacy' else paired_cut(corpus, chars)
    coverage = context_coverage(corpus, seen)
    if coverage['source_characters_missing'] or coverage['source_characters_repeated']:
        raise ValueError('Prepared cuts do not cover source text exactly once')
    if packing == 'paired' and coverage['source_excerpts_without_adjacent_whole_context']:
        raise ValueError('Paired cuts lost source context')
    receipt = {'events_sha256': sha(events), 'provenance_sha256': sha(provenance),
               'source_events': count, 'source_chars': source_chars,
               'metadata_events': count, 'ingestion': ingestion, 'cutting': cutting,
               'metadata_mode': metadata_mode, 'packing_mode': packing,
               'context_audit': coverage,
               'source_input_sha256': ingestion['sha256'], 'cut_sha256': cutting['sha256'],
               'ordering': 'Source adapter order; no cross-agent chronology asserted',
               'selection': 'All nonempty source change spans; no relevance selection',
               'source_snapshot_sha256': sha(snapshots) if snapshots is not None else None,
               'source_substrings_verified': snapshots is not None,
               'code_sha256': sha(__file__)}
    (output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    return receipt


def summarize(prepared, run):
    prepared, run = Path(prepared), Path(run)
    receipt = json.loads((prepared / 'receipt.json').read_text())
    summary = json.loads((run / 'summary.json').read_text())
    config = json.loads((run / 'config.json').read_text())
    with connect(prepared / 'corpus.sqlite') as db:
        info = metadata(db)
        cut_ids = {r[0] for r in db.execute('SELECT cut_id FROM cuts')}
    if info['sha256'] != config['corpus_sha256'] or info['cut_sha256'] != config['cut_sha256']:
        raise ValueError('Run identity does not match the prepared corpus and cuts')
    if receipt['ingestion']['sha256'] != info['sha256'] or receipt['cutting']['sha256'] != info['cut_sha256']:
        raise ValueError('Prepared receipt does not match corpus metadata')
    usage = {}; attempts = failures = 0
    models = set(); elapsed = 0
    for path in sorted((run / 'attempts').glob('*/*/run.json')):
        record = json.loads(path.read_text()); attempts += 1
        failures += record.get('returncode') != 0 or record.get('timed_out', False)
        models.add(str(record.get('requested_model')))
        elapsed += record.get('elapsed_seconds', 0)
        for key, value in record.get('usage', {}).items():
            usage[key] = usage.get(key, 0) + value
    kinds = {}; cited_events = set()
    for line in (run / 'findings.jsonl').read_text().splitlines():
        finding = json.loads(line)
        kinds[finding['kind']] = kinds.get(finding['kind'], 0) + 1
        cited_events.update(e['event_id'] for e in finding['evidence'])
    with connect(prepared / 'corpus.sqlite') as db:
        unique_chars = sum(len(r[0]) for r in db.execute('SELECT text FROM events'))
        all_chars = sum(s['end'] - s['start'] for r in db.execute('SELECT spans FROM cuts') for s in json.loads(r[0]))
    with connect(run / 'state.sqlite') as db:
        jobs = list(db.execute('SELECT cut_id,status,attempts,result FROM jobs'))
    statuses = dict(Counter(j['status'] for j in jobs))
    done = statuses.get('done', 0)
    expected = {'total_cuts': info['cuts'], 'done': done, 'statuses': statuses,
                'not_attempted': info['cuts'] - len(jobs), 'complete': done == info['cuts'],
                'cut_coverage': done / info['cuts'] if info['cuts'] else None}
    if any(j['cut_id'] not in cut_ids for j in jobs) or any(summary.get(k) != v for k, v in expected.items()):
        raise ValueError('Export summary is stale or inconsistent with job state')
    rejected_attempts = sum(j['attempts'] - int(j['status'] == 'done') for j in jobs)
    capped = sum(len(json.loads(j['result'])['findings']) >= 12 for j in jobs if j['status'] == 'done')
    return {'preparation': receipt, 'analysis': summary, 'attempts': attempts,
            'execution_failed_attempts': failures,
            'unsuccessful_or_interrupted_attempts': rejected_attempts,
            'completed_windows_at_output_cap': capped, 'requested_models': sorted(models),
            'reported_usage': usage, 'summed_call_seconds': round(elapsed, 3),
            'findings_by_kind': kinds, 'cited_event_count': len(cited_events),
            'total_scheduled_chars_including_metadata': all_chars,
            'unique_event_chars_including_metadata': unique_chars,
            'semantics': 'Exploratory candidates, not adjudicated incidents. Exact citations establish provenance only.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('--events', required=True); prep.add_argument('--provenance', required=True)
    prep.add_argument('--snapshots', required=True, help='Original full-snapshot normalized logs for substring verification')
    prep.add_argument('--output', required=True); prep.add_argument('--chars', type=int, default=120000)
    prep.add_argument('--metadata', choices=('ids', 'full'), default='full', help='ids reproduces the original discovery metadata')
    prep.add_argument('--packing', choices=('legacy', 'paired'), default='paired', help='paired repeats whole context with each source excerpt')
    run = sub.add_parser('run')
    run.add_argument('--prepared', required=True); run.add_argument('--output', required=True)
    run.add_argument('--workers', type=int, default=6); run.add_argument('--timeout', type=float, default=300)
    run.add_argument('--model'); run.add_argument('--limit', type=int)
    report = sub.add_parser('summarize')
    report.add_argument('--prepared', required=True); report.add_argument('--run', required=True)
    report.add_argument('--output', required=True)
    args = p.parse_args()
    if args.command == 'prepare':
        result = prepare(args.events, args.provenance, args.output, args.chars, args.snapshots, args.metadata, args.packing)
    elif args.command == 'run':
        if args.limit is not None and args.limit <= 0:
            p.error('--limit must be positive')
        corpus = Path(args.prepared) / 'corpus.sqlite'
        with connect(corpus) as db:
            total = metadata(db)['cuts']
        result = analyze(corpus, args.output, Path(__file__).resolve().parents[1] / 'tasks/witness/PROMPT.md',
                         args.model, args.workers, total if args.limit is None else args.limit, args.timeout)
    else:
        result = summarize(args.prepared, args.run)
        Path(args.output).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
