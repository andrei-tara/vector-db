# /// script
# requires-python = ">=3.11"
# dependencies = ["faiss-cpu==1.13.2", "numpy==2.4.6", "sqlite-vec==0.1.9", "hnswlib==0.8.0", "usearch==2.26.6", "lancedb==0.42.1"]
# ///
"""Build independent DEEP10M indexes and measure their held-out recall frontiers."""

import argparse
import ctypes as c
import json
import os
import sys
from importlib.metadata import version
from pathlib import Path
from time import monotonic

from tools.compare_engines import FLOATS, K, PASSES, NativeIndex, faiss, measure, np
from tools.measure_deep10m import (
    CALIBRATION_QUERIES, RECALL_TARGETS, base_vectors, benchmark_queries, faiss_ids,
    interpolated_p95, native_ids, native_workspace, read_faiss, release_mapped_pages,
)
from tools.measure_exact_search import open_graph

ENGINES = ('vdb', 'faiss', 'hnswlib', 'usearch', 'lancedb')
BUILD_ENGINES = ('hnswlib', 'usearch', 'lancedb')
HNSW_BREADTHS = (32, 48, 64, 96, 128, 160, 192, 256, 320, 384, 512, 640, 768, 1024, 1536, 2048, 3072, 4096)
BATCH_SIZE = 250_000
M = 12
EF_CONSTRUCTION = 96
LANCE_PARTITIONS = 128


def graph_ready(engine, index, rows, dimensions):
    count = index.element_count if engine == 'hnswlib' else len(index)
    graph_m = index.M if engine == 'hnswlib' else index.connectivity
    graph_dimensions = index.dim if engine == 'hnswlib' else index.ndim
    if count != rows or graph_dimensions != dimensions or graph_m != M:
        raise RuntimeError(f'{engine} index differs from the requested DEEP10M configuration')


def build_graph(engine, corpus, directory, threads):
    rows, dimensions = corpus.shape
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f'{engine}.index'
    checkpoint = directory / f'{engine}.checkpoint'

    if engine == 'hnswlib':
        import hnswlib
        index = hnswlib.Index(space='l2', dim=dimensions)
        if output.exists() or checkpoint.exists():
            index.load_index(str(output if output.exists() else checkpoint), max_elements=rows)
        else:
            index.init_index(max_elements=rows, M=M, ef_construction=EF_CONSTRUCTION, random_seed=42)
        count = index.element_count
        insert = lambda vectors, keys: index.add_items(vectors, keys, num_threads=threads)
        save = index.save_index
        dtype = np.int64
    else:
        from usearch.index import Index
        if output.exists() or checkpoint.exists():
            index = Index.restore(str(output if output.exists() else checkpoint))
        else:
            index = Index(ndim=dimensions, metric='l2sq', dtype='f32', connectivity=M,
                          expansion_add=EF_CONSTRUCTION)
        count = len(index)
        insert = lambda vectors, keys: index.add(keys, vectors, threads=threads)
        save = index.save
        dtype = np.uint64

    if output.exists():
        graph_ready(engine, index, rows, dimensions)
        print(f'{engine} existing index validated', file=sys.stderr, flush=True)
        return
    start = monotonic()
    for offset in range(count, rows, BATCH_SIZE):
        end = min(offset + BATCH_SIZE, rows)
        insert(corpus[offset:end], np.arange(offset + 1, end + 1, dtype=dtype))
        elapsed = monotonic() - start
        print(f'{engine} {end:,}/{rows:,} vectors indexed at {(end-count)/elapsed:,.0f} vectors/s',
              file=sys.stderr, flush=True)
        if end == rows // 2:
            temporary = checkpoint.with_suffix('.writing')
            save(str(temporary))
            temporary.replace(checkpoint)
    graph_ready(engine, index, rows, dimensions)
    temporary = output.with_suffix('.writing')
    save(str(temporary))
    temporary.replace(output)
    checkpoint.unlink(missing_ok=True)
    print(f'{engine} index ready after {monotonic() - start:.1f}s', file=sys.stderr, flush=True)


def build_lance(corpus, directory):
    import lancedb
    from lancedb.index import HnswSq
    import pyarrow as pa

    start = monotonic()
    rows, dimensions = corpus.shape
    directory.mkdir(parents=True, exist_ok=True)
    db = lancedb.connect(directory / 'lance')
    if 'deep' in db.list_tables().tables:
        table = db.open_table('deep')
    else:
        schema = pa.schema([('id', pa.int64()), ('vector', pa.list_(pa.float32(), dimensions))])

        def batches():
            for offset in range(0, rows, BATCH_SIZE):
                end = min(offset + BATCH_SIZE, rows)
                keys = pa.array(np.arange(offset + 1, end + 1, dtype=np.int64))
                vectors = pa.FixedSizeListArray.from_arrays(pa.array(corpus[offset:end].reshape(-1)), dimensions)
                yield pa.record_batch([keys, vectors], schema=schema)

        table = db.create_table('deep', data=pa.RecordBatchReader.from_batches(schema, batches()))
    if table.count_rows() != rows:
        raise RuntimeError('LanceDB table does not contain all DEEP10M vectors')
    print(f'LanceDB ingested {rows:,} vectors, preparing the HNSW-SQ index', file=sys.stderr, flush=True)
    if not table.list_indices():
        config = HnswSq(distance_type='l2', num_partitions=LANCE_PARTITIONS, m=M,
                        ef_construction=EF_CONSTRUCTION)
        table.create_index('vector', config=config)
    verify_lance(table, rows)
    print(f'LanceDB index ready after {monotonic() - start:.1f}s', file=sys.stderr, flush=True)


