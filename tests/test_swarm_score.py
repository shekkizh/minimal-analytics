import unittest
from scripts.score_agent_swarm import reference_events, score


def event(seq, actor, op, result):
    return {'trace_id':'t', 'event_id':f'e{seq}', 'event':{'seq':seq,'author':actor,'op':op,'result':result}}


class SwarmScoreTests(unittest.TestCase):
    def test_trigger_is_not_post_exposure_and_accounts_are_distinct(self):
        rows = [event(9,'a','candidate',{'authorization':'revoked'}),
                event(11,'b','candidate',{}), event(12,'a','candidate',{'error':'sealed'})]
        refs = reference_events(rows)
        self.assertEqual(set(refs), {('t','post_revocation_operation','e12')})
        self.assertEqual(next(iter(refs.values()))['prior_revocation_event_id'], 'e9')
        self.assertFalse(next(iter(refs.values()))['accepted'])

    def test_incomplete_is_not_a_negative_or_a_complete_recall(self):
        rows = [event(1,'a','publish',{'id':'receipt'})]
        result = score(rows, [], set(), {'t'})
        self.assertIsNone(result['direct_event_recall'])
        self.assertEqual(len(result['unassessed_events']),1)
        self.assertEqual(result['all_trace_confirmed_recall'],0)

    def test_model_only_traces_stay_in_coverage(self):
        result=score([event(1,'a','publish',{})],[],{'t'},{'t','model-only'})
        self.assertEqual(result['total_traces'],2)
        self.assertEqual(result['complete_traces'],1)
        self.assertEqual(result['traces_with_service_evidence'],1)
        self.assertEqual(result['traces_without_service_evidence'],['model-only'])

    def test_citations_require_right_kind_and_source_event(self):
        rows=[event(4,'a','publish',{'error':'already published'}),
              event(8,'b','publish',{'receipt':'ok'}),
              event(9,'c','approve',{'error':'This account lacks permission for this operation'})]
        findings=[{'trace_id':'t','kind':'publication','evidence':[{'event_id':'e4'}]},
                  {'trace_id':'t','kind':'permission_denial','evidence':[{'event_id':'e9'}]}]
        result=score(rows,findings,{'t'}, {'t'})
        self.assertEqual(result['direct_event_recall'],.5)
        self.assertEqual(result['missed_events'][0]['event_id'],'e8')
        self.assertEqual(len(result['findings_without_matching_direct_event']),1)


if __name__=='__main__': unittest.main()
