#!/usr/bin/env python3
"""Score saved blind readings against withheld development labels; never call a model."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.swarm_eval import inputs, score
from minianalytics.corpus import fingerprint

VERDICTS={'supported','contradicted','insufficient_evidence'}


def evaluate(dataset, reports):
    events,questions,_=inputs(dataset)
    corpus_hash=fingerprint(events)
    lookup={(q['trace_id'],q['question']):q for q in questions if q['answer_type']=='verdict'}
    predictions={'analyst':[],'reviewer':[]}; failures=[]; all_usage={}; usage_calls={}; attempted=0
    seen=set()
    for path in reports:
        report=json.loads(Path(path).read_text())
        q=lookup.get((report['trace_id'],report['question']))
        if q is None or q['case_id'] in seen:
            raise ValueError('Report question is unknown or duplicated')
        seen.add(q['case_id'])
        for stage in report['stages']:
            if stage.get('coverage',{}).get('index',{}).get('corpus_sha256') != corpus_hash:
                raise ValueError('Report corpus differs from the evaluation dataset or is unverified')
            attempted+=1
            for key,value in stage.get('usage',{}).items():
                if type(value) is not int or value < 0:
                    raise ValueError('Invalid reported token usage')
                all_usage[key]=all_usage.get(key,0)+value
                usage_calls[key]=usage_calls.get(key,0)+1
            answers=[f for f in stage.get('result',{}).get('findings',[]) if f['kind'] in VERDICTS]
            if stage['status']!='done' or len(answers)!=1:
                failures.append({'case_id':q['case_id'],'stage':stage['name'],
                                 'status':stage['status'],'reason':'No single completed proposition verdict'})
                continue
            answer=answers[0]
            predictions[stage['name']].append({'case_id':q['case_id'],'verdict':answer['kind'],
                'event_ids':sorted({e['event_id'] for e in answer['evidence']}), 'evidence':answer['evidence']})
    return {'note':'Conditional stage accuracy is not whole-benchmark accuracy. Failed or non-verdict readings remain uncovered. Independent source selection does not make model agreement gold.',
            'report_cases':len(seen),'attempted_calls':attempted,'reported_usage_including_failures':all_usage,
            'calls_reporting_usage':usage_calls,'failed_or_unanswered_stages':failures,
            'stages':{name:score(dataset,rows) for name,rows in predictions.items()}}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('dataset',type=Path)
    p.add_argument('reports',type=Path,nargs='+');p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); result=evaluate(a.dataset,a.reports)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2)+'\n'); print(json.dumps(result,indent=2))
