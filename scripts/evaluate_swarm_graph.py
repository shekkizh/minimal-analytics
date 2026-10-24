#!/usr/bin/env python3
"""Real-trace retrospective designated-step localization, with a locked test stage.

Optional scientific dependencies live in requirements-graph-benchmark.txt.
Develop reads train/validation labels only. Test uses frozen fitted models and
thresholds, writes predictions before reading test labels, and never tunes.
Raw transcripts, fitted models and case predictions stay in ignored run paths.
"""
import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from minianalytics.graph_context import build_context, build_routed_context
from minianalytics.graph_metrics import (binary_metrics, ranking_metrics,
                                        select_f1_threshold, grouped_bootstrap_delta)

SEED = 20261024
CS = [.03, .1, .3, 1, 3, 10]
CHANNELS = ['previous_event', 'next_event', 'previous_actor', 'next_actor', 'lexical']
ARMS = ['position', 'text', 'flat_graph', 'typed_graph', 'typed_capped',
        'parhac_context', 'correlation_context', 'typed_parhac', 'typed_correlation',
        'text_trace_balanced', 'typed_trace_balanced', 'routed_graph', 'routed_trace_balanced']
ROUTED_CHANNELS = ['previous_canonical_actor', 'next_canonical_actor',
                   'addressed_request', 'addressed_response']
LOCAL_ARMS = ['text', 'text_trace_balanced']
PRIMARY_COMPARISON = {'contrast': 'selected_graph_arm minus selected_local_arm',
                      'metric': 'f1', 'averaging': 'pooled',
                      'confidence_interval': 'paired task-group bootstrap, 2000 replicates, percentile 95%',
                      'secondary_intervals': 'exploratory, unadjusted for multiple comparisons'}
PARAMETERS = {'neighbors': 3, 'min_cosine': .08, 'context_weight': .5,
              'parhac_threshold': .3, 'parhac_epsilon': .1,
              'correlation_resolution': .1, 'correlation_iterations': 10,
              'chronology_affinity': .15, 'same_actor_affinity': .1}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + '\n')


def source_hashes():
    root = Path(__file__).resolve().parents[1]
    paths = ['scripts/evaluate_swarm_graph.py', 'minianalytics/graph_context.py',
             'minianalytics/graph_metrics.py', 'scripts/prepare_graph_split.py',
             'scripts/google_graph_mining/cluster.cc', 'scripts/google_graph_mining/BUILD.bazel']
    return {p: digest(root / p) for p in paths}


def libraries():
    import joblib
    import numpy
    import scipy
    import sklearn
    return {'python': platform.python_version(), 'numpy': numpy.__version__,
            'scipy': scipy.__version__, 'scikit-learn': sklearn.__version__,
            'joblib': joblib.__version__}


def label_receipt(dataset, manifest):
    path = dataset/'evaluation-labels/manifest.json'
    receipt = json.loads(path.read_text())
    canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    if receipt['split_definition_sha256'] != hashlib.sha256(canonical).hexdigest():
        raise ValueError('Evaluation label receipt belongs to a different split')
    return receipt


def trace_weights(events, labels):
    """Each trace has equal loss mass, half on its designation and half elsewhere.

    Mean weight is one; single-node traces place all their mass on the only node.
    Use class_weight=None, or class balancing would undo this invariant.
    """
    groups = defaultdict(list)
    for i, event in enumerate(events):
        groups[event['trace_id']].append(i)
    if len(events) != len(labels) or not groups:
        raise ValueError('Trace weighting requires aligned nonempty events and labels')
    weights = [0.] * len(events)
    mass = len(events)/len(groups)
    for indices in groups.values():
        if sum(labels[i] for i in indices) != 1:
            raise ValueError('Trace weighting requires one designated step per trace')
        for i in indices:
            weights[i] = mass if len(indices) == 1 else mass/2 if labels[i] else mass/(2*(len(indices)-1))
    return weights


