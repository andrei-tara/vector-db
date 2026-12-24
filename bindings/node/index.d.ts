export interface DatabaseInfo {
    readonly dimensions: number;
    readonly records: number;
}

export interface SearchHit {
    readonly id: bigint;
    readonly squaredDistance: number;
}

export interface SearchOptions {
    /** Maximum hits to return. Defaults to five. */
    k?: number;
    /** Omit or pass null to search across all tags. */
    tag?: number | null;
}

export interface ReadSession {
    readonly info: DatabaseInfo;
    search(vector: Iterable<number>, options?: SearchOptions): SearchHit[];
    searchBatch(queries: Float32Array | Iterable<Iterable<number>>, options?: SearchOptions): SearchHit[][];
    refresh(): DatabaseInfo;
    close(): void;
}

export class VectorDB {
    constructor(path: string);
    /** Supply dimensions to create a missing store or verify an existing one. */
    static open(path: string, options?: { dimensions?: number }): VectorDB;
    static openOrCreate: typeof VectorDB.open;
    /** Search the latest committed rows, reusing the cached exact snapshot when current. */
    search(vector: Iterable<number>, options?: SearchOptions): SearchHit[];
    searchBatch(queries: Float32Array | Iterable<Iterable<number>>, options?: SearchOptions): SearchHit[][];
    /** Release the cached reader and writer. Independent read sessions remain open. */
    close(): void;
    readonly path: string;
    /** Validated dimensions and row count without loading vectors. */
    readonly info: DatabaseInfo;
    create(options: { dimensions: number }): void;
    closeWriter(): void;
    addBatch(ids: Iterable<number | bigint>, vectors: Float32Array | Iterable<Iterable<number>>,
             options?: { tags?: Iterable<number> }): void;
    add(id: number | bigint, vector: Iterable<number>, options?: { tag?: number }): void;
    readSession(options?: { ef?: number; reorderGraph?: boolean; filterFallback?: boolean }): ReadSession;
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
    /** Only a new collection uses chunkTokens (default 128). */
    static open(path: string, options?: { chunkTokens?: number }): DocumentCollection;
    static openOrCreate: typeof DocumentCollection.open;
    static create(path: string, options?: { chunkTokens?: number }): DocumentCollection;
    upsert(id: number | bigint, text: string, options?: { tag?: number }): void;
    delete(id: number | bigint): void;
    compact(): CompactionStats;
    setAutoCompaction(minObsoleteBytes: number | bigint): void;
    search(query: string, options?: SearchOptions): DocumentHit[];
    close(): void;
}
