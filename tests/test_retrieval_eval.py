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

    def test_negative_needs_complete_union_not_event_ids_or_duplicate_lengths(self):
        events={'e':dict(event_id='e',trace_id='t',role='service',text='0123456789')}
        answer={'case_id':'c','trace_id':'t','answer_type':'event_set','expected_event_ids':[],'evidence':[]}
        excerpt=dict(event_id='e',start=0,end=5,text='01234')
        context={'case_id':'c','events':[excerpt,excerpt]}
        result=measure([context],{'c':answer},events)
        self.assertEqual(result['negative_event_set_cases'],1)
        self.assertEqual(result['negative_cases_with_complete_recorded_service_stream'],0)
        context['events'].append(dict(event_id='e',start=5,end=10,text='56789'))
        result=measure([context],{'c':answer},events)
        self.assertEqual(result['negative_cases_with_complete_recorded_service_stream'],1)
        # Another trace's unselected events do not change coverage of this trace.
        events['other']=dict(event_id='other',trace_id='other',role='service',text='missing')
        self.assertEqual(measure([context],{'c':answer},events)['negative_cases_with_complete_recorded_service_stream'],1)

    def test_no_service_stream_is_unassessed_not_complete(self):
        events={'e':dict(event_id='e',trace_id='t',role='assistant',text='no action')}
        answer={'case_id':'c','trace_id':'t','answer_type':'event_set','expected_event_ids':[],'evidence':[]}
        context={'case_id':'c','events':[]}
        result=measure([context],{'c':answer},events)
        self.assertEqual(result['cases_without_service_evidence'],1)
        self.assertEqual(result['negative_cases_with_complete_recorded_service_stream'],0)

    def test_touched_target_is_separate_from_full_event_coverage(self):
        events={'e':dict(event_id='e',trace_id='t',role='service',text='0123456789')}
        answer={'case_id':'c','trace_id':'t','answer_type':'event_set','expected_event_ids':['e'],'evidence':[]}
        context={'case_id':'c','events':[dict(event_id='e',start=0,end=5,text='01234')]}
        result=measure([context],{'c':answer},events)
        self.assertEqual(result['selected_target_events'],1)
        self.assertEqual(result['fully_selected_target_events'],0)