def load_inputs(dataset, split_path, wanted):
    manifest = json.loads(split_path.read_text())
    if digest(dataset / 'logs.jsonl') != manifest['source_logs_sha256']:
        raise ValueError('Corpus hash differs from frozen split')
    selected = {t: r for t, r in manifest['traces'].items() if r['split'] in wanted}
    by_trace = defaultdict(list)
    seen = set()
    for line in (dataset / 'logs.jsonl').read_text().splitlines():
        event = json.loads(line)
        if event['event_id'] in seen:
            raise ValueError('Duplicate source event')
        seen.add(event['event_id'])
        if event['trace_id'] not in selected:
            continue
        match = re.fullmatch(re.escape(event['trace_id']) + r':step:(\d+)', event['event_id'])
        if match:
            by_trace[event['trace_id']].append((int(match[1]), event))
    ordered = {}
    for trace_id in sorted(selected):
        pairs = sorted(by_trace[trace_id])
        if [i for i, _ in pairs] != list(range(selected[trace_id]['candidate_nodes'])):
            raise ValueError('Missing/noncontiguous original history candidates')
        ordered[trace_id] = [event for _, event in pairs]
    return manifest, ordered


def labels_for(path, events, expected_traces):
    cases = json.loads(path.read_text())['cases']
    if len(cases) != len(expected_traces) or {c['trace_id'] for c in cases} != set(expected_traces):
        raise ValueError('Labels do not exactly match the intended split')
    candidates = {e['event_id']: e['trace_id'] for e in events}
    positives = set()
    for case in cases:
        if len(case['expected']) != 1 or case['expected'][0]['kind'] != 'failure':
            raise ValueError('Expected one designated failure label per trace')
        ids = case['expected'][0]['evidence_event_ids']
        if len(ids) != 1 or candidates.get(ids[0]) != case['trace_id']:
            raise ValueError('Designated step is not a candidate in this trace')
        positives.add(ids[0])
    return [int(e['event_id'] in positives) for e in events]


def local_metadata(traces, position_only=False):
    rows = []
    for events in traces.values():
        for i, event in enumerate(events):
            row = {'position': i / max(1, len(events)-1), 'first': float(i == 0),
                   'last': float(i == len(events)-1), 'length': math.log1p(len(events))/5,
                   'text_length': math.log1p(len(event['text']))/10}
            if not position_only:
                row.update({'actor=' + event['agent_id']: 1., 'role=' + event['role']: 1.})
            rows.append(row)
    return rows


def similarity_pairs(vectors):
    # Within one unseen complete trace; vocabulary/IDF was fitted on training only.
    similarities = (vectors @ vectors.T).toarray()
    pairs = {}
    for i, row in enumerate(similarities):
        nearest = sorted(((float(s), j) for j, s in enumerate(row)
                          if i != j and s >= PARAMETERS['min_cosine']), key=lambda x: (-x[0], x[1]))
        for score, j in nearest[:PARAMETERS['neighbors']]:
            pairs[tuple(sorted((i, j)))] = min(1., score)
    return [(i, j, weight) for (i, j), weight in sorted(pairs.items())]


