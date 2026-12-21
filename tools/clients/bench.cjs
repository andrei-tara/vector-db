const fs = require('node:fs');
const crypto = require('node:crypto');
const { VectorDB } = require(process.argv[2]);
const db = new VectorDB(process.argv[3]);
const data = fs.readFileSync('data/varied.bin');
const queries = Array.from({ length: 2048 }, (_, i) =>
  new Float32Array(data.buffer, data.byteOffset + i * 96 * 4, 96));
const readers = new Map();
for (const ef of [34, 96]) {
  const reader = db.readSession({ ef, reorderGraph: true });
  readers.set(ef, reader);
  const digest = crypto.createHash('sha256');
  const pair = Buffer.alloc(16);
  for (const query of queries) {
    for (const hit of reader.search(query, { k: 10 })) {
      pair.writeBigUInt64LE(hit.id);
      pair.writeDoubleLE(hit.squaredDistance, 8);
      digest.update(pair);
    }
  }
  console.log(digest.digest('hex'));
}
const now = process.hrtime.bigint;
require('node:readline').createInterface({ input: process.stdin }).on('line', line => {
  const reader = readers.get(Number(line));
  const times = new Float64Array(queries.length);
  const start = now();
  for (let i = 0; i < queries.length; ++i) {
    const t = now();
    if (reader.search(queries[i], { k: 10 }).length !== 10) throw Error('Missing hits');
    times[i] = Number(now() - t);
  }
  const elapsed = Number(now() - start);
  times.sort();
  console.log(times.length * 1e9 / elapsed, times[Math.ceil(.95 * times.length) - 1] / 1e3,
    times[Math.ceil(.99 * times.length) - 1] / 1e3);
}).on('close', () => {
  for (const reader of readers.values()) reader.close();
});