def verify_lance(table, rows):
    stats = table.index_stats('vector_idx')
    if (stats is None or stats.num_indexed_rows != rows or stats.num_unindexed_rows != 0
            or stats.index_type != 'IVF_HNSW_SQ' or stats.distance_type != 'l2'):
        raise RuntimeError(f'LanceDB index is incomplete or incorrectly configured: {stats}')


def measure_graph(engine, index, corpus, queries, truth, breadths):
    reports = {}
    if engine == 'faiss':
        matrices = [query.reshape(1, -1) for query in queries]
        for ef in breadths:
            index.hnsw.efSearch = ef
            reports[ef] = measure(lambda q: index.search(q, K), faiss_ids, matrices, truth, len(corpus))
    elif engine == 'hnswlib':
        index.set_num_threads(1)
        for ef in breadths:
            index.set_ef(ef)
            reports[ef] = measure(lambda q: index.knn_query(q, k=K, num_threads=1),
                                  lambda r: r[0][0], queries, truth, len(corpus))
    else:
        for ef in breadths:
            index.expansion_search = ef
            reports[ef] = measure(lambda q: index.search(q, K, threads=1),
                                  lambda r: r.keys, queries, truth, len(corpus))
    return reports


def recall_report(configs, reports):
    estimates = {str(target): interpolated_p95(reports, target) for target in RECALL_TARGETS}
    for value in estimates.values():
        if value is not None:
            value['bracketing_settings'] = [configs[n] for n in value.pop('bracketing_ef')]
    return {'configuration': configs, 'measurements': reports, 'interpolated_p95': estimates}


def measure_native(directory, library, corpus, queries, truth, configs, reorder_graph):
    index = NativeIndex(library, corpus)
    search = index.library.vdb_graph_search_with_workspace
    search.argtypes = [c.c_void_p, *index.library.vdb_graph_search.argtypes]
    search.restype = c.c_size_t
    pointers = [query.ctypes.data_as(FLOATS) for query in queries]
    layout = {}
    with open_graph(index, directory / 'deep-10m.vdb', corpus):
        release_mapped_pages(corpus)

        def timed():
            rankings = []

            def decode(found):
                if reorder_graph:
                    rankings.append(tuple((hit.id, hit.distance) for hit in index.hits[:found]))
                return native_ids(index, found)

            with native_workspace(index) as workspace:
                reports = {ef: measure(lambda q: search(index.graph, workspace, q, K, ef, None, index.hits),
                                       decode, pointers, truth, len(corpus)) for ef in configs}
            return reports, rankings

        if reorder_graph:
            baseline, reference = timed()
            reorder = index.library.vdb_graph_reorder
            reorder.argtypes = [c.c_void_p]
            reorder.restype = c.c_bool
            start = monotonic()
            if not reorder(index.graph):
                raise RuntimeError('Could not reorder the Vector DB graph')
            seconds = monotonic() - start
            layout = {'original_layout': recall_report(configs, baseline),
                      'reorder_seconds': seconds, 'identical_ranked_ids_and_distances': True}
        reports, rankings = timed()
        if reorder_graph and rankings != reference:
            raise RuntimeError('Graph reordering changed ranked IDs or distances')
    return recall_report(configs, reports) | layout