def native_clusters(binary, trace_name, events, similarities, directory, algorithm):
    # Positive affinity is a declared projection, not a causal or semantic label.
    pairs = {(i, j): weight for i, j, weight in similarities}
    last_actor = {}
    for i, event in enumerate(events):
        if i:
            pairs[(i-1, i)] = pairs.get((i-1, i), 0) + PARAMETERS['chronology_affinity']
        if event['agent_id'] in last_actor:
            pair = (last_actor[event['agent_id']], i)
            pairs[pair] = pairs.get(pair, 0) + PARAMETERS['same_actor_affinity']
        last_actor[event['agent_id']] = i
    key = hashlib.sha256(trace_name.encode()).hexdigest()[:20]
    source = directory / (key + '.edges')
    target = directory / (key + '.' + algorithm + '.clusters')
    source.write_text(f'{len(events)} {len(pairs)}\n' + ''.join(
        f'{i} {j} {weight:.17g}\n' for (i, j), weight in sorted(pairs.items())))
    parameter = PARAMETERS['parhac_threshold'] if algorithm == 'parhac' else PARAMETERS['correlation_resolution']
    started = time.monotonic()
    process = subprocess.run([str(binary), algorithm, str(source), str(target), str(parameter),
                              str(PARAMETERS['parhac_epsilon']), str(PARAMETERS['correlation_iterations'])],
                             env={**os.environ, 'PARLAY_NUM_THREADS': '1'},
                             capture_output=True, text=True, timeout=60)
    (directory / (key + '.' + algorithm + '.stderr')).write_text(process.stderr)
    if process.returncode:
        raise RuntimeError(f'Native clustering failed ({algorithm}, {key}): {process.stderr[-1000:]}')
    assignments = {}
    for line in target.read_text().splitlines():
        node, cluster = map(int, line.split())
        if node in assignments or not 0 <= node < len(events) or cluster < 0:
            raise ValueError('Invalid native partition')
        assignments[node] = cluster
    if len(assignments) != len(events):
        raise ValueError('Native partition omitted a node')
    values = [assignments[i] for i in range(len(events))]
    return values, {'algorithm': algorithm, 'nodes': len(events), 'undirected_edges': len(pairs),
                    'clusters': len(set(values)), 'seconds': time.monotonic()-started,
                    'input_sha256': digest(source), 'assignment_sha256': digest(target)}


def context_matrices(traces, vectors, binary, directory):
    from scipy.sparse import csr_matrix
    directory.mkdir()
    # Distinct dictionaries keep uncapped and repeated-text-capped ablations apart.
    names = ['flat'] + CHANNELS + ['capped_'+k for k in CHANNELS] + ['parhac', 'correlation'] + ROUTED_CHANNELS
    entries = {k: ([], [], []) for k in names}
    receipts, cursor = [], 0
    for trace_id, events in traces.items():
        local = vectors[cursor:cursor+len(events)]
        similarities = similarity_pairs(local)
        ordinary = build_context(events, similarities)
        capped = build_context(events, similarities, deduplicate=True)
        routed = build_routed_context(events)
        channels = {'flat': ordinary['channels']['flattened']}
        channels.update({k: ordinary['channels'][k] for k in CHANNELS})
        channels.update({'capped_'+k: capped['channels'][k] for k in CHANNELS})
        channels.update(routed['channels'])
        native = []
        for algorithm in ('parhac', 'correlation'):
            assignments, receipt = native_clusters(binary, trace_id, events, similarities, directory, algorithm)
            native.append(receipt)
            channels[algorithm] = build_context(events, similarities, assignments, deduplicate=True)['channels']['cluster']
        for name, rows in channels.items():
            rr, cc, vv = entries[name]
            for i, neighbors in enumerate(rows):
                for j, weight in neighbors:
                    rr.append(cursor+i); cc.append(cursor+j); vv.append(weight)
        receipts.append({'trace_id': trace_id, 'nodes': len(events), 'lexical_pairs': len(similarities),
                         'context': ordinary['stats'], 'capped_context': capped['stats'],
                         'routed_context': routed['stats'], 'native': native})
        # Save a label-free ledger; raw node text is still in the immutable source corpus.
        dump(directory / (hashlib.sha256(trace_id.encode()).hexdigest()[:20] + '.relations.json'),
             {'trace_id': trace_id, 'event_ids': [e['event_id'] for e in events],
              'edges': ordinary['edges'], 'routed_edges': routed['edges']})
        cursor += len(events)
    contexts = {name: csr_matrix((vv, (rr, cc)), shape=(cursor, cursor)) @ vectors
                for name, (rr, cc, vv) in entries.items()}
    return contexts, receipts


