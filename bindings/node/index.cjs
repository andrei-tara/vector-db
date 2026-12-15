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
    if (typeof id !== 'bigint') {
      if (!Number.isSafeInteger(id)) {
        throw new TypeError('Use an integer or a BigInt for the ID');
      }
      id = BigInt(id);
    }
    native.add(this.#path, id, tag, vector(values));
  }

  readSession({ ef = 0, reorderGraph = false } = {}) {
    return new ReadSession(this.#path, ef, reorderGraph);
  }
}

exports.VectorDB = VectorDB;
