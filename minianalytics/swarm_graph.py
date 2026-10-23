"""Small offline illustration of source-backed swarm graph projections.

Construct Event, Span and Relation records, then Graph(events, relations). ``export``
retains canonical directed relations and emits an undirected positive affinity
projection for an optional clustering backend. It does not run clustering.
``class_scores`` is one-hop label voting, not a trained or calibrated classifier.

Availability values are nonnegative observation-order indexes, not causal times.
An inclusive cutoff excludes nodes, relations, evidence and seed labels not yet
available. A citation validates source text, not the relation's semantic truth.
Explicit origins encode known dependence; distinct origins do not establish
statistical independence. Missing origins share one conservative trace-local group.
Repeated relation rows are invariant within an origin. Cloning additional event
nodes can still change a clustering backend's result.
"""
from dataclasses import asdict, dataclass, replace
import math


@dataclass(frozen=True)
class Event:
    event_id: str
    trace_id: str
    text: str
    available_at: int = 0


@dataclass(frozen=True)
class Span:
    event_id: str
    start: int
    end: int
    quote: str


@dataclass(frozen=True)
class Relation:
    source: str
    target: str
    kind: str
    status: str
    confidence: float
    evidence: tuple
    available_at: int = 0
    origin: str | None = None


@dataclass(frozen=True)
class Seed:
    label: str
    available_at: int = 0


def _name(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} must be a nonempty string')


def _index(value, field):
    if type(value) is not int or value < 0:
        raise ValueError(f'{field} must be a nonnegative integer')


def _number(value, field, maximum=None):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f'{field} must be finite and nonnegative')
    if maximum is not None and value > maximum:
        raise ValueError(f'{field} must be <= {maximum}')


def _sum(values):
    # Sorting fixes summation order independently of source-record order.
    try:
        value = math.fsum(sorted(values))
    except OverflowError as exc:
        raise ValueError('Combined graph weight is not finite') from exc
    if not math.isfinite(value):
        raise ValueError('Combined graph weight is not finite')
    return value


def _relation_key(relation):
    return (relation.source, relation.target, relation.kind, relation.status,
            relation.available_at, relation.origin or '', relation.confidence,
            tuple((s.event_id, s.start, s.end, s.quote) for s in relation.evidence))


