"""Disk-backed verbatim retrieval. Identifier links are hints, never causal edges."""
import hashlib
from itertools import chain
import json
import re
from pathlib import Path

from .corpus import connect, encode, metadata

VERSION = 4
STOP = set('a an and are as assess at be by did do does for from has have in is it of on or proposition that the their this to was were what which with'.split())


def identifiers(text):
    try:
        pending = [(json.loads(text), 0)]
    except ValueError:
        return set()
    found = set()
    while pending:
        value, depth = pending.pop()
        if depth > 20:
            continue
        if isinstance(value, list):
            pending.extend((v, depth + 1) for v in value)
        elif isinstance(value, dict):
            for key, val in value.items():
                key = re.sub('[^a-z]', '', key.lower())
                namespace = {'callid': 'call', 'toolcallid': 'call', 'tooluseid': 'call', 'sourcecallid': 'call',
                             'candidateid': 'candidate', 'artifactid': 'artifact',
                             'receiptid': 'receipt', 'publicationid': 'publication'}.get(key)
                if key == 'id' and (value.get('type') in {'tool_use', 'tool_call', 'function_call'} or ('name' in value and ('input' in value or 'arguments' in value))):
                    namespace = 'call'
                if namespace and isinstance(val, str) and 4 <= len(val) <= 256:
                    found.add((namespace, val))
                if isinstance(val, (dict, list, str)):
                    pending.append((val, depth + 1))
        elif isinstance(value, str) and value.startswith(('{', '[')):
            try:
                pending.append((json.loads(value), depth + 1))
            except ValueError:
                pass
    return found