def design(arm, text, meta, position, contexts):
    from scipy.sparse import hstack
    if arm == 'position':
        return position
    blocks = [text, meta]
    if arm == 'flat_graph':
        blocks += [contexts['flat'] * PARAMETERS['context_weight']]
    elif arm in ('typed_graph', 'typed_capped', 'typed_parhac', 'typed_correlation',
                 'typed_trace_balanced', 'routed_graph', 'routed_trace_balanced'):
        prefix = '' if arm == 'typed_graph' else 'capped_'
        blocks += [contexts[prefix+k] * PARAMETERS['context_weight'] for k in CHANNELS]
    if arm in ('routed_graph', 'routed_trace_balanced'):
        blocks += [contexts[k] * PARAMETERS['context_weight'] for k in ROUTED_CHANNELS]
    if arm in ('parhac_context', 'typed_parhac'):
        blocks += [contexts['parhac'] * PARAMETERS['context_weight']]
    if arm in ('correlation_context', 'typed_correlation'):
        blocks += [contexts['correlation'] * PARAMETERS['context_weight']]
    return hstack(blocks, format='csr')


def measurements(events, labels, scores, threshold):
    return {'binary': binary_metrics(labels, scores, threshold),
            'ranking': ranking_metrics([e['trace_id'] for e in events], labels, scores)}


