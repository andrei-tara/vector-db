export interface DatabaseInfo {
    readonly dimensions: number;
    readonly records: number;
}

export interface SearchHit {
    readonly id: bigint;
    readonly squaredDistance: number;
}

export interface ReadSession {
    readonly info: DatabaseInfo;
    search(vector: Iterable<number>, options?: { k?: number; tag?: number | null }): SearchHit[];
    refresh(): DatabaseInfo;
    close(): void;
}

export class VectorDB {
    constructor(path: string);
    readonly path: string;
    create(options: { dimensions: number }): void;
    closeWriter(): void;
    addBatch(ids: Iterable<number | bigint>, vectors: Float32Array | Iterable<Iterable<number>>,
             options?: { tags?: Iterable<number> }): void;
    add(id: number | bigint, vector: Iterable<number>, options?: { tag?: number }): void;
    readSession(options?: { ef?: number; reorderGraph?: boolean }): ReadSession;
}

export interface DocumentHit extends SearchHit {
    readonly tag: number;
    readonly byteStart: number;
    readonly byteEnd: number;
    readonly passage: string;
}

export interface CompactionStats {
    readonly beforeBytes: bigint;
    readonly afterBytes: bigint;
}

export class DocumentCollection {
    constructor(path: string, options?: { chunkTokens?: number });
    /** Open an existing collection or create one with the default chunk size. */
    static openOrCreate(path: string): DocumentCollection;
    static create(path: string, options?: { chunkTokens?: number }): DocumentCollection;
    upsert(id: number | bigint, text: string, options?: { tag?: number }): void;
    delete(id: number | bigint): void;
    compact(): CompactionStats;
    setAutoCompaction(minObsoleteBytes: number | bigint): void;
    search(query: string, options?: { k?: number; tag?: number | null }): DocumentHit[];
    close(): void;
}
