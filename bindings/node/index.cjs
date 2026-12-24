'use strict';

const { existsSync } = require('node:fs');
const { join, resolve } = require('node:path');

function addonPath() {
  if (process.env.VDB_NODE_ADDON) {
    return process.env.VDB_NODE_ADDON;
  }
  const filename = 'vector-db.node';
  const bundled = join(__dirname, 'native');
  if (existsSync(bundled)) {
    const platform = `${process.platform}-${process.arch}`;
    const target = {
      'win32-x64': 'windows-x64',
      'darwin-arm64': 'macos-universal',
      'darwin-x64': 'macos-universal',
      'linux-x64': 'linux-x64-gnu',
      'linux-arm64': 'linux-arm64-gnu',
    }[platform];
    if (!target) {
      throw new Error(`This Vector DB SDK has no addon for ${platform}`);
    }
    return join(bundled, target, filename);
  }
  const singlePlatform = join(__dirname, filename);
  return existsSync(singlePlatform) ? singlePlatform : join(__dirname, '..', '..', 'build', filename);
}

const native = require(resolve(addonPath()));

function vector(values) {
  return values instanceof Float32Array && !(values.buffer instanceof SharedArrayBuffer)
    ? values
    : Float32Array.from(values);
}

function uint64(value, label = 'ID') {
  if (typeof value === 'bigint') {
    return value;
  }
  if (!Number.isSafeInteger(value)) {
    throw new TypeError(`Use an integer or a BigInt for ${label}`);
  }
  return BigInt(value);
}

// Keep the scratch space bounded even when callers request very large k.
const bufferedHits = 64;

class ReadSession {
  #handle;
  #ids;
  #distances;

  constructor(path, ef, reorderGraph, filterFallback) {
    this.#handle = native.open(path, ef, reorderGraph, filterFallback);
  }

