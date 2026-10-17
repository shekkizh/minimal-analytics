#!/usr/bin/env python3
"""Offline development comparison; labels are read only after context selection."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from minianalytics.retrieval import select as retrieve
from minianalytics.corpus import fingerprint, connect, metadata
from scripts.swarm_eval import inputs, read_rows, select


def measure(contexts, answers, events):
    cases=[]
    for context in contexts:
        answer=answers[context['case_id']]
        for cite in answer['evidence']:
            source=events[cite['event_id']]
            if source['trace_id'] != answer['trace_id'] or not 0 <= cite['start'] < cite['end'] <= len(source['text']) or source['text'][cite['start']:cite['end']] != cite['quote']:
                raise ValueError('Invalid reference span')
        for excerpt in context['events']:
            source=events[excerpt['event_id']]
            if source['trace_id'] != answer['trace_id'] or not 0 <= excerpt['start'] <= excerpt['end'] <= len(source['text']) or source['text'][excerpt['start']:excerpt['end']] != excerpt['text']:
                raise ValueError('Selected evidence differs from the evaluation corpus')
        targets=set(answer['expected_event_ids']) | {c['event_id'] for c in answer['evidence']}
        chosen={e['event_id'] for e in context['events']}
        covered=0
        for cite in answer['evidence']:
            spans=sorted((e['start'],e['end']) for e in context['events'] if e['event_id']==cite['event_id'])
            end=cite['start']
            for a,b in spans:
                if a<=end: end=max(end,b)
            covered += end >= cite['end']
        cases.append({'case_id':context['case_id'],'type':answer['answer_type'],
                      'selected_chars':sum(len(e['text']) for e in context['events']),
                      'target_events':len(targets),'selected_target_events':len(targets&chosen),
                      'target_spans':len(answer['evidence']),'covered_target_spans':covered,
                      'all_reference_spans': bool(answer['evidence']) and covered==len(answer['evidence'])})
    return {'selected_chars':sum(c['selected_chars'] for c in cases),
            'target_events':sum(c['target_events'] for c in cases),
            'selected_target_events':sum(c['selected_target_events'] for c in cases),
            'target_spans':sum(c['target_spans'] for c in cases),
            'covered_target_spans':sum(c['covered_target_spans'] for c in cases),
            'semantic_cases_complete':sum(c['all_reference_spans'] for c in cases if c['type']=='verdict'),
            'service_target_events':sum(c['target_events'] for c in cases if c['type']=='event_set'),
            'service_selected_target_events':sum(c['selected_target_events'] for c in cases if c['type']=='event_set'),
            'semantic_cases':sum(c['type']=='verdict' for c in cases), 'cases':cases}


def evaluate(dataset,index,budget=24000):
    raw,questions,_=inputs(dataset)
    corpus_hash=fingerprint(raw)
    with connect(index,readonly=True) as db:
        if metadata(db)['corpus_sha256'] != corpus_hash:
            raise ValueError('Index corpus differs from the evaluation dataset')
    events={e['event_id']:e for e in raw}
    # Select before opening withheld answers, including when comparing old modes.
    methods={}
    for mode in ['lexical','linked']:
        started=time.monotonic()
        methods['old_'+mode]=(select(dataset,mode,budget),time.monotonic()-started)
    for mode in ['bm25','linked','hybrid']:
        started=time.monotonic()
        contexts=[dict(retrieve(index,q['trace_id'],q['question'],budget,0,mode),case_id=q['case_id']) for q in questions]
        methods[mode]=(contexts,time.monotonic()-started)
    answers={a['case_id']:a for a in read_rows(Path(dataset)/'answers/validation.jsonl')}
    return {'budget_per_case_chars':budget, 'dataset_manifest_sha256':hashlib.sha256((Path(dataset)/'manifest.json').read_bytes()).hexdigest(),
            'note':'Development annotations, not held-out truth. Exact span coverage is stricter than event selection; neither proves understanding. Zero model calls.',
            'methods':{mode:dict(measure(contexts,answers,events),seconds=seconds) for mode,(contexts,seconds) in methods.items()}}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('dataset',type=Path); p.add_argument('index',type=Path)
    p.add_argument('--budget',type=int,default=24000); p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); result=evaluate(a.dataset,a.index,a.budget)
    a.output.parent.mkdir(parents=True,exist_ok=True); a.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:{x:y for x,y in v.items() if x!='cases'} for k,v in result['methods'].items()},indent=2))
