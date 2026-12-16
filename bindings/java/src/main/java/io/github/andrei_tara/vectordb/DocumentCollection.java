package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.nio.file.Path;
import java.util.*;
import static io.github.andrei_tara.vectordb.Engine.*;

public final class DocumentCollection implements AutoCloseable {
    public record DocumentHit(long id, int tag, double squaredDistance, long byteStart,
                              long byteEnd, String passage) {}
    public record CompactionStats(long beforeBytes, long afterBytes) {}

    private Pointer handle;

    public static DocumentCollection create(Path path) { return create(path, 128); }

    public static DocumentCollection create(Path path, int chunkTokens) {
        if (chunkTokens <= 0) throw new IllegalArgumentException("chunkTokens must be positive");
        return new DocumentCollection(path, chunkTokens);
    }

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

    public void upsert(long id, String text) { upsert(id, text, 0); }

    public synchronized void upsert(long id, String text, int tag) {
        check(API.vdb_collection_upsert(active(), id, tag, string(text)));
    }

    public synchronized void delete(long id) { check(API.vdb_collection_delete(active(), id)); }

    public synchronized void setAutoCompaction(long minObsoleteBytes) {
        if (minObsoleteBytes < 0) throw new IllegalArgumentException("Negative threshold");
        check(API.vdb_collection_set_auto_compaction(active(), minObsoleteBytes));
    }

    public synchronized CompactionStats compact() {
        try (var stats = new Memory(16)) {
            check(API.vdb_collection_compact(active(), stats));
            return new CompactionStats(stats.getLong(0), stats.getLong(8));
        }
    }

    public List<DocumentHit> search(String query) { return search(query, 5); }
    public List<DocumentHit> search(String query, int k) { return search(query, k, null); }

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
