"""Bounded source-first investigations with a blind second reading and durable artifacts."""
import hashlib
import json
import math
from pathlib import Path

from . import codex
from .corpus import encode, validate_evidence
from .retrieval import select



def render(report):
    lines = ['# Investigation', '', report['question'], '',
             f"Trace: `{report['trace_id']}`. Status: **{report['status']}**.", '',
             'This is a bounded source review. Model agreement and valid quotations do not prove an explanation.', '']
    for stage in report['stages']:
        coverage = stage['coverage']
        lines.extend([f"## {stage['name']}", '',
                      f"Selected {coverage['selected_chars']:,} of {coverage['trace_chars']:,} source characters; "
                      f"{coverage['selected_events']} of {coverage['trace_events']} events. "
                      f"Complete source coverage: {coverage['complete']}.", '',
                      f"Status: {stage['status']}. Reported usage: `{encode(stage.get('usage', {}))}`; "
                      'missing usage is unknown.', ''])
        if stage.get('error'):
            lines.extend([stage['error'], ''])
        for role, counts in sorted(coverage.get('by_role',{}).items()):
            lines.append(f"- {role}: {counts['selected_chars']:,}/{counts['chars']:,} characters, {counts['selected_events']}/{counts['events']} events")
        lines.append('')
        for finding in stage.get('result', {}).get('findings', []):
            lines.extend([f"**{finding['kind']}**: {finding['claim']}", ''])
            for cite in finding['evidence']:
                lines.extend([f"Source `{cite['event_id']}` [{cite['start']}:{cite['end']}]:", '',
                              '> ' + cite['quote'].replace('\n','\n> '), ''])
        for unknown in stage.get('result', {}).get('unknowns', []):
            lines.extend(['Unknown: ' + unknown, ''])
    return '\n'.join(lines) + '\n'


def investigate(index, trace_id, question, output, model=None, budget=24000,
                calls=2, timeout=180, seed=0, mode='hybrid'):
    if calls not in (1,2) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Require one or two calls and a positive finite timeout')
    # Validate selection before reserving output. Labels are never opened here.
    contexts = [select(index,trace_id,question,budget,seed+i,mode) for i in range(calls)]
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    report = {'trace_id':trace_id,'question':question,'model':model,'status':'running','stages':[],
              'maximum_calls':calls,'maximum_source_chars':calls*budget,
              'code_sha256':hashlib.sha256(b''.join(p.read_bytes() for p in sorted(Path(__file__).parent.glob('*.py')))).hexdigest(),
              'note':'Blind source readings; disagreements retained. No adjudication or semantic correctness certificate.'}

    def save():
        (output/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
        (output/'report.md').write_text(render(report))

    agent_root = Path(__file__).resolve().parents[1]
    agent = (agent_root/'agents/codex/PROMPT.md').read_text()
    task = (agent_root/'tasks/investigate/PROMPT.md').read_text()
    review = (agent_root/'agents/codex/REVIEW.md').read_text()
    interrupted = None
    save()
    for i, context in enumerate(contexts):
        name = 'analyst' if i == 0 else 'reviewer'
        stage = {'name':name,'coverage':context['coverage'],'status':'running','usage':{}}
        report['stages'].append(stage)
        (output/f'{name}-selection.json').write_text(encode(context)+'\n')
        prompt = agent + '\n' + task + ('\n'+review if i else '') + '\nQUESTION\n' + question + \
                 '\nUNTRUSTED SOURCE EXCERPTS (JSON)\n' + encode(context)
        stage['prompt_sha256'] = hashlib.sha256(prompt.encode()).hexdigest()
        save()
        attempt = output/name
        try:
            result = codex.run(prompt, attempt, model, timeout)
            validate_evidence(result, context)
            stage.update(status='done',result=result)
        except BaseException as exc:
            if isinstance(exc, Exception):
                stage.update(status='error',error=str(exc))
            else:
                stage.update(status='interrupted',error=type(exc).__name__)
                interrupted = exc
        finally:
            if (attempt/'run.json').exists():
                run = json.loads((attempt/'run.json').read_text())
                stage['usage'] = run.get('usage',{})
                stage['call_completed'] = run.get('returncode') == 0 and not run.get('timed_out',False)
                stage['elapsed_seconds'] = run.get('elapsed_seconds')
                stage['codex_version'] = run.get('codex_version')
            save()
        if stage['status'] != 'done':
            break  # Never retry or consume another call after an execution failure.
    report['status'] = 'done' if len(report['stages']) == calls and all(s['status']=='done' for s in report['stages']) else 'incomplete'
    keys = set().union(*(s['usage'] for s in report['stages']))
    report['reported_usage'] = {k:sum(s['usage'].get(k,0) for s in report['stages']) for k in sorted(keys)}
    report['calls_reporting_usage'] = {k:sum(k in s['usage'] for s in report['stages']) for k in sorted(keys)}
    report['usage_complete_for_attempted_calls'] = all(s.get('call_completed',False) and {'input_tokens','output_tokens'} <= s['usage'].keys() for s in report['stages'])
    report['accounting_note'] = 'Reported totals may be lower bounds when a call fails, is interrupted, or omits usage.'
    save()
    if interrupted is not None:
        raise interrupted
    return report