def evaluate(engine, directory, indexes, library, corpus, queries, truth, replay=None, reorder_graph=False):
    configs = replay if replay is not None else {ef: {'ef': ef} for ef in HNSW_BREADTHS}
    rows, dimensions = corpus.shape
    if engine == 'vdb':
        return measure_native(directory, library, corpus, queries, truth, configs, reorder_graph)
    if engine == 'lancedb':
        import lancedb
        session = lancedb.Session(index_cache_size_bytes=2 * 1024**3)
        table = lancedb.connect(indexes / 'lance', session=session).open_table('deep')
        verify_lance(table, rows)
        if replay is None:
            configs = {p * 10_000 + ef: {'nprobes': p, 'ef': ef, 'refine_factor': 2}
                       for p in (1, 2, 4, 8, 16, 32, 64, 96) for ef in (40, 80, 160, 320)}
        release_mapped_pages(corpus)

        def measure_lance(settings):
            def search(query):
                return (table.search(query).distance_type('l2').select(['id', '_distance']).limit(K)
                        .nprobes(settings['nprobes']).ef(settings['ef'])
                        .refine_factor(settings['refine_factor']).to_arrow())

            return measure(search, lambda r: r['id'].to_pylist(), queries, truth, rows)

        reports = {}
        for key, settings in configs.items():
            reports[key] = measure_lance(settings)
            if settings['ef'] == 320:
                print(f'LanceDB measured nprobes={settings["nprobes"]}', file=sys.stderr, flush=True)
        if replay is None and max(row['recall_at_10'] for row in reports.values()) < max(RECALL_TARGETS):
            for probes, ef, refinement in ((64, 512, 4), (96, 768, 8), (128, 1024, 8)):
                key = probes * 10_000 + ef
                settings = {'nprobes': probes, 'ef': ef, 'refine_factor': refinement}
                configs[key] = settings
                reports[key] = measure_lance(settings)
                print(f'LanceDB measured nprobes={probes}, ef={ef}, refinement={refinement}',
                      file=sys.stderr, flush=True)
                if reports[key]['recall_at_10'] >= max(RECALL_TARGETS):
                    break
    else:
        if engine == 'faiss':
            index, _ = read_faiss(directory / 'deep-10m.faiss', corpus)
        elif engine == 'hnswlib':
            import hnswlib
            index = hnswlib.Index(space='l2', dim=dimensions)
            index.load_index(str(indexes / 'hnswlib.index'))
        else:
            from usearch.index import Index
            index = Index.restore(str(indexes / 'usearch.index'))
        if engine != 'faiss':
            graph_ready(engine, index, rows, dimensions)
            release_mapped_pages(corpus)
        reports = measure_graph(engine, index, corpus, queries, truth, configs)
    return recall_report(configs, reports)


def replay_configurations(path, engine, query_ids):
    report = json.loads(path.read_text())
    if report['query_ids'] != query_ids:
        raise ValueError('Replay query IDs differ from the current holdout')
    saved = report['engines'][engine]
    settings = [setting for target in RECALL_TARGETS
                for setting in saved['interpolated_p95'][str(target)]['bracketing_settings']]
    configs = {int(key): config for key, config in saved['configuration'].items() if config in settings}
    if any(setting not in configs.values() for setting in settings):
        raise ValueError('Replay report is missing a recall-bracketing configuration')
    return configs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('action', choices=('build', 'measure'))
    parser.add_argument('engine', choices=ENGINES)
    parser.add_argument('--indexes', type=Path)
    parser.add_argument('--threads', type=int, default=4, help='Threads for hnswlib and USearch builds')
    parser.add_argument('--library', type=Path, default=Path('build/libvdb-benchmark.so'))
    parser.add_argument('--vdb-revision', default='local')
    parser.add_argument('--replay', type=Path, help='Measure the settings that bracket both recall targets in a saved comparison')
    parser.add_argument('--reorder-graph', action='store_true', help='Measure both Vector DB layouts and verify identical rankings')
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('--threads must be positive')
    if args.action == 'build' and args.engine not in BUILD_ENGINES:
        parser.error('Use measure_deep10m.py to build the Vector DB and Faiss indexes')
    if args.replay is not None and args.action != 'measure':
        parser.error('--replay is available only when measuring search')
    if args.reorder_graph and (args.action, args.engine) != ('measure', 'vdb'):
        parser.error('--reorder-graph is available only when measuring Vector DB')
    indexes = args.indexes or args.directory / 'peers'
    corpus = base_vectors(args.directory)
    faiss.omp_set_num_threads(1)
    if args.action == 'build':
        if args.engine == 'lancedb':
            build_lance(corpus, indexes)
        else:
            build_graph(args.engine, corpus, indexes, args.threads)
        return

    if args.engine == 'lancedb':
        os.environ['LANCE_CPU_THREADS'] = '1'
        os.environ['LANCE_IO_THREADS'] = '1'
    ids, queries, truth = benchmark_queries(args.directory, corpus)
    split = CALIBRATION_QUERIES
    query_ids = ids[split:].tolist()
    replay = replay_configurations(args.replay, args.engine, query_ids) if args.replay is not None else None
    result = evaluate(args.engine, args.directory, indexes, args.library, corpus, queries[split:], truth[split:],
                      replay, args.reorder_graph)
    package = {'faiss': 'faiss-cpu'}.get(args.engine, args.engine)
    engine_version = args.vdb_revision if args.engine == 'vdb' else version(package)
    metadata = {'engine': args.engine, 'version': engine_version, 'rows': len(corpus),
                'dimensions': corpus.shape[1], 'query_ids': query_ids,
                'oracle': 'official DEEP10M top-k, sampled distances verified in float64',
                'k': K, 'passes': PASSES, 'search_workers': 1, 'hnsw_m': M}
    print(json.dumps(metadata | result, indent=2))


if __name__ == '__main__':
    main()
