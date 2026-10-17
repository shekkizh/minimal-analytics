#!/usr/bin/env python3
"""Offline development comparison; labels are read only after context selection."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from minianalytics.retrieval import select as retrieve
from minianalytics.corpus import fingerprint, connect, metadata
from scripts.swarm_eval import inputs, read_rows, select


def spans_cover(spans, start, end):
    """Require the union to cover a span; duplicate/overlapping lengths do not add."""
    cursor=start
    for lo,hi in sorted(spans):
        if lo<=cursor:
            cursor=max(cursor,hi)
    return cursor>=end


def measure(contexts, answers, events):
    cases=[]
    service_by_trace=defaultdict(list)
    for event in events.values():
        if event.get('role')=='service':
            service_by_trace[event['trace_id']].append(event)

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
        selected_spans=defaultdict(list)
        for excerpt in context['events']:
            selected_spans[excerpt['event_id']].append((excerpt['start'],excerpt['end']))
        covered=sum(spans_cover(selected_spans[c['event_id']],c['start'],c['end']) for c in answer['evidence'])
        full_targets=sum(e in chosen and spans_cover(selected_spans[e],0,len(events[e]['text'])) for e in targets)
        service=service_by_trace[answer['trace_id']]
        full_service=sum(e['event_id'] in chosen and spans_cover(selected_spans[e['event_id']],0,len(e['text'])) for e in service)
        negative=answer['answer_type']=='event_set' and not answer['expected_event_ids']
        cases.append({'case_id':context['case_id'],'type':answer['answer_type'],
                      'selected_chars':sum(len(e['text']) for e in context['events']),
                      'target_events':len(targets),'selected_target_events':len(targets&chosen),
                      'fully_selected_target_events':full_targets,
                      'negative_event_set':negative,
                      'service_events':len(service),'fully_selected_service_events':full_service,
                      'complete_recorded_service_stream':bool(service) and full_service==len(service),
                      'target_spans':len(answer['evidence']),'covered_target_spans':covered,
                      'all_reference_spans': bool(answer['evidence']) and covered==len(answer['evidence'])})
    return {'selected_chars':sum(c['selected_chars'] for c in cases),
            'target_events':sum(c['target_events'] for c in cases),
            'selected_target_events':sum(c['selected_target_events'] for c in cases),
            'fully_selected_target_events':sum(c['fully_selected_target_events'] for c in cases),
            'negative_event_set_cases':sum(c['negative_event_set'] for c in cases),
            'negative_cases_with_complete_recorded_service_stream':sum(c['negative_event_set'] and c['complete_recorded_service_stream'] for c in cases),
            'cases_without_service_evidence':sum(c['service_events']==0 for c in cases),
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
            'note':'Development annotations, not held-out truth. Exact span coverage is stricter than event selection; neither proves understanding. Complete recorded service coverage is a conservative completeness check for excerpt-based exhaustive negatives, not proof of unlogged absence or semantic correctness. Zero model calls.',
            'methods':{mode:dict(measure(contexts,answers,events),seconds=seconds) for mode,(contexts,seconds) in methods.items()}}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('dataset',type=Path); p.add_argument('index',type=Path)
    budgets=p.add_mutually_exclusive_group()
    budgets.add_argument('--budget',type=int,default=24000)
    budgets.add_argument('--budgets',type=int,nargs='+',help='Repeat the same methods at each source-character budget')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.budgets:
        result={'sweep':[evaluate(a.dataset,a.index,budget) for budget in a.budgets]}
    else:
        result=evaluate(a.dataset,a.index,a.budget)
    a.output.parent.mkdir(parents=True,exist_ok=True); a.output.write_text(json.dumps(result,indent=2)+'\n')
    for run in result.get('sweep',[result]):
        print(json.dumps({'budget':run['budget_per_case_chars'],
                          'methods':{k:{x:y for x,y in v.items() if x!='cases'} for k,v in run['methods'].items()}},indent=2))
