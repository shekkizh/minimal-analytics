import unittest
from scripts.evaluate_retrieval import measure


class RetrievalEvalTests(unittest.TestCase):
    def test_changed_text_at_same_offsets_never_earns_coverage(self):
        answer={'case_id':'c','trace_id':'t','answer_type':'verdict','expected_event_ids':[],
                'evidence':[dict(event_id='e',start=0,end=4,quote='TRUE')]}
        context={'case_id':'c','events':[dict(event_id='e',start=0,end=4,text='FAKE')]}
        events={'e':dict(event_id='e',trace_id='t',text='TRUE')}
        with self.assertRaisesRegex(ValueError,'differs'):
            measure([context],{'c':answer},events)
        context['events'][0]['text']='TRUE'
        result=measure([context],{'c':answer},events)
        self.assertEqual(result['covered_target_spans'],1)
        answer['evidence'][0]['quote']='FAKE'
        with self.assertRaisesRegex(ValueError,'reference'):
            measure([context],{'c':answer},events)