  get info() {
    return native.info(this.#handle);
  }

  search(values, { k = 5, tag = null } = {}) {
    const query = vector(values);
    if (!native.searchInto || typeof k !== 'number' || k > bufferedHits) {
      return native.search(this.#handle, query, k, tag);
    }
    if (!this.#ids) {
      const buffer = new ArrayBuffer(bufferedHits * 16);
      this.#ids = new BigUint64Array(buffer);
      this.#distances = new Float64Array(buffer);
    }
    const count = native.searchInto(this.#handle, query, k, tag, this.#ids.buffer);
    const hits = new Array(count);
    for (let i = 0; i < count; i++) {
      hits[i] = { id: this.#ids[2 * i], squaredDistance: this.#distances[2 * i + 1] };
    }
    return hits;
  }

  searchBatch(queries, { k = 5, tag = null } = {}) {
    const width = this.info.dimensions;
    let flat;
    if (queries instanceof Float32Array) {
      flat = vector(queries);
    } else {
      const rows = Array.from(queries, vector);
      flat = new Float32Array(rows.length * width);
      rows.forEach((row, i) => {
        if (row.length !== width) throw new RangeError('Wrong dimensions');
        flat.set(row, i * width);
      });
    }
    if (!Number.isSafeInteger(k) || k <= 0) throw new RangeError('Expected positive k');
    if (!flat.length) return [];
    if (flat.length % width) throw new RangeError('Wrong dimensions');
    return native.searchBatch(this.#handle, flat, flat.length / width, k, tag);
  }

  refresh() {
    return native.refresh(this.#handle);
  }

  close() {
    native.close(this.#handle);
  }
}

class VectorDB {
  #writer;
  #direct;
  #path;

  constructor(path) {
    this.#path = resolve(path);
  }

  static open(path, { dimensions } = {}) {
    if (dimensions !== undefined && (!Number.isSafeInteger(dimensions) || dimensions <= 0)) {
      throw new RangeError('dimensions must be a positive integer');
    }
    const db = new VectorDB(path);
    if (!existsSync(db.path)) {
      if (dimensions === undefined) {
        throw new RangeError('dimensions are required to create a vector store');
      }
      try {
        db.create({ dimensions });
        return db;
      } catch (error) {
        if (error.code !== 'VDB_9') throw error;
      }
    }
    const actual = db.info.dimensions;
    if (dimensions !== undefined && actual !== dimensions) {
      throw new RangeError(`Store has ${actual} dimensions, requested ${dimensions}`);
    }
    return db;
  }

  static openOrCreate = VectorDB.open;

  get info() {
    return native.inspect(this.#path);
  }

  get path() {
    return this.#path;
  }

  create({ dimensions }) {
    native.create(this.#path, dimensions);
  }

  add(id, values, { tag = 0 } = {}) {
    this.#writer ??= native.writer(this.#path);
    native.add(this.#writer, uint64(id), tag, vector(values));
  }

  addBatch(ids, vectors, { tags } = {}) {
    const keys = ids instanceof BigUint64Array && !(ids.buffer instanceof SharedArrayBuffer)
      ? ids : BigUint64Array.from(ids, id => {
        const key = uint64(id);
        if (key < 0n || key > 0xffffffffffffffffn) throw new RangeError('Invalid uint64 ID');
        return key;
      });
    let labels;
    if (tags == null) {
      labels = new Uint32Array(keys.length);
    } else if (tags instanceof Uint32Array && !(tags.buffer instanceof SharedArrayBuffer)) {
      labels = tags;
    } else {
      labels = Uint32Array.from(tags, tag => {
        if (!Number.isInteger(tag) || tag < 0 || tag > 0xffffffff) throw new RangeError('Invalid tag');
        return tag;
      });
    }
    const count = keys.length;
    if (!count || labels.length !== count) throw new RangeError('Expected one tag per ID and a nonempty batch');
    let flat;
    if (vectors instanceof Float32Array) {
      flat = vector(vectors);
      if (!flat.length || flat.length % count) throw new RangeError('Invalid dimensions');
    } else {
      let i = 0, width;
      for (const input of vectors) {
        if (i >= count) throw new RangeError('Too many vectors');
        // set() already copies typed rows into a private batch buffer.
        const row = Array.isArray(input) || input instanceof Float32Array ? input : vector(input);
        if (i === 0) {
          width = row.length;
          if (!width || width > 4096) throw new RangeError('Invalid dimensions');
          flat = new Float32Array(count * width);
        }
        if (row.length !== width) throw new RangeError('Invalid dimensions');
        flat.set(row, i++ * width);
      }
      if (i !== count) throw new RangeError('Expected one vector per ID');
    }
    // Iterators can resize or detach previously supplied buffers.
    if (keys.length !== count || labels.length !== count) throw new RangeError('Batch size changed');
    this.#writer ??= native.writer(this.#path);
    native.addBatch(this.#writer, keys, labels, flat);
  }

  #current() {
    if (this.#direct) this.#direct.refresh();
    else this.#direct = this.readSession();
    return this.#direct;
  }

  search(vector, options) {
    return this.#current().search(vector, options);
  }

  searchBatch(queries, options) {
    return this.#current().searchBatch(queries, options);
  }

  close() {
    this.#direct?.close();
    this.#direct = undefined;
    this.closeWriter();
  }

  closeWriter() {
    if (this.#writer) native.closeWriter(this.#writer);
    this.#writer = undefined;
  }

  readSession({ ef = 0, reorderGraph = false, filterFallback = false } = {}) {
    return new ReadSession(this.#path, ef, reorderGraph, filterFallback);
  }
}

class DocumentCollection {
  #handle;

  constructor(path, { chunkTokens } = {}) {
    if (chunkTokens === 0) {
      throw new RangeError('chunkTokens must be positive');
    }
    this.#handle = native.openCollection(resolve(path), chunkTokens === undefined ? 0 : chunkTokens);
  }

  static open(path, { chunkTokens = 128 } = {}) {
    if (!Number.isSafeInteger(chunkTokens) || chunkTokens <= 0) {
      throw new RangeError('chunkTokens must be a positive integer');
    }
    const file = resolve(path);
    if (existsSync(file)) return new DocumentCollection(file);
    try {
      return DocumentCollection.create(file, { chunkTokens });
    } catch (error) {
      // Exclusive creation may lose a race to another process.
      if (error.code !== 'VDB_9') throw error;
      return new DocumentCollection(file);
    }
  }

  static openOrCreate = DocumentCollection.open;

  static create(path, { chunkTokens = 128 } = {}) {
    return new DocumentCollection(path, { chunkTokens });
  }

  upsert(id, text, { tag = 0 } = {}) {
    native.upsertDocument(this.#handle, uint64(id), tag, text);
  }

  delete(id) {
    native.deleteDocument(this.#handle, uint64(id));
  }

  compact() {
    return native.compactCollection(this.#handle);
  }

  setAutoCompaction(minObsoleteBytes) {
    native.setAutoCompaction(this.#handle, uint64(minObsoleteBytes, 'minObsoleteBytes'));
  }

  search(query, { k = 5, tag = null } = {}) {
    return native.searchDocuments(this.#handle, query, k, tag);
  }

  close() {
    native.closeCollection(this.#handle);
  }
}

exports.VectorDB = VectorDB;
exports.DocumentCollection = DocumentCollection;