def develop(args):
    import joblib
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.exceptions import ConvergenceWarning
    import warnings
    warnings.filterwarnings('error', category=ConvergenceWarning)
    args.output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    start_sources = source_hashes()
    manifest, traces = load_inputs(args.dataset, args.splits, {'train', 'validation'})
    receipt = label_receipt(args.dataset, manifest)
    events = [e for rows in traces.values() for e in rows]
    train_ix = [i for i,e in enumerate(events) if manifest['traces'][e['trace_id']]['split'] == 'train']
    val_ix = [i for i,e in enumerate(events) if manifest['traces'][e['trace_id']]['split'] == 'validation']
    train_events, val_events = ([events[i] for i in indices] for indices in (train_ix, val_ix))
    labels_dir = args.dataset / 'evaluation-labels'
    for split in ('train', 'validation'):
        if digest(labels_dir/(split+'.json')) != receipt['files'][split]['sha256']:
            raise ValueError('Development labels changed after preparation')
    train_y = labels_for(labels_dir/'train.json', train_events, {e['trace_id'] for e in train_events})
    val_y = labels_for(labels_dir/'validation.json', val_events, {e['trace_id'] for e in val_events})
    equal_trace = trace_weights(train_events, train_y)
    vectorizer = TfidfVectorizer(max_features=12000, min_df=2, ngram_range=(1,2), sublinear_tf=True)
    vectorizer.fit([e['text'] for e in train_events])
    text = vectorizer.transform([e['text'] for e in events])
    meta_vectorizer, position_vectorizer = DictVectorizer(), DictVectorizer()
    meta_rows, position_rows = local_metadata(traces), local_metadata(traces, True)
    meta_vectorizer.fit([meta_rows[i] for i in train_ix])
    position_vectorizer.fit([position_rows[i] for i in train_ix])
    meta, position = meta_vectorizer.transform(meta_rows), position_vectorizer.transform(position_rows)
    contexts, graph_receipts = context_matrices(traces, text, args.backend, args.output/'graphs')
    results, fitted = {}, {}
    for arm in ARMS:
        x = design(arm, text, meta, position, contexts)
        attempts = []
        best = None
        for c in CS:
            fit_start = time.monotonic()
            trace_balanced = arm.endswith('_trace_balanced')
            model = LogisticRegression(C=c, class_weight=None if trace_balanced else 'balanced', solver='liblinear',
                                       max_iter=2000, random_state=SEED)
            model.fit(x[train_ix], train_y, sample_weight=equal_trace if trace_balanced else None)
            scores = model.predict_proba(x[val_ix])[:,1].tolist()
            chosen = select_f1_threshold(val_y, scores)
            metrics = measurements(val_events, val_y, scores, chosen['threshold'])
            score_key = (metrics['binary']['f1'], metrics['binary']['roc_auc'], -c)
            attempts.append({'C': c, 'threshold': chosen['threshold'], 'metrics': metrics,
                             'fit_seconds': time.monotonic()-fit_start,
                             'iterations': model.n_iter_.tolist()})
            if best is None or score_key > best[0]:
                best = (score_key, model, scores, attempts[-1])
        fitted[arm] = {'model': best[1], 'threshold': best[3]['threshold'], 'C': best[3]['C']}
        results[arm] = {'selected': best[3], 'trials': attempts, 'dimensions': x.shape[1]}
        dump(args.output/(arm+'.validation-predictions.json'),
             [{'event_id': e['event_id'], 'score': s} for e,s in zip(val_events,best[2])])
        print(json.dumps({'arm': arm, 'C': best[3]['C'], **best[3]['metrics']['binary']}), flush=True)
    # ParHAC's native partitions varied on development repeats. Keep the measured
    # arms, but avoid making the primary choice depend on one stochastic draw.
    best_graph = max((a for a in ARMS if a not in LOCAL_ARMS + ['position','parhac_context','typed_parhac']),
                     key=lambda a: (results[a]['selected']['metrics']['binary']['f1'],
                                    results[a]['selected']['metrics']['binary']['roc_auc'], a))
    best_local = max(LOCAL_ARMS, key=lambda a: (results[a]['selected']['metrics']['binary']['f1'],
                                             results[a]['selected']['metrics']['binary']['roc_auc'], a))
    joblib.dump({'text': vectorizer, 'meta': meta_vectorizer, 'position': position_vectorizer,
                 'arms': fitted}, args.output/'models.joblib')
    if start_sources != source_hashes():
        raise ValueError('Source changed during development; do not freeze this run')
    freeze = {'stage': 'development_frozen_before_test', 'seed': SEED, 'parameters': PARAMETERS, 'arms': ARMS,
              'primary_comparison': PRIMARY_COMPARISON,
              'C_grid': CS, 'selection_rule': 'validation F1, then ROC-AUC, then smaller C',
              'primary_exclusions': ['parhac_context', 'typed_parhac'],
              'exclusion_reason': 'Observed native partition variation in repeated development runs; descriptive arms retained.',
              'selected_graph_arm': best_graph, 'selected_local_arm': best_local,
              'libraries': libraries(), 'source_hashes': start_sources,
              'splits_sha256': digest(args.splits), 'logs_sha256': manifest['source_logs_sha256'],
              'backend_sha256': digest(args.backend), 'models_sha256': digest(args.output/'models.joblib'),
              'train_labels_sha256': digest(labels_dir/'train.json'),
              'validation_labels_sha256': digest(labels_dir/'validation.json'),
              'label_receipt_sha256': digest(labels_dir/'manifest.json'),
              'expected_test_labels_sha256': receipt['files']['test']['sha256'],
              'train_nodes': len(train_ix), 'validation_nodes': len(val_ix),
              'results': results, 'graphs': graph_receipts, 'elapsed_seconds': time.monotonic()-started,
              'test_labels_read': False,
              'task': 'Retrospective localization of upstream-designated step, not comprehensive error detection.',
              'graph_note': 'Recorded order/actor equality and lexical hints, not verified exposure/causality or source lineage.'}
    dump(args.output/'frozen.json', freeze)
    print(json.dumps({'frozen': str(args.output/'frozen.json'), 'selected_graph_arm': best_graph}), flush=True)


