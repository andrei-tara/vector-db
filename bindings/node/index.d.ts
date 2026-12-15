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
    add(id: number | bigint, vector: Iterable<number>, options?: { tag?: number }): void;
    readSession(options?: { ef?: number; reorderGraph?: boolean }): ReadSession;
}