class Graph:
    """Validated immutable records; input order never defines node identity.

    Relations may use arbitrary named kinds, but only ``same_episode`` and
    ``similar`` can enter the affinity projection. Only directed
    ``supports_label`` relations can transfer manually supplied label scores.
    Evidence must be nonempty exact spans from the endpoints' trace. Relations
    cannot become available before either endpoint or their supporting spans.
    """

    def __init__(self, events, relations):
        ledger = {}
        for event in events:
            if not isinstance(event, Event):
                raise ValueError('Expected Event records')
            _name(event.event_id, 'event_id')
            _name(event.trace_id, 'trace_id')
            _index(event.available_at, 'event available_at')
            if not isinstance(event.text, str):
                raise ValueError('Event text must be a string')
            if event.event_id in ledger:
                raise ValueError(f'Duplicate event_id: {event.event_id}')
            ledger[event.event_id] = event
        canonical = []
        for relation in relations:
            if not isinstance(relation, Relation):
                raise ValueError('Expected Relation records')
            for name in ('source', 'target', 'kind'):
                _name(getattr(relation, name), name)
            if relation.source not in ledger or relation.target not in ledger:
                raise ValueError('Relation endpoint is unknown')
            source, target = ledger[relation.source], ledger[relation.target]
            if source.trace_id != target.trace_id:
                raise ValueError('Cross-trace relation')
            if relation.status not in ('observed', 'hypothesis'):
                raise ValueError('Relation status must be observed or hypothesis')
            _number(relation.confidence, 'confidence', 1)
            _index(relation.available_at, 'relation available_at')
            if relation.origin is not None:
                _name(relation.origin, 'origin')
            if not isinstance(relation.evidence, (tuple, list)) or not relation.evidence:
                raise ValueError('Relation requires evidence spans')
            evidence = tuple(relation.evidence)
            latest = max(source.available_at, target.available_at)
            for span in evidence:
                if not isinstance(span, Span):
                    raise ValueError('Expected Span records')
                _name(span.event_id, 'span event_id')
                event = ledger.get(span.event_id)
                if event is None or event.trace_id != source.trace_id:
                    raise ValueError('Unknown or cross-trace evidence')
                _index(span.start, 'span start')
                _index(span.end, 'span end')
                if not isinstance(span.quote, str) or not 0 <= span.start < span.end <= len(event.text):
                    raise ValueError('Invalid evidence span')
                if event.text[span.start:span.end] != span.quote:
                    raise ValueError('Evidence quote does not match source text')
                latest = max(latest, event.available_at)
            if relation.available_at < latest:
                raise ValueError('Relation precedes an endpoint or evidence availability')
            canonical.append(replace(relation, evidence=evidence))
        # Private snapshots prevent mutation of caller-owned lists after validation.
        self._events = ledger
        self._relations = tuple(sorted(canonical, key=_relation_key))

    def _visible(self, cutoff):
        if cutoff is not None:
            _index(cutoff, 'cutoff')
        events = {key: event for key, event in self._events.items()
                  if cutoff is None or event.available_at <= cutoff}
        relations = [r for r in self._relations if cutoff is None or r.available_at <= cutoff]
        return events, relations

    def _origin(self, relation):
        # A tuple distinguishes a declared string from the missing-origin bucket.
        return (self._events[relation.source].trace_id, relation.origin)

    def export(self, cutoff=None, weights=None, include_hypotheses=False):
        """Return JSON-ready source relations and a symmetric affinity edge list.

        ``node_ids`` is sorted and includes isolates; ``node_map`` maps those IDs
        to dense zero-based integers. ``adjacency`` contains both directions of
        every positive affinity edge. Self-relations remain in the ledger only.
        ``directed_relations`` retains every visible relation regardless of its
        use in the projection. Weights default to one for same_episode/similar;
        an explicit mapping enables only its listed kinds. Hypotheses are opt-in.
        Per unordered endpoint pair/kind/origin, confidence contributes only its
        maximum; the positive weighted contributions are then summed.
        """
        if type(include_hypotheses) is not bool:
            raise ValueError('include_hypotheses must be boolean')
        weights = {'same_episode': 1.0, 'similar': 1.0} if weights is None else dict(weights)
        for kind, weight in weights.items():
            if kind not in {'same_episode', 'similar'}:
                raise ValueError('Only same_episode/similar may define affinity')
            _number(weight, 'relation weight')
        events, relations = self._visible(cutoff)
        node_ids = sorted(events)
        node_map = {event_id: i for i, event_id in enumerate(node_ids)}
        groups = {}
        for relation in relations:
            if relation.kind not in weights or relation.source == relation.target:
                continue
            if relation.status == 'hypothesis' and not include_hypotheses:
                continue
            pair = tuple(sorted((relation.source, relation.target)))
            key = (pair, relation.kind, self._origin(relation))
            groups[key] = max(groups.get(key, 0), relation.confidence)
        contributions = {}
        for (pair, kind, _), confidence in groups.items():
            contribution = confidence * weights[kind]
            if not math.isfinite(contribution):
                raise ValueError('Graph weight is not finite')
            contributions.setdefault(pair, []).append(contribution)
        adjacency, connected = [], set()
        for pair, values in sorted(contributions.items()):
            weight = _sum(values)
            if weight <= 0:
                continue
            a, b = (node_map[key] for key in pair)
            adjacency.extend(({'source': a, 'target': b, 'weight': weight},
                              {'source': b, 'target': a, 'weight': weight}))
            connected.update(pair)
        return {'node_ids': node_ids, 'node_map': node_map,
                'directed_relations': [asdict(r) for r in relations],
                'adjacency': sorted(adjacency, key=lambda edge: (edge['source'], edge['target'])),
                'isolate_ids': sorted(set(node_ids) - connected), 'cutoff': cutoff,
                'projection': {'weights': dict(sorted(weights.items())),
                               'include_hypotheses': include_hypotheses,
                               'note': 'Affinity only; source citations and distinct origins do not prove semantic truth or independence.'}}

    def class_scores(self, seeds, cutoff=None, include_hypotheses=False):
        """Illustrate one-hop directed votes; return an entry for every visible node.

        Map source event IDs to Seed(label, available_at), or to label strings as
        shorthand for availability zero. Seeds are caller-supplied inputs, never
        discovered evaluation labels. Only supports_label transfers scores. Votes
        from any sources sharing an origin contribute their maximum per target
        and label. Positive votes for more than one label force abstention; so do
        no votes. Seed nodes also abstain unless they receive qualifying votes.
        Scores are unnormalized evidence scores, not calibrated probabilities.
        """
        if type(include_hypotheses) is not bool:
            raise ValueError('include_hypotheses must be boolean')
        events, relations = self._visible(cutoff)
        active_seeds = {}
        for event_id, value in seeds.items():
            _name(event_id, 'seed event_id')
            if event_id not in self._events:
                raise ValueError('Unknown seed event')
            seed = Seed(value) if isinstance(value, str) else value
            if not isinstance(seed, Seed):
                raise ValueError('Expected Seed or label string')
            _name(seed.label, 'seed label')
            _index(seed.available_at, 'seed available_at')
            if event_id in events and (cutoff is None or seed.available_at <= cutoff):
                active_seeds[event_id] = seed.label
        groups = {}
        for relation in relations:
            if relation.kind != 'supports_label' or relation.source not in active_seeds:
                continue
            if relation.source == relation.target or (relation.status == 'hypothesis' and not include_hypotheses):
                continue
            key = (relation.target, active_seeds[relation.source], self._origin(relation))
            groups[key] = max(groups.get(key, 0), relation.confidence)
        votes, origins = {}, {}
        for (target, label, origin), value in groups.items():
            if value > 0:
                votes.setdefault(target, {}).setdefault(label, []).append(value)
                origins.setdefault(target, set()).add(origin)
        result = {}
        for event_id in sorted(events):
            scores = {label: _sum(values) for label, values in sorted(votes.get(event_id, {}).items())}
            prediction = next(iter(scores)) if len(scores) == 1 else None
            result[event_id] = {'scores': scores, 'prediction': prediction,
                                'abstained': prediction is None,
                                'reason': 'conflicting_labels' if len(scores) > 1 else 'supported_label' if scores else 'no_support',
                                'origin_count': len(origins.get(event_id, ())),
                                'score_note': 'Unnormalized evidence scores; not calibrated probabilities.'}
        return result