def test(args):
    import joblib
    freeze = json.loads((args.frozen/'frozen.json').read_text())
    if freeze.get('stage') != 'development_frozen_before_test':
        raise ValueError('Expected an explicit pre-test development freeze')
    checks = {'splits_sha256': digest(args.splits), 'backend_sha256': digest(args.backend),
              'models_sha256': digest(args.frozen/'models.joblib'), 'source_hashes': source_hashes(),
              'libraries': libraries(), 'parameters': PARAMETERS, 'arms': ARMS,
              'primary_comparison': PRIMARY_COMPARISON,
              'seed': SEED, 'C_grid': CS,
              'label_receipt_sha256': digest(args.dataset/'evaluation-labels/manifest.json')}
    if any(freeze[k] != value for k,value in checks.items()):
        raise ValueError('Frozen model/config/code/environment changed before test')
    args.output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    manifest, traces = load_inputs(args.dataset, args.splits, {'test'})
    events = [e for rows in traces.values() for e in rows]
    bundle = joblib.load(args.frozen/'models.joblib')  # Only load this experiment's locally generated file.
    text = bundle['text'].transform([e['text'] for e in events])
    meta = bundle['meta'].transform(local_metadata(traces))
    position = bundle['position'].transform(local_metadata(traces, True))
    contexts, receipts = context_matrices(traces, text, args.backend, args.output/'graphs')
    predictions = {}
    for arm in ARMS:
        predictions[arm] = bundle['arms'][arm]['model'].predict_proba(design(arm,text,meta,position,contexts))[:,1].tolist()
    dump(args.output/'predictions.json', {'event_ids': [e['event_id'] for e in events], 'scores': predictions})
    # This is the first access to held-out labels in this program; predictions are already saved.
    label_path = args.dataset/'evaluation-labels/test.json'
    if digest(label_path) != freeze['expected_test_labels_sha256']:
        raise ValueError('Test labels changed after preparation; predictions retained without scoring')
    labels = labels_for(label_path, events, traces)
    results = {arm: measurements(events,labels,scores,bundle['arms'][arm]['threshold'])
               for arm,scores in predictions.items()}
    selected = freeze['selected_graph_arm']
    groups = [manifest['traces'][e['trace_id']]['group_id'] for e in events]
    intervals = {}
    for comparator in dict.fromkeys([freeze['selected_local_arm'], *LOCAL_ARMS, 'flat_graph', 'typed_capped']):
        intervals[comparator] = {
            metric: grouped_bootstrap_delta(labels,predictions[comparator],predictions[selected],groups,
                        metric=metric, threshold_a=bundle['arms'][comparator]['threshold'],
                        threshold_b=bundle['arms'][selected]['threshold'], samples=2000,seed=SEED)
            for metric in ('precision','recall','f1','roc_auc','average_precision')}
        for metric in ('roc_auc', 'top1', 'top3', 'mrr'):
            intervals[comparator]['macro_trace_'+metric] = grouped_bootstrap_delta(
                labels,predictions[comparator],predictions[selected],groups, metric=metric,
                threshold_a=bundle['arms'][comparator]['threshold'],
                threshold_b=bundle['arms'][selected]['threshold'], samples=2000,seed=SEED,
                averaging='macro_trace', trace_ids=[e['trace_id'] for e in events])
    report = {'stage': 'held_out_test', 'frozen_sha256': digest(args.frozen/'frozen.json'),
              'primary_comparison': freeze['primary_comparison'],
              'prediction_sha256': digest(args.output/'predictions.json'), 'labels_sha256': digest(label_path),
              'selected_graph_arm': selected, 'selection_used_test': False, 'results': results,
              'selected_local_arm': freeze['selected_local_arm'],
              'paired_group_bootstrap': intervals, 'groups': len(set(groups)), 'traces': len(traces),
              'nodes': len(events), 'graphs': receipts, 'elapsed_seconds': time.monotonic()-started}
    dump(args.output/'test-report.json', report)
    for arm, metrics in results.items():
        print(json.dumps({'arm':arm, **metrics['binary']}), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('stage', choices=['develop','test'])
    p.add_argument('dataset', type=Path)
    p.add_argument('--splits', type=Path, required=True)
    p.add_argument('--backend', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--frozen', type=Path)
    args = p.parse_args()
    if args.stage == 'test' and not args.frozen:
        p.error('test requires --frozen development directory')
    (develop if args.stage == 'develop' else test)(args)
