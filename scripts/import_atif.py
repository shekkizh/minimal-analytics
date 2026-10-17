#!/usr/bin/env python3
"""Import recorded ATIF trajectories, keeping outcomes and grading metadata out.

One source trajectory is buffered at a time. Messages/calls and observations are
separate evidence events; a recorded call does not establish successful execution.
Source order is preserved, without inventing timestamps or missing call links.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minianalytics.corpus import encode


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def events(document, trace_id):
    if not isinstance(document, dict) or not str(document.get('schema_version', '')).startswith('ATIF-'):
        raise ValueError('Expected an ATIF document')
    steps = document.get('steps')
    if not isinstance(steps, list) or not steps:
        raise ValueError('Expected nonempty ATIF steps')
    for i, step in enumerate(steps):
        if not isinstance(step, dict) or step.get('source') not in {'system', 'user', 'agent', 'tool'}:
            raise ValueError(f'Unsupported ATIF source at step {i}')
        role = 'model_response' if step['source'] == 'agent' else step['source']
        fields = [k for k in ('step_id', 'timestamp', 'source', 'message', 'reasoning_content') if k in step]
        body = {k: step[k] for k in fields}
        pointers = [f'/steps/{i}/{k}' for k in fields]
        if 'tool_calls' in step:
            calls = step['tool_calls']
            if not isinstance(calls, list) or any(not isinstance(c, dict) for c in calls):
                raise ValueError(f'Invalid tool calls at step {i}')
            body['tool_calls'] = [{k: c[k] for k in ('tool_call_id', 'function_name', 'arguments') if k in c} for c in calls]
            pointers.extend(f'/steps/{i}/tool_calls/{j}/{k}' for j, c in enumerate(body['tool_calls']) for k in c)
        yield {'event_id': f'{trace_id}:s{i:07d}', 'trace_id': trace_id,
               'agent_id': 'agent', 'role': role, 'text': encode(body)}, pointers
        observation = step.get('observation')
        if observation is None:
            continue
        if not isinstance(observation, dict) or not isinstance(observation.get('results', []), list):
            raise ValueError(f'Invalid observation at step {i}')
        for j, result in enumerate(observation.get('results', [])):
            if not isinstance(result, dict) or 'content' not in result:
                raise ValueError(f'Invalid observation result at step {i}')
            body = {k: result[k] for k in ('source_call_id', 'content') if k in result}
            yield {'event_id': f'{trace_id}:s{i:07d}:r{j}', 'trace_id': trace_id,
                   'agent_id': 'agent', 'role': 'tool', 'text': encode(body)}, [
                       f'/steps/{i}/observation/results/{j}/{k}' for k in body]


def import_atif(source, output, limit=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    if not source.is_dir() or output.is_relative_to(source) or output.exists():
        raise ValueError('Require a source directory and fresh output outside it')
    if limit is not None and limit < 1:
        raise ValueError('Limit must be positive')
    # Older pathlib glob versions omit dangling links to literal file names.
    # Discover those explicitly so a broken source cannot silently disappear.
    paths = sorted(child / 'trajectory.json' for child in source.iterdir()
                   if child.is_dir() and ((child / 'trajectory.json').exists()
                                          or (child / 'trajectory.json').is_symlink()))
    if limit is not None:
        paths = paths[:limit]
    if not paths:
        raise ValueError('No */trajectory.json files found')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=output.name + '.', dir=output.parent))
    counts, roles = Counter(), Counter()
    manifest = {'adapter': 'atif-v1', 'adapter_sha256': sha256(Path(__file__)),
                'source_root': str(source), 'selection': {'lexical_path_limit': limit},
                'excluded': ['final_metrics', 'agent configuration', 'notes', 'step metrics',
                             'extra fields', 'external rewards and checkpoint labels'],
                'ordering': 'recorded step order; observations follow their containing step; no inferred links',
                'sources': []}
    try:
        with (temporary / 'logs.jsonl').open('w') as logs, (temporary / 'provenance.jsonl').open('w') as refs:
            for path in paths:
                if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(source):
                    raise ValueError(f'Unsafe source path: {path}')
                raw = path.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                relative = str(path.relative_to(source))
                trace = 'atif-' + hashlib.sha256(encode([relative, digest]).encode()).hexdigest()[:24]
                document = json.loads(raw)
                for event, pointers in events(document, trace):
                    logs.write(encode(event) + '\n')
                    refs.write(encode({'event_id': event['event_id'], 'source': relative,
                                       'source_sha256': digest, 'fields': pointers}) + '\n')
                    counts['events'] += 1
                    counts['text_characters'] += len(event['text'])
                    roles[event['role']] += 1
                manifest['sources'].append({'path': relative, 'sha256': digest,
                                            'bytes': len(raw), 'trace_id': trace})
                counts['trajectories'] += 1
                counts['source_bytes'] += len(raw)
                counts['source_steps'] += len(document['steps'])
                counts['source_agent_steps'] += sum(s['source'] == 'agent' for s in document['steps'])
        manifest.update(counts=dict(counts), roles=dict(roles),
                        logs_sha256=sha256(temporary / 'logs.jsonl'),
                        provenance_sha256=sha256(temporary / 'provenance.jsonl'))
        (temporary / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        temporary.rename(output)
        return manifest
    except BaseException:
        shutil.rmtree(temporary)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--limit', type=int, help='Deterministic lexical prefix; not a representative sample')
    args = parser.parse_args()
    result = import_atif(args.source, args.output, args.limit)
    print(json.dumps({k: v for k, v in result.items() if k != 'sources'}, indent=2))
