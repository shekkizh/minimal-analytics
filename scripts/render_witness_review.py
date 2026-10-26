#!/usr/bin/env python3
"""Render a local, self-contained source-review ledger; no network or dependencies."""
import argparse
import html
import json
from pathlib import Path


def rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def esc(value):
    return html.escape(str(value), quote=True)


def render(prepared, reviewed, snapshots, output):
    prepared, reviewed = Path(prepared), Path(reviewed)
    candidates = rows(prepared/'candidates.jsonl')
    reviews = {row['candidate_id']:row for row in rows(reviewed/'reviews.jsonl')}
    originals = {row['event_id']:row['text'] for row in rows(snapshots) if row['role']=='wiki_revision'}
    cards = []
    for candidate in candidates:
        review = reviews.get(candidate['candidate_id'], {'verdict':'unreviewed'})
        citations = [('Discovery', e) for e in candidate['evidence']] + [('Review', e) for e in review.get('evidence', [])]
        source_ids = sorted({e['event_id'] for _, e in citations})
        parts = [f'<article data-kind="{esc(candidate["kind"])}" data-verdict="{esc(review["verdict"])}">',
                 f'<p class="label">{esc(candidate["candidate_id"])} · {esc(candidate["kind"])} · <b>{esc(review["verdict"])}</b></p>',
                 f'<h2>{esc(candidate["claim"])}</h2>',
                 f'<p><b>Review:</b> {esc(review.get("rationale","No accepted verdict."))}</p>']
        for origin, cite in citations:
            source = originals.get(cite['event_id'])
            if source is None or source[cite['start']:cite['end']] != cite['quote']:
                raise ValueError('Ledger citation differs from original source')
            parts.append(f'<p class="label">{origin}: {esc(cite["event_id"])} [{cite["start"]}:{cite["end"]}]</p><blockquote>{esc(cite["quote"])}</blockquote>')
        for source_id in source_ids:
            if source_id not in originals:
                raise ValueError('Missing cited source snapshot')
            parts.append(f'<details><summary>Full original snapshot: {esc(source_id)}</summary><pre>{esc(originals[source_id])}</pre></details>')
        parts.append('</article>'); cards.append('\n'.join(parts))
    unknowns_path = reviewed/'unknowns.jsonl'
    unknowns = rows(unknowns_path) if unknowns_path.exists() else []
    unknown_text = '\n'.join(json.dumps(row,ensure_ascii=False) for row in unknowns)
    kinds = sorted({c['kind'] for c in candidates})
    kind_options = ''.join(f'<option>{esc(kind)}</option>' for kind in kinds)
    document = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Witness study — source review ledger</title><style>
body{font:16px/1.6 system-ui,sans-serif;margin:0;background:#f5f5f2;color:#202c2a}main{max-width:1080px;margin:auto;padding:36px 24px}
h1{font-size:34px;line-height:1.2}h2{font-size:18px;line-height:1.5;font-weight:600}.intro{max-width:800px;color:#4a5955}
.controls{display:flex;gap:12px;flex-wrap:wrap;position:sticky;top:0;background:#f5f5f2;padding:16px 0;border-bottom:1px solid #c8d3cd}
input,select{font:inherit;padding:9px;border:1px solid #a8b6ae;border-radius:5px;background:white}input{flex:1;min-width:220px}
article{background:white;border:1px solid #d6dfd9;border-radius:8px;padding:22px;margin:20px 0}.label{color:#54675d;font-size:13px;overflow-wrap:anywhere}
blockquote{white-space:pre-wrap;margin:12px 0;padding:12px 18px;border-left:3px solid #618371;background:#f3f7f3;overflow-wrap:anywhere}
details{margin:12px 0}summary{cursor:pointer;color:#35644c;overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f7f7f5;padding:16px;font-size:13px;max-height:600px;overflow:auto}
[hidden]{display:none!important}#count{color:#54675d;font-size:14px}</style><main>
<p class="label">MINIMAL ANALYTICS · PUBLIC SWARM STUDY</p><h1>Source review ledger</h1>
<p class="intro">Exploratory candidates from the complete inserted/replacement-text pass, followed by candidate-guided review against original snapshots. Verdicts are model judgments, not human gold. Exact citations establish provenance, not semantic correctness. Editor labels do not authenticate agents. This file stays local.</p>
<div class="controls"><input id="search" aria-label="Search findings" placeholder="Search claims, evidence or source IDs"><select id="kind" aria-label="Finding category"><option value="">All categories</option>'''+kind_options+'''</select><select id="verdict" aria-label="Review verdict"><option value="">All verdicts</option><option>supported</option><option>overstated</option><option>insufficient</option><option>unreviewed</option></select></div><p id="count"></p>
'''+ '\n'.join(cards) + '<details><summary>Reviewer uncertainty records</summary><pre>'+esc(unknown_text)+'''</pre></details></main>
<script>const cards=[...document.querySelectorAll('article')],q=document.getElementById('search'),k=document.getElementById('kind'),v=document.getElementById('verdict');function filter(){let n=0;for(const a of cards){const ok=(!k.value||a.dataset.kind===k.value)&&(!v.value||a.dataset.verdict===v.value)&&a.textContent.toLowerCase().includes(q.value.toLowerCase());a.hidden=!ok;n+=ok}document.getElementById('count').textContent=n+' of '+cards.length+' candidates shown'}for(const el of [q,k,v])el.addEventListener('input',filter);filter();</script></html>'''
    Path(output).write_text(document)
    return {'candidates':len(candidates),'output_bytes':len(document.encode()),'output':str(output)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prepared',required=True);p.add_argument('--reviewed',required=True)
    p.add_argument('--snapshots',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();print(json.dumps(render(a.prepared,a.reviewed,a.snapshots,a.output)))


if __name__=='__main__':main()
