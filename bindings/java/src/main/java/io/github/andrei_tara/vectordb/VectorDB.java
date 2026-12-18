package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.lang.ref.Cleaner;
import java.lang.ref.Reference;
import java.nio.file.Path;
import java.util.*;
import static io.github.andrei_tara.vectordb.Engine.*;

public final class VectorDB {
    public record DatabaseInfo(long dimensions, long records) {}
    public record SearchHit(long id, double squaredDistance) {}

    private static final Cleaner CLEANER = Cleaner.create();
    private final Path path;
    private Pointer writer;
    private Cleaner.Cleanable cleanup;

    public VectorDB(Path path) { this.path = path.toAbsolutePath(); }
    public Path path() { return path; }

    public void create(int dimensions) {
        if (dimensions <= 0) throw new IllegalArgumentException("dimensions must be positive");
        check(API.vdb_sdk_create(Engine.path(path), dimensions));
    }

    public void add(long id, float[] vector) { add(id, vector, 0); }

    public synchronized void add(long id, float[] vector, int tag) {
        if (vector.length == 0) throw new IllegalArgumentException("Empty vector");
        ensureWriter();
        try {
            check(API.vdb_sdk_writer_add(writer, id, tag, vector, vector.length));
        } finally {
            Reference.reachabilityFence(this);
        }
    }

    public void addBatch(long[] ids, float[][] vectors) { addBatch(ids, vectors, null); }

    public synchronized void addBatch(long[] ids, float[][] vectors, int[] tags) {
        if (ids.length == 0 || ids.length != vectors.length || (tags != null && tags.length != ids.length))
            throw new IllegalArgumentException("Expected a nonempty batch and one row per ID");
        int width = vectors[0].length;
        if (width == 0) throw new IllegalArgumentException("Empty vector");
        float[] flat = new float[Math.multiplyExact(width, ids.length)];
        for (int i = 0; i < ids.length; i++) {
            if (vectors[i].length != width) throw new IllegalArgumentException("Inconsistent dimensions");
            System.arraycopy(vectors[i], 0, flat, i * width, width);
        }
        ensureWriter();
        try {
            check(API.vdb_sdk_writer_add_batch(writer, ids, tags, flat, ids.length, width));
        } finally {
            Reference.reachabilityFence(this);
        }
    }

    private void ensureWriter() {
        if (writer == null) {
            var out = new PointerByReference();
            check(API.vdb_sdk_writer_open(Engine.path(path), out));
            Pointer handle = out.getValue();
            cleanup = CLEANER.register(this, () -> API.vdb_sdk_writer_close(handle));
            writer = handle;
        }
    }

    /** Release the ID table early. A later add starts a new writer. */
    public synchronized void closeWriter() {
        if (cleanup != null) cleanup.clean();
        writer = null;
        cleanup = null;
    }

    public ReadSession readSession() { return readSession(0, false); }

    public ReadSession readSession(int ef, boolean reorderGraph) {
        return new ReadSession(path, ef, reorderGraph);
    }

    public static final class ReadSession implements AutoCloseable {
        private static final int HIT_BYTES = 16;
        private final LongByReference written = new LongByReference();
        private Pointer handle;
        private DatabaseInfo snapshot;
        private Memory results;

        private ReadSession(Path path, int ef, boolean reorderGraph) {
            if (ef < 0) throw new IllegalArgumentException("Negative ef");
            var out = new PointerByReference();
            check(API.vdb_sdk_open(Engine.path(path), ef, reorderGraph ? 1 : 0, out));
            handle = out.getValue();
        }

        private Pointer active() {
            if (handle == null) throw new IllegalStateException("Read session is closed");
            return handle;
        }

        public synchronized DatabaseInfo info() {
            Pointer reader = active();
            if (snapshot == null) {
                try (var data = new Memory(16)) {
                    check(API.vdb_sdk_info(reader, data));
                    snapshot = new DatabaseInfo(data.getLong(0), data.getLong(8));
                }
            }
            return snapshot;
        }

        public synchronized DatabaseInfo refresh() {
            check(API.vdb_sdk_refresh(active()));
            snapshot = null;
            return info();
        }

        public List<SearchHit> search(float[] query) { return search(query, 5); }
        public List<SearchHit> search(float[] query, int k) { return search(query, k, null); }

        public synchronized List<SearchHit> search(float[] query, int k, Integer tag) {
            if (k <= 0) throw new IllegalArgumentException("k must be positive");
            DatabaseInfo snapshot = info();
            if (query.length != snapshot.dimensions()) throw new IllegalArgumentException("Wrong dimensions");
            long bytes = HIT_BYTES * Math.max(1L, Math.min(k, snapshot.records()));
            if (results == null || results.size() < bytes) {
                Memory larger = new Memory(bytes);
                if (results != null) results.close();
                results = larger;
            }
            check(API.vdb_sdk_search(handle, query, query.length, k, filter(tag), results, written));
            int count = Math.toIntExact(written.getValue());
            var hits = new ArrayList<SearchHit>(count);
            for (int i = 0; i < count; i++) {
                long offset = (long) i * HIT_BYTES;
                hits.add(new SearchHit(results.getLong(offset), results.getDouble(offset + 8)));
            }
            return hits;
        }

        @Override public synchronized void close() {
            if (handle != null) API.vdb_sdk_close(handle);
            handle = null;
            snapshot = null;
            if (results != null) results.close();
            results = null;
        }
    }
}
