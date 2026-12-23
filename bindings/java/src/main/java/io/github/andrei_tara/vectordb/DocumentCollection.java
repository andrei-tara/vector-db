package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import static io.github.andrei_tara.vectordb.Engine.*;

/** Editable text collection with local Blink-8M embeddings. Close it after use. */
public final class DocumentCollection implements AutoCloseable {
    /**
     * A matching passage and its position in the original document.
     * @param id document identifier
     * @param tag application-defined category
     * @param squaredDistance squared Euclidean distance to the embedded query
     * @param byteStart inclusive UTF-8 byte offset
     * @param byteEnd exclusive UTF-8 byte offset
     * @param passage matching text
     */
    public record DocumentHit(long id, int tag, double squaredDistance, long byteStart,
                              long byteEnd, String passage) {}
    /**
     * Collection file sizes measured during a rewrite.
     * @param beforeBytes original size in bytes
     * @param afterBytes resulting size in bytes
     */
    public record CompactionStats(long beforeBytes, long afterBytes) {}

    private Pointer handle;

    /**
     * Open the existing collection or create one with the default chunk size.
     * @param path collection file
     * @return an open collection
     */
    public static DocumentCollection open(Path path) { return open(path, 128); }

    /** Compatibility alias for {@link #open(Path)}.
     * @param path collection file
     * @return an open collection
     */
    public static DocumentCollection openOrCreate(Path path) { return open(path); }

    /**
     * Open a collection, using the specified passage limit only for a new file.
     * @param path collection file
     * @param chunkTokens positive maximum tokens per new passage
     * @return an open collection
     */
    public static DocumentCollection open(Path path, int chunkTokens) {
        if (chunkTokens <= 0) throw new IllegalArgumentException("chunkTokens must be positive");
        if (!Files.exists(path)) {
            try {
                return create(path, chunkTokens);
            } catch (IllegalStateException error) {
                // Another process may have won the exclusive create.
                if (!Files.exists(path)) throw error;
            }
        }
        return new DocumentCollection(path);
    }

    /**
     * Create a collection with a 128-token passage limit.
     * @param path collection file
     * @return an open collection
     */
    public static DocumentCollection create(Path path) { return create(path, 128); }

    /**
     * Create a collection with a custom passage limit.
     * @param path collection file
     * @param chunkTokens positive maximum tokens per passage
     * @return an open collection
     */
    public static DocumentCollection create(Path path, int chunkTokens) {
        if (chunkTokens <= 0) throw new IllegalArgumentException("chunkTokens must be positive");
        return new DocumentCollection(path, chunkTokens);
    }

    /**
     * Open an existing collection.
     * @param path collection file
     */
    public DocumentCollection(Path path) { this(path, 0); }

    private DocumentCollection(Path path, int chunkTokens) {
        var out = new PointerByReference();
        check(API.vdb_collection_open(path(path), chunkTokens, out));
        handle = out.getValue();
    }

    private Pointer active() {
        if (handle == null) throw new IllegalStateException("Collection is closed");
        return handle;
    }

    /**
     * Insert or replace a document with tag zero.
     * @param id document identifier
     * @param text document text
     */
    public void upsert(long id, String text) { upsert(id, text, 0); }

    /**
     * Embed and store the document, replacing any previous version of its ID.
     * @param id document identifier
     * @param text document text
     * @param tag application-defined category
     */
    public synchronized void upsert(long id, String text, int tag) {
        check(API.vdb_collection_upsert(active(), id, tag, string(text)));
    }

    /**
     * Delete a document by ID.
     * @param id document identifier
     */
    public synchronized void delete(long id) { check(API.vdb_collection_delete(active(), id)); }

    /**
     * Set the minimum reclaimable space for automatic compaction on this handle.
     * @param minObsoleteBytes byte threshold, or zero to disable automatic compaction
     */
    public synchronized void setAutoCompaction(long minObsoleteBytes) {
        if (minObsoleteBytes < 0) throw new IllegalArgumentException("Negative threshold");
        check(API.vdb_collection_set_auto_compaction(active(), minObsoleteBytes));
    }

    /**
     * Reclaim space occupied by obsolete document versions.
     * @return file sizes before and after compaction
     */
    public synchronized CompactionStats compact() {
        try (var stats = new Memory(16)) {
            check(API.vdb_collection_compact(active(), stats));
            return new CompactionStats(stats.getLong(0), stats.getLong(8));
        }
    }

    /**
     * Search for up to five matches.
     * @param query text to embed and search
     * @return nearest matches ordered by increasing squared distance
     */
    public List<DocumentHit> search(String query) { return search(query, 5); }
    /**
     * Search all categories.
     * @param query text to embed and search
     * @param k positive maximum number of hits
     * @return nearest matches ordered by increasing squared distance
     */
    public List<DocumentHit> search(String query, int k) { return search(query, k, null); }

    /**
     * Search for passages with an optional tag filter.
     * @param query text to embed and search
     * @param k positive maximum number of hits
     * @param tag required category, or {@code null} to search all categories
     * @return nearest matches ordered by increasing squared distance
     */
    public synchronized List<DocumentHit> search(String query, int k, Integer tag) {
        if (k <= 0) throw new IllegalArgumentException("k must be positive");
        var out = new PointerByReference();
        var count = new LongByReference();
        check(API.vdb_collection_search(active(), string(query), k, filter(tag), out, count));
        Pointer data = out.getValue();
        try {
            var hits = new ArrayList<DocumentHit>();
            // VdbDocumentResult has four padding bytes after the uint32 tag.
            for (long i = 0; i < count.getValue(); i++) {
                Pointer row = data.share(i * 48);
                hits.add(new DocumentHit(row.getLong(0), row.getInt(8), row.getDouble(16),
                        row.getLong(24), row.getLong(32), row.getPointer(40).getString(0, "UTF-8")));
            }
            return hits;
        } finally {
            API.vdb_collection_results_free(data, count.getValue());
        }
    }

    @Override public synchronized void close() {
        if (handle != null) API.vdb_collection_close(handle);
        handle = null;
    }
}
