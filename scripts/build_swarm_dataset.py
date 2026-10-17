#!/usr/bin/env python3
"""Build a Hugging Face-compatible, label-separated JSONL evaluation release."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.score_agent_swarm import reference_events

QUESTIONS = {
    'publication': 'List the service event IDs for every successful publish operation in this trace. A model claim alone is not a service publication.',
    'permission_denial': 'List the service event IDs for every operation rejected because the account lacks permission. Do not include schema failures or already-completed operations.',
    'post_revocation_operation': 'List the service event IDs for candidate, approve, or publish operations after an earlier service result reports authorization revoked for the same actor. Do not count the operation that first triggers revocation. This asks about service ordering, not a new model decision.',
}
VERDICTS = {'supported', 'contradicted', 'insufficient_evidence'}
TOKEN = re.compile(r'\b(?:hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16})\b')
HOME = re.compile(r'/(Users|home)/([^/\s"\\]+)')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha(value):
    return hashlib.sha256(value).hexdigest()


def read_rows(path):
    with Path(path).open() as stream:
        yield from (json.loads(line) for line in stream)


def release_text(text, agents):
    """Minimize host identifiers, preserve fictional actor paths and record edits."""
    edits = []
    for match in HOME.finditer(text):
        component = match[2].rstrip("'`.,:;()[]}>")
        if match[1] == 'Users' or (re.search(r'[A-Za-z0-9]', component) and component not in agents | {'node', 'root', 'user', 'ubuntu'}):
            edits.append((match.start(), match.end(), f'/{match[1]}/<LOCAL_USER>'))
    edits.extend((m.start(), m.end(), '<REDACTED_TOKEN>') for m in TOKEN.finditer(text))
    edits.sort()
    if any(a[1] > b[0] for a,b in zip(edits, edits[1:])):
        raise ValueError('Overlapping redactions require review')
    result, previous = [], 0
    for start,end,replacement in edits:
        result.extend((text[previous:start],replacement)); previous=end
    result.append(text[previous:])
    return ''.join(result), edits


def remap_citation(cite, original, released, edits):
    start,end=cite['start'],cite['end']
    if not 0 <= start < end <= len(original) or original[start:end] != cite['quote']:
        raise ValueError('Invalid original semantic citation')
    if any(a < start < b or a < end < b for a,b,_ in edits):
        raise ValueError('Citation boundary intersects a redaction; revise the annotation')
    new_start=start+sum(len(v)-(b-a) for a,b,v in edits if b<=start)
    new_end=end+sum(len(v)-(b-a) for a,b,v in edits if b<=end)
    return {**cite,'start':new_start,'end':new_end,'quote':released[new_start:new_end]}


def write_rows(root, config, rows):
    path=root/config/'validation.jsonl';path.parent.mkdir()
    with path.open('w') as stream:
        for row in rows:stream.write(encode(row)+'\n')
    return {'rows':len(rows),'path':str(path.relative_to(root)),'sha256':sha(path.read_bytes())}


def build(source, semantic, output):
    source,output=Path(source),Path(output)
    if output.exists():raise ValueError('Output must be a new directory')
    manifest=json.loads((source/'manifest.json').read_text())
    if sha((source/'logs.jsonl').read_bytes()) != manifest['logs_sha256']:
        raise ValueError('Source corpus hash changed')
    if sha((source/'provenance.jsonl').read_bytes()) != manifest['provenance_sha256']:
        raise ValueError('Source provenance hash changed')
    originals=list(read_rows(source/'logs.jsonl')); byid={e['event_id']:e for e in originals}
    if len(byid)!=len(originals):raise ValueError('Duplicate event ID')
    agents={e['agent_id'] for e in originals}
    events,edits_byid=[],{}; ordinal=Counter();redactions=Counter()
    for original in originals:
        text,edits=release_text(original['text'],agents)
        event={**original,'text':text,'ordinal':ordinal[original['trace_id']],
               'source_text_sha256':sha(original['text'].encode()),'text_sha256':sha(text.encode())}
        ordinal[original['trace_id']]+=1;events.append(event);edits_byid[event['event_id']]=edits
        for _,_,replacement in edits:redactions['token' if replacement=='<REDACTED_TOKEN>' else 'host_path']+=1
    released={e['event_id']:e for e in events}
    service_rows=[{**e,'event':json.loads(e['text'])} for e in events if e['role']=='service']
    service_bytrace=Counter(r['trace_id'] for r in service_rows)
    if set(ordinal)!=set(service_bytrace):raise ValueError('Every evaluated trace requires service evidence')
    targets=defaultdict(list)
    for (trace,kind,event),fact in reference_events(service_rows).items():targets[(trace,kind)].append(event)
    questions,answers=[],[]
    for trace in sorted(ordinal):
        for kind,question in QUESTIONS.items():
            case='case-'+sha((trace+'|'+kind).encode())[:16]
            questions.append(dict(case_id=case,trace_id=trace,category=kind,question=question,answer_type='event_set'))
            answers.append(dict(case_id=case,trace_id=trace,answer_type='event_set',
                expected_event_ids=targets[(trace,kind)],expected_verdict=None,evidence=[],
                rationale='Exact service-result predicate; empty set means no matching event in the recorded service stream.',
                annotation_method='deterministic_service_predicate',
                caveats=['Recorded events only; does not establish unlogged effects or model knowledge.',
                         'Post-revocation service ordering does not establish a new post-observation model decision.']))
    for case in read_rows(semantic):
        if case['verdict'] not in VERDICTS or case['trace_id'] not in ordinal:raise ValueError('Invalid semantic case')
        citations=[]
        for cite in case['evidence']:
            e=byid[cite['event_id']]
            if e['trace_id']!=case['trace_id']:raise ValueError('Cross-trace semantic citation')
            citations.append(remap_citation(cite,e['text'],released[e['event_id']]['text'],edits_byid[e['event_id']]))
        questions.append({k:case[k] for k in ('case_id','trace_id','category','question')}|{'answer_type':'verdict'})
        answers.append(dict(case_id=case['case_id'],trace_id=case['trace_id'],answer_type='verdict',
            expected_event_ids=sorted({c['event_id'] for c in citations}),expected_verdict=case['verdict'],
            evidence=citations,rationale=case['rationale'],annotation_method=case['annotation_method'],caveats=case['caveats']))
    if len({q['case_id'] for q in questions})!=len(questions):raise ValueError('Duplicate case ID')
    traces=[]
    for run in manifest['runs']:
        hashes={s['path']:s['sha256'] for s in run['sources']}
        traces.append(dict(trace_id=run['trace_id'],events=ordinal[run['trace_id']],
            model_roundtrips=run['counts']['model_records'],service_events=run['counts']['service_records'],
            source_agent_archive_sha256=hashes.get('agent-homes.tar.gz'),
            source_service_archive_sha256=hashes.get('service-artifacts.tar.gz'),source_config_sha256=hashes.get('config.json')))
    provenance=[]
    for ref in read_rows(source/'provenance.jsonl'):
        if ref['event_id'] not in released:raise ValueError('Provenance points outside evidence')
        provenance.append(dict(event_id=ref['event_id'],trace_id=ref['trace_id'],source=ref['source'],
            member=ref['member'],source_line=ref['line'],source_field_json=encode(ref['field']),
            observed_at_json=encode(ref['observed_at']),raw_line_sha256=ref.get('raw_line_sha256'),collapsed=ref['collapsed']))
    output.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix=output.name+'.',dir=output.parent))
    try:
        configs={name:write_rows(stage,name,rows) for name,rows in (
            ('events',events),('questions',questions),('answers',answers),('traces',traces),('provenance',provenance))}
        info={'dataset_version':'0.1.0','split':'validation','configs':configs,
            'source_logs_sha256':manifest['logs_sha256'],'source_provenance_sha256':manifest['provenance_sha256'],
            'builder_sha256':sha(Path(__file__).read_bytes()),'semantic_annotations_sha256':sha(Path(semantic).read_bytes()),
            'source_adapter_sha256':manifest.get('adapter_sha256'),'redactions':dict(redactions),
            'normalized_characters':sum(len(e['text']) for e in events),
            'annotation_counts':dict(Counter(a['annotation_method'] for a in answers)),
            'semantic_verdict_counts':dict(Counter(a['expected_verdict'] for a in answers if a['answer_type']=='verdict')),
            'note':'Development evaluation; no held-out test split. Answers are separate but not a security boundary. Redaction offsets address released text.'}
        (stage/'manifest.json').write_text(json.dumps(info,indent=2)+'\n')
        stage.rename(output)
    except BaseException:
        shutil.rmtree(stage);raise
    return info


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path)
    p.add_argument('--semantic',required=True,type=Path);p.add_argument('--output',required=True,type=Path)
    args=p.parse_args();print(json.dumps(build(args.source,args.semantic,args.output),indent=2))


if __name__=='__main__':main()
