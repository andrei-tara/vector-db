'use strict';

const assert = require('node:assert/strict');
const { VectorDB } = require(process.env.VDB_NODE_PACKAGE || '../bindings/node');
assert.throws(() => VectorDB.open(process.argv[2]), /dimensions/);
const db = VectorDB.open(process.argv[2], { dimensions: 2 });
const last = (1n << 64n) - 1n;
const reader = db.readSession();
try {
  const query = new Float32Array([0, 1]);
  assert.deepEqual(reader.search(query), []);
  assert.deepEqual(db.searchBatch([query]), [[]]);
  db.add(last, query, { tag: 7 });
  db.add(1n, [1, 0], { tag: 8 });
  assert.deepEqual(reader.search(query), []);
  assert.deepEqual(db.search(query, { k: 1, tag: 7 }), [{ id: last, squaredDistance: 0 }]);
  assert.throws(() => db.search([NaN, 0]), { code: 'VDB_1' });
  db.close();
  db.close();
  reader.refresh();
  const expected = [{ id: last, squaredDistance: 0 }, { id: 1n, squaredDistance: 2 }];
  const rows = [query, [1, 0]];
  assert.deepEqual(reader.searchBatch(rows), rows.map(row => reader.search(row)));
  assert.deepEqual(db.searchBatch(new Float32Array([0, 1, 1, 0]), { tag: 7 }),
                   [[expected[0]], [{ id: last, squaredDistance: 2 }]]);
  assert.deepEqual(db.searchBatch([]), []);
  assert.throws(() => db.searchBatch([[1, 0], [1]]));
  assert.throws(() => db.searchBatch([[1, 0], [NaN, 0]]));
  const index = db.readSession({ ef: 34, reorderGraph: true });
  try {
    assert.deepEqual(index.searchBatch(rows), rows.map(row => index.search(row)));
  } finally {
    index.close();
    db.close();
  }
  const saved = reader.search(query, { k: 2 });
  for (const k of [5, 64, 65, Number.MAX_SAFE_INTEGER]) {
    assert.deepEqual(reader.search(query, { k }), expected);
  }
  assert.deepEqual(reader.search(query, { tag: 8 }), expected.slice(1));
  assert.deepEqual(reader.search(query, { tag: 0 }), []);
  assert.deepEqual(reader.search([1, 0], { k: 1 }), [{ id: 1n, squaredDistance: 0 }]);
  assert.throws(() => reader.search([NaN, 0]), { code: 'VDB_1' });
  for (const k of [0, -1, 1.5, NaN, Infinity]) {
    assert.throws(() => reader.search(query, { k }));
  }
  assert.deepEqual(saved, expected);
} finally {
  reader.close();
}
assert.throws(() => reader.search([1, 0]), /closed/);

assert.throws(() => VectorDB.open(db.path, { dimensions: 3 }), RangeError);
assert.equal(VectorDB.openOrCreate, VectorDB.open);
const reopened = VectorDB.open(db.path);
assert.equal(reopened.info.dimensions, 2);
assert.equal(reopened.search([1, 0])[0].id, 1n);
reopened.close();

if (process.env.VDB_NODE_ADDON) {
  const addon = require(process.env.VDB_NODE_ADDON);
  const handle = addon.open(db.path, 0, false);
  try {
    const q = new Float32Array([0, 1]);
    assert.throws(() => addon.searchInto(handle, q, 2, null, new ArrayBuffer(16)), /buffer/);
  } finally {
    addon.close(handle);
  }
}
console.log('Vector search passed on', process.platform, process.arch);

// A selective tag can lie beyond the approximate shortlist.
{
  const rare = VectorDB.open(process.argv[2] + '.rare', { dimensions: 2 });
  try {
    for (let i = 0; i < 128; ++i) rare.add(i, [i, 0], { tag: i >= 124 ? 1 : 0 });
    const reader = rare.readSession({ ef: 34, filterFallback: true });
    try {
      const hits = reader.search([0, 0], { k: 3, tag: 1 });
      assert.deepEqual(hits.map(hit => hit.id), [124n, 125n, 126n]);
      assert.deepEqual(reader.searchBatch(new Float32Array(4), { k: 3, tag: 1 }), [hits, hits]);
    } finally {
      reader.close();
    }
  } finally {
    rare.close();
  }
}
