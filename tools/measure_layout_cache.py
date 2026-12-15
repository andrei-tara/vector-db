# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9"]
# ///
"""Compare rebuilding an in-memory DEEP10M layout with reopening its sidecar."""

import argparse
import ctypes as c
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from tools.compare_engines import Data, FLOATS, K, PASSES, NativeIndex, measure
from tools.measure_deep10m import (CALIBRATION_QUERIES, base_vectors, benchmark_queries,
                                  interpolated_p95, native_workspace, release_mapped_pages)
from tools.measure_hnsw_workspace import measure_pair

BREADTHS = (192, 256, 768, 1024)
FIRST_BREADTH = BREADTHS[-1]


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = list(arguments)
    return function


@contextmanager
def open_layout(index, database, *, persisted):
    library = index.library
    path = bytes(database.absolute())
    close = bind(library, 'vdb_store_close', None, c.c_void_p)
    data = bind(library, 'vdb_store_data', c.POINTER(Data), c.c_void_p)
    snapshot = c.c_void_p()
    start = perf_counter_ns()
    try:
        if persisted:
            load = bind(library, 'vdb_graph_load_layout', c.c_void_p, c.c_char_p, c.POINTER(c.c_void_p))
            index.graph = load(path, c.byref(snapshot))
        else:
            read = bind(library, 'vdb_store_snapshot', c.c_void_p, c.c_char_p, c.c_bool)
            load = bind(library, 'vdb_graph_cached', c.c_void_p, c.c_void_p, c.c_char_p, c.c_bool)
            reorder = bind(library, 'vdb_graph_reorder', c.c_bool, c.c_void_p)
            snapshot = read(path, True)
            if snapshot:
                index.graph = load(snapshot, path, True)
                if index.graph and not reorder(index.graph):
                    raise RuntimeError('Could not reorder the original layout')
        if not index.graph or not snapshot:
            raise RuntimeError(f'Could not open the requested layout for {database}')
        stored = data(snapshot).contents
        if (stored.count, stored.dimensions) != index.corpus.shape:
            raise RuntimeError('The snapshot and DEEP10M corpus differ in shape')
        yield snapshot, (perf_counter_ns() - start) / 1e6
    finally:
        index.close()
        if snapshot:
            close(snapshot)


def bind_search(index):
    return bind(index.library, 'vdb_graph_search_with_workspace', c.c_size_t,
                c.c_void_p, *index.library.vdb_graph_search.argtypes)


def first_query(index, query):
    search = bind_search(index)
    with native_workspace(index) as workspace:
        start = perf_counter_ns()
        found = search(index.graph, workspace, query, K, FIRST_BREADTH, None, index.hits)
        elapsed = (perf_counter_ns() - start) / 1e3
    if found != K:
        raise RuntimeError(f'First query returned {found} hits, expected {K}')
    return elapsed, tuple((hit.id, hit.distance) for hit in index.hits)


def warm_queries(index, pointers, truth):
    search = bind_search(index)
    rankings = []

    def decode(count):
        hits = tuple((hit.id, hit.distance) for hit in index.hits[:count])
        rankings.append(hits)
        return [record_id for record_id, _ in hits]

    with native_workspace(index) as workspace:
        rows = {}
        for ef in BREADTHS:
            def run_query(query):
                return search(index.graph, workspace, query, K, ef, None, index.hits)

            for query in pointers:
                if run_query(query) != K:
                    raise RuntimeError(f'Could not warm layout search at ef={ef}')
            rows[ef] = measure(run_query, decode, pointers, truth, index.data.count)
    return {'measurements': rows, 'estimated_p95': {str(t): interpolated_p95(rows, t) for t in (0.95, 0.99)}}, rankings


