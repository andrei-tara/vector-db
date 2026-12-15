import type { CompactionStats, DocumentHit } from '../bindings/node';

const { DocumentCollection }: typeof import('../bindings/node') = require('../bindings/node');

const path = process.argv[2];
if (!path) {
    throw new Error('Pass the collection path created by the Python example');
}

const help = new DocumentCollection(path);
try {
    const [hit]: DocumentHit[] = help.search('How do I restore a database backup?', { k: 1, tag: 7 });
    if (!hit) {
        throw new Error('The backup article was not found');
    }
    console.log(`[${hit.id}] ${hit.passage}`);

    help.upsert(101n, 'Restore the snapshot to a staging database first.', { tag: 7 });
    help.delete(102n);
    // Automatic compaction is enabled. Compact this small example on demand.
    const { beforeBytes, afterBytes }: CompactionStats = help.compact();
    console.log(`Reclaimed ${beforeBytes - afterBytes} bytes`);
} finally {
    help.close();
}
