# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib==3.10.8"]
# ///
"""Plot matched-recall DEEP10M and SIFT1M results with the reference workloads."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FixedLocator, FuncFormatter, MultipleLocator

BACKGROUND = '#F8FAFC'
INK = '#172638'
MUTED = '#45576B'
RULE = '#D6E0E9'
COLORS = {'vdb': '#08786B', 'faiss': '#5B7294', 'sqlite': '#A47035',
          'usearch': '#7756A3', 'hnswlib': '#926332', 'lancedb': '#B34B57'}
ENGINE_LABELS = {'vdb': 'Vector DB HNSW', 'faiss': 'Faiss HNSWFlat', 'usearch': 'USearch HNSW',
                 'hnswlib': 'hnswlib', 'lancedb': 'LanceDB IVF-HNSW-SQ'}
TARGETS = ('0.95', '0.99')
LOG_TICKS = (0.01, 0.02, 0.05, 0.10, 0.20, 0.50, 1, 2, 5, 10, 20, 50, 100, 200)
GLOVE = {'vdb': 'vector-db exact', 'faiss': 'Faiss FlatL2', 'sqlite': 'sqlite-vec exact'}


def decorate_axis(axis, xlabel):
    axis.set_axisbelow(True)
    axis.grid(axis='x', color=RULE, linewidth=0.8)
    axis.spines[['left', 'right', 'top']].set_visible(False)
    axis.spines['bottom'].set_color(RULE)
    axis.tick_params(axis='x', length=0, colors=MUTED, labelsize=10, pad=7)
    axis.tick_params(axis='y', length=0, colors=INK, labelsize=10.5, pad=8)
    axis.set_xlabel(xlabel, color=MUTED, fontsize=10, labelpad=9)


def section(fig, x, y, title, subtitle):
    fig.text(x, y, title, fontsize=16, weight='bold', color=INK)
    fig.text(x, y - 0.022 * 12.6 / fig.get_figheight(), subtitle, fontsize=10.5, color=MUTED)


def divider(fig, y):
    fig.add_artist(Line2D([0.055, 0.945], [y, y], transform=fig.transFigure, color=RULE, linewidth=1))


def recall_panels(fig, report, title, subtitle, heading_y, axes_y, axes_height=0.149):
    values = {target: {engine: report['engines'][engine]['interpolated_p95'][target]['p95_us'] / 1000
                       for engine in ENGINE_LABELS} for target in TARGETS}
    points = [value for row in values.values() for value in row.values()]
    left, right = min(points) * 0.70, max(points) * 1.70
    ticks = [tick for tick in LOG_TICKS if left < tick < right]
    positions = list(reversed(range(len(ENGINE_LABELS))))
    section(fig, 0.055, heading_y, title, subtitle)
    for column, target in enumerate(TARGETS):
        x = (0.229, 0.617)[column]
        axis = fig.add_axes([x, axes_y, 0.284, axes_height])
        axis.set_xscale('log')
        axis.set_xlim(left, right)
        axis.set_ylim(-0.58, len(ENGINE_LABELS) - 0.42)
        axis.xaxis.set_major_locator(FixedLocator(ticks))
        axis.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f'{value:g}'))
        axis.minorticks_off()
        axis.grid(axis='y', linewidth=0.65, color='#E5EBF1')
        labels = list(ENGINE_LABELS.values()) if column == 0 else [''] * len(ENGINE_LABELS)
        axis.set_yticks(positions, labels)
        axis.set_title(f'{float(target):.0%} recall@10', loc='left', fontsize=13,
                       weight='bold', color=INK, pad=12)
        decorate_axis(axis, 'Estimated p95 latency (ms, log scale)')
        for y, engine in zip(positions, ENGINE_LABELS, strict=True):
            value = values[target][engine]
            axis.scatter(value, y, color=COLORS[engine], s=57, zorder=3)
            axis.annotate(f'{value:.2f}', (value, y), xytext=(8, 0), textcoords='offset points',
                          color=INK, fontsize=10.5, weight='semibold', va='center')


def reference_bars(fig, rect, values, labels, major_step):
    axis = fig.add_axes(rect)
    positions = list(reversed(range(len(values))))
    axis.set_xlim(0, max(values.values()) * 1.26)
    axis.set_ylim(-0.55, len(values) - 0.45)
    axis.set_yticks(positions, labels)
    axis.xaxis.set_major_locator(MultipleLocator(major_step))
    decorate_axis(axis, 'p95 latency (ms)  ·  lower is better')
    for y, (engine, value) in zip(positions, values.items(), strict=True):
        axis.barh(y, value, color=COLORS[engine], height=0.39, zorder=2)
        axis.annotate(f'{value:.2f}', (value, y), xytext=(7, 0), textcoords='offset points',
                      color=INK, fontsize=10.5, weight='semibold', va='center')


def draw_deep10m(report, output):
    with plt.rc_context({'font.family': 'DejaVu Sans', 'figure.facecolor': BACKGROUND,
                         'axes.facecolor': BACKGROUND, 'text.color': INK}):
        fig = plt.figure(figsize=(12.4, 4.4))
        recall_panels(fig, report, 'DEEP10M across five engines',
                      'Apple M4  ·  10 million vectors  ·  128 held-out queries  ·  One search worker per engine',
                      0.90, 0.21, 0.47)
        previous = report.get('vector_db_before')
        if previous:
            changes = []
            for target in TARGETS:
                before = previous['interpolated_p95'][target]['p95_us'] / 1000
                after = report['engines']['vdb']['interpolated_p95'][target]['p95_us'] / 1000
                changes.append(f'{float(target):.0%} recall {before:.2f} → {after:.2f} ms')
            label = previous.get('change', 'ARM64 batching')
            fig.text(0.055, 0.057, f'Vector DB before and after {label}  ·  ' + '  ·  '.join(changes),
                     fontsize=10, color=MUTED)
        fig.savefig(output, dpi=150)
        plt.close(fig)


def draw(deep, sift, glove, output):
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'figure.facecolor': BACKGROUND,
                         'axes.facecolor': BACKGROUND, 'text.color': INK})
    fig = plt.figure(figsize=(13.2, 12.6))
    fig.text(0.055, 0.960, 'Vector DB performance', fontsize=31, weight='bold', color=INK)
    fig.text(0.055, 0.930, 'Warm top-10 API queries  ·  Apple M4  ·  One search worker per engine',
             fontsize=12, color=MUTED)
    divider(fig, 0.905)

    recall_panels(fig, deep, 'DEEP10M across five engines',
                  '10 million vectors × 96 dimensions  ·  independently built indexes', 0.875, 0.654)
    divider(fig, 0.609)
    recall_panels(fig, sift, 'SIFT1M across the same engines',
                  '1 million vectors × 128 dimensions  ·  independently built indexes', 0.578, 0.358)
    divider(fig, 0.314)

    section(fig, 0.055, 0.285, 'Filtered HNSW',
            'DEEP10M reference  ·  5% eligible  ·  both exceed 99% recall')
    filtered = deep['filtered_reference']['measurements']
    reference_bars(fig, [0.170, 0.114, 0.279, 0.125],
                   {key: filtered[key]['p95_us'] / 1000 for key in ('vdb', 'faiss')},
                   [f"{label}\n{filtered[key]['recall_at_10']:.2%} recall"
                    for key, label in (('vdb', 'Vector DB'), ('faiss', 'Faiss HNSWFlat'))], 10)

    section(fig, 0.526, 0.285, 'Exact search at full recall',
            'GloVe-25  ·  25,000 vectors × 25 dimensions  ·  100% recall')
    reference_bars(fig, [0.662, 0.114, 0.258, 0.125],
                   {key: float(glove[label]['p95_us']) / 1000 for key, label in GLOVE.items()},
                   ['Vector DB', 'Faiss FlatL2', 'SQLite / sqlite-vec'], 0.25)

    divider(fig, 0.064)
    fig.text(0.055, 0.045,
             'DEEP10M and SIFT1M each used 128 held-out queries. Unfiltered p95 is interpolated at equal recall. The filtered panel uses synthetic tags.',
             fontsize=9, color=MUTED)
    fig.text(0.055, 0.026,
             'Faiss 1.13.2, USearch 2.26.6, hnswlib 0.8.0, LanceDB 0.42.1 (128 partitions). GloVe-25 uses a separate 512-query run with sqlite-vec 0.1.9.',
             fontsize=9, color=MUTED)
    fig.savefig(output, dpi=180)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog='Provide only DEEP10M and an output path for the standalone chart.',
    )
    parser.add_argument('deep10m', type=Path)
    parser.add_argument('sift1m', type=Path, nargs='?')
    parser.add_argument('glove25', type=Path, nargs='?')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if (args.sift1m is None) != (args.glove25 is None):
        parser.error('The combined chart requires both SIFT1M and GloVe-25 results.')
    deep = json.loads(args.deep10m.read_text())
    if args.sift1m is None:
        draw_deep10m(deep, args.output)
        return
    with args.glove25.open(newline='', encoding='utf-8') as source:
        glove = {row['method']: row for row in csv.DictReader(source)
                 if row['split'] == 'evaluation' and row['method'] in GLOVE.values()}
    draw(deep, json.loads(args.sift1m.read_text()), glove, args.output)


if __name__ == '__main__':
    main()