def paired_warm_queries(baseline, current, database, pointers, truth, baseline_persisted):
    old, new = bind_search(baseline), bind_search(current)
    with (open_layout(baseline, database, persisted=baseline_persisted), open_layout(current, database, persisted=True),
          native_workspace(baseline) as before, native_workspace(current) as after):
        return {ef: measure_pair(
            lambda q: old(baseline.graph, before, q, K, ef, None, current.hits),
            lambda q: new(current.graph, after, q, K, ef, None, current.hits),
            pointers, current.hits, f'layout cache ef={ef}', truth,
        ) for ef in BREADTHS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture', type=Path, help='DEEP10M fixture with its original .hnsw sidecar')
    parser.add_argument('--baseline-library', required=True, type=Path)
    parser.add_argument('--persisted-baseline', action='store_true', help='Reopen the saved layout with both libraries')
    parser.add_argument('--library', type=Path, default=Path('build/libvdb-benchmark.so'))
    parser.add_argument('--paired-warm', action='store_true', help='Also alternate queries with both layouts resident')
    parser.add_argument('--reopen-passes', type=int, default=PASSES)
    args = parser.parse_args()
    if args.reopen_passes < 1:
        parser.error('select at least one reopen pass')
    corpus = base_vectors(args.fixture)
    query_ids, queries, truth = benchmark_queries(args.fixture, corpus)
    split = CALIBRATION_QUERIES
    pointers = [row.ctypes.data_as(FLOATS) for row in queries[split:]]
    release_mapped_pages(corpus)
    database = args.fixture / 'deep-10m.vdb'
    cache = database.with_suffix('.vdb.hnsw.layout')
    if not database.with_suffix('.vdb.hnsw').is_file():
        parser.error('prepare the original graph sidecar before running this benchmark')
    baseline = NativeIndex(args.baseline_library, corpus)
    current = NativeIndex(args.library, corpus)
    build_ms = None
    if not cache.exists():
        with open_layout(current, database, persisted=False) as (snapshot, _):
            save = bind(current.library, 'vdb_graph_save_layout', c.c_bool, c.c_char_p, c.c_void_p, c.c_void_p)
            start = perf_counter_ns()
            if not save(bytes(database.absolute()), snapshot, current.graph):
                raise RuntimeError('Could not prime the reordered sidecar')
            build_ms = (perf_counter_ns() - start) / 1e6
    cache_stamp = cache.stat()
    baseline_mode = 'baseline_persisted' if args.persisted_baseline else 'reorder_on_open'
    modes = {baseline_mode: (baseline, args.persisted_baseline), 'persisted': (current, True)}
    samples = {mode: [] for mode in modes}
    first = {mode: [] for mode in modes}
    mapped = []
    first_rows = [turn % len(pointers) for turn in range(args.reopen_passes)]
    if hasattr(current.library, 'vdb_store_layout_is_mapped'):
        is_mapped = bind(current.library, 'vdb_store_layout_is_mapped', c.c_bool, c.c_void_p)
    else:
        is_mapped = None
    warm = {}
    reference = None
    for turn, row in enumerate(first_rows):
        order = modes if turn % 2 == 0 else reversed(modes)
        first_reference = None
        for mode in order:
            index, persisted = modes[mode]
            with open_layout(index, database, persisted=persisted) as (snapshot, startup):
                samples[mode].append(startup)
                if mode == 'persisted' and is_mapped is not None:
                    mapped.append(is_mapped(snapshot))
                elapsed, hits = first_query(index, pointers[row])
                first[mode].append(elapsed)
                if first_reference is not None and hits != first_reference:
                    raise RuntimeError('The reopened layout changed the first query results')
                first_reference = hits
                if turn == args.reopen_passes - 1:
                    warm[mode], rankings = warm_queries(index, pointers, truth[split:])
                    if reference is not None and rankings != reference:
                        raise RuntimeError('The reopened layout changed ranked IDs or distances')
                    reference = rankings
            print(f'{mode} open {turn + 1}: {startup:.1f} ms, first query {elapsed:.1f} us',
                  file=sys.stderr, flush=True)
    paired = (paired_warm_queries(baseline, current, database, pointers, truth[split:], args.persisted_baseline)
              if args.paired_warm else None)
    actual = cache.stat()
    if (actual.st_mtime_ns, actual.st_size) != (cache_stamp.st_mtime_ns, cache_stamp.st_size):
        raise RuntimeError('A cache hit rewrote the sidecar')
    print(json.dumps({'rows': len(corpus), 'dimensions': corpus.shape[1], 'k': K,
                      'query_ids': query_ids[split:].tolist(), 'passes': PASSES,
                      'reopen_passes': args.reopen_passes, 'mapped_reopens': sum(mapped) if mapped else None,
                      'ranked_ids_and_distances_identical': True, 'cache_bytes': actual.st_size,
                      'cache_publish_ms': build_ms,
                      'reopen': {mode: {'samples_ms': values, 'median_ms': median(values)}
                                 for mode, values in samples.items()},
                      'first_query': {'ef': FIRST_BREADTH, 'query_ids': query_ids[split:][first_rows].tolist(),
                                      'timings': {mode: {'samples_us': values, 'median_us': median(values)}
                                                  for mode, values in first.items()}}, 'warm_queries': warm,
                      'paired_warm_queries': paired}, indent=2))


if __name__ == '__main__':
    main()