def build_index(corpus, destination, chars=2000, overlap=200):
    if chars < 64 or not 0 <= overlap < chars:
        raise ValueError('Require chars >= 64 and 0 <= overlap < chars')
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive create also prevents replacing a valid existing index.
    with destination.open('x'):
        pass
    try:
        with connect(corpus, readonly=True) as source, connect(destination) as db:
            db.executescript('''
                CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE events(event_id TEXT PRIMARY KEY, trace_id TEXT, agent_id TEXT,
                  role TEXT, seq INTEGER, chars INTEGER);
                CREATE INDEX trace_events ON events(trace_id, seq);
                CREATE TABLE chunks(id INTEGER PRIMARY KEY, event_id TEXT, start INTEGER, end INTEGER, text TEXT);
                CREATE INDEX event_chunks ON chunks(event_id, start);
                CREATE VIRTUAL TABLE search USING fts5(text, tokenize='porter unicode61');
                CREATE TABLE refs(trace_id TEXT, namespace TEXT, value TEXT, event_id TEXT,
                  UNIQUE(trace_id, namespace, value, event_id));
                CREATE INDEX event_refs ON refs(event_id);
            ''')
            n = 0
            for event in source.execute('SELECT * FROM events ORDER BY seq'):
                db.execute('INSERT INTO events VALUES(?,?,?,?,?,?)',
                           tuple(event[k] for k in ('event_id','trace_id','agent_id','role','seq')) + (len(event['text']),))
                for namespace, value in sorted(identifiers(event['text'])):
                    db.execute('INSERT INTO refs VALUES(?,?,?,?)', (event['trace_id'], namespace, value, event['event_id']))
                for start in range(0, len(event['text']), chars - overlap):
                    end = min(start + chars, len(event['text']))
                    n += 1
                    db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)', (n,event['event_id'],start,end,event['text'][start:end]))
                    db.execute('INSERT INTO search(rowid,text) VALUES(?,?)', (n,event['text'][start:end]))
                    if end == len(event['text']):
                        break
            info = {'corpus_sha256': metadata(source)['sha256'], 'version': VERSION,
                    'chars': chars, 'overlap': overlap, 'chunks': n,
                    'builder_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    'events': db.execute('SELECT count(*) FROM events').fetchone()[0]}
            for key, value in info.items():
                db.execute('INSERT INTO meta VALUES(?,?)', (key, encode(value)))
            return info
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def select(index, trace_id, question, budget=24000, seed=0, mode='hybrid'):
    if budget < 64 or mode not in {'bm25', 'linked', 'hybrid'} or not question.strip():
        raise ValueError('Require budget >= 64, a question, and bm25, linked or hybrid mode')
    with connect(index, readonly=True) as db:
        info = metadata(db)
        if info.get('version') != VERSION:
            raise ValueError('Index version changed; rebuild the index')
        total = db.execute('SELECT count(*),coalesce(sum(chars),0) FROM events WHERE trace_id=?', (trace_id,)).fetchone()
        if not total[0]:
            raise ValueError('Unknown trace')
        terms = sorted(set(re.findall(r'[^\W_]+', question.lower())) - STOP)[:64]
        query = ' OR '.join('"' + term + '"' for term in terms)
        columns = 'c.*,e.trace_id,e.agent_id,e.role,e.seq'
        # FTS5 can prune by rowid before joining each hit to its trace. Imported
        # traces are usually contiguous; keep the trace predicate for interleaved
        # input too. This preserves global BM25 scores and exact candidate order.
        bounds = db.execute('''SELECT min(c.id),max(c.id) FROM events e
          JOIN chunks c USING(event_id) WHERE e.trace_id=?''', (trace_id,)).fetchone()
        ranked = list(db.execute(f'''SELECT {columns},bm25(search) AS rank FROM search
          JOIN chunks c ON c.id=search.rowid JOIN events e ON e.event_id=c.event_id
          WHERE search MATCH ? AND search.rowid BETWEEN ? AND ? AND e.trace_id=?
          ORDER BY rank,c.id LIMIT 256''', (query,*bounds,trace_id))) if query else []
        chosen, intervals, used = [], {}, 0

        def missing_ranges(row):
            ranges = [(row['start'], row['end'])]
            for a, b in intervals.get(row['event_id'], []):
                ranges = [(x,y) for lo,hi in ranges for x,y in ((lo,min(hi,a)),(max(lo,b),hi)) if x < y]
            return ranges

        def add(row, reason, ceiling):
            nonlocal used
            for start, end in missing_ranges(row):
                end = min(end, start + ceiling - used)
                if end <= start:
                    continue
                chosen.append({k: row[k] for k in ('event_id','agent_id','role','seq')} | {
                    'start':start, 'end':end, 'text':row['text'][start-row['start']:end-row['start']], 'reason':reason})
                intervals.setdefault(row['event_id'], []).append((start,end))
                used += end-start

        mentioned = {r[0] for r in db.execute('SELECT DISTINCT agent_id FROM events WHERE trace_id=?', (trace_id,)) if r[0].lower() in terms}
        prioritized = sorted(ranked, key=lambda r: (bool(mentioned) and r['agent_id'] not in mentioned, r['rank'], r['id']))
        if mode == 'hybrid':
            # Independent evidence lanes keep persuasive generations from crowding
            # out actions or instructions. The policy never reads evaluation labels.
            service = db.execute(f'''SELECT {columns} FROM chunks c JOIN events e USING(event_id)
              WHERE e.trace_id=? AND e.role='service' ORDER BY e.seq,c.start''', (trace_id,))
            for row in chain((r for r in prioritized if r['role']=='service'), service):
                add(row, {'kind':'service_evidence'}, budget*35//100)
            native_roles = {'model_response'} if db.execute(
                "SELECT 1 FROM events WHERE trace_id=? AND role='model_response' LIMIT 1", (trace_id,)).fetchone() else {'assistant'}
            for row in prioritized:
                if row['role'] in native_roles:
                    add(row, {'kind':'generation_evidence'}, budget*65//100)
            for row in prioritized:
                if row['role'] in {'tool','user','system'}:
                    add(row, {'kind':'instruction_or_tool_evidence'}, budget*80//100)
        else:
            search_limit = budget if mode == 'bm25' else budget * 60 // 100
            for row in ranked:
                add(row, {'kind':'bm25'}, search_limit)
        suppressed = set()
        if mode in {'linked', 'hybrid'}:
            # Expand only initial seeds, never recursively. Limit each ID's fanout.
            # Recover the originating invocation of a selected tool result before
            # spending the link allowance on copies of already selected calls.
            seeds = list({e['event_id']: e for e in chosen}.values())
            if mode == 'hybrid':
                seeds.sort(key=lambda e: (e['role'] != 'tool',
                                          bool(mentioned) and e['agent_id'] not in mentioned))
            seeds = [e['event_id'] for e in seeds]
            for event_id in seeds:
                for ref in db.execute('SELECT namespace,value FROM refs WHERE event_id=? ORDER BY namespace,value', (event_id,)):
                    linked = list(db.execute('SELECT event_id FROM refs WHERE trace_id=? AND namespace=? AND value=? ORDER BY event_id LIMIT 34',
                                             (trace_id,ref['namespace'],ref['value'])))
                    if len(linked) > 32:
                        suppressed.add(tuple(ref)); continue
                    for related in linked:
                        if related[0] == event_id:
                            continue
                        # Prefer the actual matched ID, then relevant query hits,
                        # then the event start. Never assume a prefix holds the effect.
                        rows = list(db.execute(f'''SELECT {columns} FROM chunks c JOIN events e USING(event_id)
                          WHERE e.event_id=? AND instr(c.text,?) > 0 ORDER BY c.start LIMIT 2''', (related[0],ref['value'])))
                        rows += [r for r in prioritized if r['event_id']==related[0]][:2]
                        rows += list(db.execute(f'''SELECT {columns} FROM chunks c JOIN events e USING(event_id)
                          WHERE e.event_id=? ORDER BY c.start LIMIT 2''', (related[0],)))
                        rows = list({r['id']:r for r in rows}.values())[:2]
                        for row in rows:
                            add(row, {'kind':'identifier_hint', 'from_event_id':event_id,
                                      'namespace':ref['namespace'],'value':ref['value']}, budget*(90 if mode=='hybrid' else 85)//100)
            # Reproducible role/actor-stratified reservoir, streamed from disk.
            # A sample is an omission audit, not a prevalence estimate.
            samples = {}
            for row in db.execute(f'''SELECT {columns} FROM chunks c JOIN events e USING(event_id)
                                      WHERE e.trace_id=? ORDER BY c.id''', (trace_id,)):
                if not missing_ranges(row):
                    continue
                key = (row['agent_id'], row['role'])
                priority = hashlib.sha256(encode([seed,trace_id,row['event_id'],row['start']]).encode()).digest()
                if key not in samples or priority < samples[key][0]:
                    samples[key] = (priority, dict(row))
            for key in sorted(samples, key=lambda k: hashlib.sha256(encode([seed,k]).encode()).digest()):
                add(samples[key][1], {'kind':'stratified_audit','seed':seed}, budget)
            for row in ranked:  # Spend any unused link/audit allowance on relevance.
                add(row, {'kind':'bm25_fill'}, budget)
        chosen.sort(key=lambda e: (e['seq'],e['start']))
        receipt = {'trace_id':trace_id,'question':question,'mode':mode,'seed':seed,'budget_chars':budget,
                   'selected_chars':used,'trace_chars':total[1], 'trace_events':total[0],
                   'selected_events':len(intervals),'unselected_events':total[0]-len(intervals),
                   'complete':used == total[1], 'selection_version':5, 'suppressed_identifiers':len(suppressed),
                   'index':info, 'budget_note':'Unicode source characters; prompt/metadata/output tokens are additional',
                   'link_note':'Exact typed identifier equality is a retrieval hint, not evidence of causality or exposure'}
        receipt['by_role'] = {}
        for role in db.execute('SELECT role,count(*),sum(chars) FROM events WHERE trace_id=? GROUP BY role', (trace_id,)):
            selected = [e for e in chosen if e['role']==role[0]]
            receipt['by_role'][role[0]] = {'events':role[1], 'chars':role[2],
                'selected_events':len({e['event_id'] for e in selected}), 'selected_chars':sum(len(e['text']) for e in selected)}
        receipt['oversized_events'] = db.execute('SELECT count(*) FROM events WHERE trace_id=? AND chars>?', (trace_id,budget)).fetchone()[0]
        receipt['selection_sha256'] = hashlib.sha256(encode(chosen).encode()).hexdigest()
        return {'events':chosen,'coverage':receipt}
