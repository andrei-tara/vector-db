'use strict';

const { existsSync } = require('node:fs');
const { join, resolve } = require('node:path');

const filename = 'vector-db-native.node';
const bundled = join(__dirname, filename);
const addon = process.env.VDB_NODE_ADDON || (
  existsSync(bundled) ? bundled : join(__dirname, '..', '..', 'build', filename)
);
const native = require(resolve(addon));

function vector(values) {
  return values instanceof Float32Array && !(values.buffer instanceof SharedArrayBuffer)
    ? values
    : Float32Array.from(values);
}

function uint64Id(id) {
  if (typeof id === 'bigint') {
    return id;
  }
  if (!Number.isSafeInteger(id)) {
    throw new TypeError('Use an integer or a BigInt for the ID');
  }
  return BigInt(id);
}

class ReadSession {
  #handle;

  constructor(path, ef, reorderGraph) {
    this.#handle = native.open(path, ef, reorderGraph);
  }

  get info() {
    return native.info(this.#handle);
  }

  search(values, { k = 5, tag = null } = {}) {
    return native.search(this.#handle, vector(values), k, tag);
  }

  refresh() {
    return native.refresh(this.#handle);
  }

  close() {
    native.close(this.#handle);
  }
}

class VectorDB {
  #path;

  constructor(path) {
    this.#path = resolve(path);
  }

  get path() {
    return this.#path;
  }

  create({ dimensions }) {
    native.create(this.#path, dimensions);
  }

  add(id, values, { tag = 0 } = {}) {
    native.add(this.#path, uint64Id(id), tag, vector(values));
  }

  readSession({ ef = 0, reorderGraph = false } = {}) {
    return new ReadSession(this.#path, ef, reorderGraph);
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

  static create(path, { chunkTokens = 128 } = {}) {
    return new DocumentCollection(path, { chunkTokens });
  }

  upsert(id, text, { tag = 0 } = {}) {
    native.upsertDocument(this.#handle, uint64Id(id), tag, text);
  }

  delete(id) {
    native.deleteDocument(this.#handle, uint64Id(id));
  }

  compact() {
    return native.compactCollection(this.#handle);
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
