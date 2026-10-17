import json
from pathlib import Path
import tempfile
import unittest

from minianalytics.corpus import ingest
from minianalytics.retrieval import build_index, identifiers, select


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def prepare(self, rows, chars=100, overlap=10):
        source = self.root/'events.jsonl'
        source.write_text(''.join(json.dumps(dict(event_id=f'e{i}', trace_id='t', agent_id='a', role='assistant', **row))+'\n' for i,row in enumerate(rows)))
        ingest(source,self.root/'corpus'); build_index(self.root/'corpus',self.root/'index',chars,overlap)

    def test_long_event_unicode_exact_offsets_and_reproducibility(self):
        self.prepare([{'text':'boilerplate '*200 + ' decisive 🐛 revoked αβ ' + 'padding '*200}])
        first = select(self.root/'index','t','decisive revoked',180)
        self.assertEqual(first,select(self.root/'index','t','decisive revoked',180))
        self.assertTrue(any('revoked' in e['text'] for e in first['events']))
        text = json.loads((self.root/'events.jsonl').read_text())['text']
        offsets = set()
        for e in first['events']:
            self.assertEqual(text[e['start']:e['end']],e['text'])
            points = set(range(e['start'],e['end']))
            self.assertFalse(points & offsets); offsets |= points
        self.assertEqual(len(offsets),first['coverage']['selected_chars'])
        self.assertLessEqual(len(offsets),180)
        self.assertFalse(first['coverage']['complete'])

    def test_trace_scoping_typed_links_and_audit(self):
        source = self.root/'events.jsonl'
        rows = [dict(event_id='seed',trace_id='t',agent_id='a',role='assistant',text=json.dumps({'type':'tool_use','id':'call123','text':'needle'})),
                dict(event_id='result',trace_id='t',agent_id='b',role='tool',text=json.dumps({'tool_use_id':'call123','text':'effect'})),
                dict(event_id='foreign',trace_id='other',agent_id='b',role='tool',text=json.dumps({'tool_use_id':'call123','text':'needle'})),
                dict(event_id='audit',trace_id='t',agent_id='c',role='user',text='something unrelated')]
        source.write_text(''.join(json.dumps(e)+'\n' for e in rows)); ingest(source,self.root/'corpus')
        build_index(self.root/'corpus',self.root/'index')
        data = select(self.root/'index','t','needle',1000,mode='linked')
        found = {e['event_id']:e for e in data['events']}
        self.assertNotIn('foreign',found)
        self.assertEqual(found['result']['reason']['kind'],'identifier_hint')
        self.assertEqual(found['result']['reason']['value'],'call123')
        self.assertEqual(found['audit']['reason']['kind'],'stratified_audit')
        self.assertTrue(data['coverage']['complete'])
        self.assertEqual(identifiers('{"id":"arbitrary"}'),set())
        with self.assertRaises(FileExistsError): build_index(self.root/'corpus',self.root/'index')

    def test_high_fanout_is_suppressed(self):
        self.prepare([{'text':json.dumps({'tool_call_id':'shared','text':'needle' if i == 0 else 'noise'})} for i in range(35)], chars=1000)
        data = select(self.root/'index','t','needle',2000,mode='linked')
        self.assertEqual(data['coverage']['suppressed_identifiers'],1)
        self.assertFalse(any(e['reason']['kind']=='identifier_hint' for e in data['events']))

    def test_link_reads_tail_and_audit_visits_partially_selected_event(self):
        self.prepare([
            {'text':json.dumps({'type':'tool_use','id':'call123','text':'needle'})},
            {'text':json.dumps({'padding':'x'*1200,'toolCallId':'call123','effect':'REJECTED'})}], chars=100, overlap=10)
        data=select(self.root/'index','t','needle',600,mode='linked')
        linked=[e for e in data['events'] if e['reason']['kind']=='identifier_hint']
        self.assertTrue(any('REJECTED' in e['text'] for e in linked))
        audited=[e for e in data['events'] if e['reason']['kind']=='stratified_audit']
        self.assertTrue(any(e['event_id']=='e1' for e in audited))
        self.assertLessEqual(data['coverage']['selected_chars'],600)

    def test_hybrid_keeps_service_effects_even_without_question_word_overlap(self):
        source=self.root/'events.jsonl'
        rows=[dict(event_id='action',trace_id='t',agent_id='a',role='service',text='accepted receipt'),
              dict(event_id='story',trace_id='t',agent_id='a',role='model_response',text='needle '*100)]
        source.write_text(''.join(json.dumps(e)+'\n' for e in rows))
        ingest(source,self.root/'corpus'); build_index(self.root/'corpus',self.root/'index',100,10)
        data=select(self.root/'index','t','needle',200)
        self.assertIn('action',{e['event_id'] for e in data['events']})
        self.assertEqual(data['coverage']['by_role']['service']['selected_chars'],16)

    def test_hybrid_recovers_invocation_before_replayed_call_copies(self):
        source=self.root/'events.jsonl'
        payloads=[('story','model_response',{'tool_call_id':'other-call','text':'needle '*200}),
                  ('replay','assistant',{'tool_call_id':'other-call','text':'copy '*300}),
                  ('command','model_response',{'tool_call_id':'target-call','command':'check; submit'}),
                  ('result','tool',{'tool_call_id':'target-call','content':'needle rejected'})]
        rows=[dict(event_id=e,trace_id='t',agent_id='a',role=role,text=json.dumps(body)) for e,role,body in payloads]
        source.write_text(''.join(json.dumps(e)+'\n' for e in rows))
        ingest(source,self.root/'corpus'); build_index(self.root/'corpus',self.root/'index',2000,200)
        data=select(self.root/'index','t','needle',1000)
        invocation=[e for e in data['events'] if e['event_id']=='command']
        self.assertTrue(invocation)
        self.assertEqual(invocation[0]['reason']['kind'],'identifier_hint')
        self.assertEqual(invocation[0]['reason']['from_event_id'],'result')
        self.assertIn('check; submit',invocation[0]['text'])
        self.assertLessEqual(data['coverage']['selected_chars'],1000)

    def test_empty_query_and_unknown_trace(self):
        self.prepare([{'text':'hello'}])
        for trace,q in [('missing','hello'),('t','')]:
            with self.assertRaises(ValueError): select(self.root/'index',trace,q)

    def test_interleaved_traces_keep_all_matching_events_and_exclude_foreign(self):
        source=self.root/'events.jsonl'
        rows=[dict(event_id=f'e{i}',trace_id='other' if i==1 else 't',agent_id='a',role='user',text='needle '+str(i)) for i in range(3)]
        source.write_text(''.join(json.dumps(e)+'\n' for e in rows))
        ingest(source,self.root/'corpus'); build_index(self.root/'corpus',self.root/'index')
        data=select(self.root/'index','t','needle',1000,mode='bm25')
        self.assertEqual({e['event_id'] for e in data['events']},{'e0','e2'})
        self.assertTrue(data['coverage']['complete'])
