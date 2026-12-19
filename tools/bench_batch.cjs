// One command per batch. Keep fixture preparation outside the timed region.
const fs = require('node:fs');
const crypto = require('node:crypto');
const { VectorDB } = require(process.argv[2]);
const path = process.argv[3];
const db = new VectorDB(path);
db.create({ dimensions: 96 });
const values = Float32Array.from({ length: 512 * 96 }, (_, i) => i % 96 / 96);
const rows = Array.from({ length: 512 }, (_, i) => values.subarray(i * 96, (i + 1) * 96));
const tags = new Uint32Array(512);
let first = 1;
require('node:readline').createInterface({ input: process.stdin }).on('line', mode => {
  const ids = BigUint64Array.from({ length: 512 }, (_, j) => BigInt(first + j));
  first += 512;
  const start = process.hrtime.bigint();
  db.addBatch(ids, mode === 'flat' ? values : rows, { tags });
  console.log(Number(process.hrtime.bigint() - start) / 1e6);
}).on('close', () => {
  db.closeWriter();
  console.log(crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex'));
});
