package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.lang.ref.Cleaner;
import java.lang.ref.Reference;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import static io.github.andrei_tara.vectordb.Engine.*;

/** File-backed store for fixed-dimensional float vectors. Search directly or reuse a read session. */
public final class VectorDB implements AutoCloseable {
    /**
     * Snapshot statistics.
     * @param dimensions coordinates per vector
     * @param records number of vectors
     */
    public record DatabaseInfo(long dimensions, long records) {}
    /**
     * A nearest neighbor.
     * @param id vector identifier
     * @param squaredDistance squared Euclidean distance to the query
     */
    public record SearchHit(long id, double squaredDistance) {}

    private static final Cleaner CLEANER = Cleaner.create();
    private final Path path;
    private Pointer writer;
    private ReadSession direct;
    private Cleaner.Cleanable directCleanup;
    private Cleaner.Cleanable cleanup;

    /**
     * Select the file to create or open.
     * @param path database path
     */
    public VectorDB(Path path) { this.path = path.toAbsolutePath(); }

    /** Open an existing store using its saved dimensions.
     * @param path database file
     * @return a validated store
     */
    public static VectorDB open(Path path) {
        if (!Files.exists(path)) {
            throw new IllegalArgumentException("dimensions are required to create a vector store");
        }
        var db = new VectorDB(path);
        db.info();
        return db;
    }

    /** Compatibility alias for {@link #open(Path, int)}.
     * @param path database file
     * @param dimensions coordinates per vector
     * @return a validated store
     */
    public static VectorDB openOrCreate(Path path, int dimensions) {
        return open(path, dimensions);
    }

    /**
     * Create a vector store or validate an existing store and its dimensions.
     * @param path database file
     * @param dimensions coordinates per vector
     * @return a store ready for reads and writes
     */
    public static VectorDB open(Path path, int dimensions) {
        if (dimensions <= 0) throw new IllegalArgumentException("dimensions must be positive");
        var db = new VectorDB(path);
        if (!Files.exists(db.path)) {
            try {
                db.create(dimensions);
                return db;
            } catch (Engine.AlreadyExists collision) {
                // Another creator published first. Validate its file below.
            }
        }
        long actual = db.info().dimensions();
        if (actual != dimensions) {
            throw new IllegalArgumentException("Store has " + actual + " dimensions, requested " + dimensions);
        }
        return db;
    }

    /** @return validated dimensions and row count without loading vectors */
    public DatabaseInfo info() {
        try (var data = new Memory(16)) {
            check(API.vdb_sdk_inspect(Engine.path(path), data));
            return new DatabaseInfo(data.getLong(0), data.getLong(8));
        }
    }

    /** @return absolute database path */
    public Path path() { return path; }

    /**
     * Create an empty vector database.
     * @param dimensions positive number of coordinates per vector
     */
    public void create(int dimensions) {
        if (dimensions <= 0) throw new IllegalArgumentException("dimensions must be positive");
        check(API.vdb_sdk_create(Engine.path(path), dimensions));
    }

    /**
     * Append a vector with tag zero.
     * @param id unique vector identifier
     * @param vector coordinates matching the database dimension
     */
    public void add(long id, float[] vector) { add(id, vector, 0); }

    /**
     * Append a tagged vector.
     * @param id unique vector identifier
     * @param vector coordinates matching the database dimension
     * @param tag application-defined category
     */
    public synchronized void add(long id, float[] vector, int tag) {
        if (vector.length == 0) throw new IllegalArgumentException("Empty vector");
        ensureWriter();
        try {
            check(API.vdb_sdk_writer_add(writer, id, tag, vector, vector.length));
        } finally {
            Reference.reachabilityFence(this);
        }
    }

    /**
     * Append a group of vectors with tag zero using one sync.
     * @param ids nonempty array of unique identifiers
     * @param vectors one row per identifier
     */
    public void addBatch(long[] ids, float[][] vectors) { addBatch(ids, vectors, null); }

    /**
     * Append a group with one sync. An I/O failure may leave a complete prefix.
     * @param ids nonempty array of unique identifiers
     * @param vectors one row per identifier
     * @param tags one category per row, or {@code null} for zero tags
     */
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
        addBatch(ids, flat, width, tags);
    }

    /**
     * Append a row-major batch with tag zero.
     * @param ids one unique identifier per row
     * @param flat row-major floating point components
     * @param width components per vector
     */
    public void addBatch(long[] ids, float[] flat, int width) {
        addBatch(ids, flat, width, null);
    }

    /**
     * Sync one batch without allocating an intermediate array of rows.
     * Keep the input arrays unchanged until this method returns.
     * @param ids one unique identifier per row
     * @param flat row-major floating point components
     * @param width components per vector
     * @param tags one tag per row, or null for zero tags
     */
    public synchronized void addBatch(long[] ids, float[] flat, int width, int[] tags) {
        if (ids.length == 0 || width <= 0 || (long) width * ids.length != flat.length ||
                (tags != null && tags.length != ids.length))
            throw new IllegalArgumentException("Expected one vector per ID and a positive width");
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

    /** Release cached handles. Independent read sessions remain open. */
    @Override public synchronized void close() {
        closeWriter();
        if (directCleanup != null) directCleanup.clean();
        directCleanup = null;
        direct = null;
    }

    private ReadSession current() {
        if (direct == null) {
            direct = readSession();
            directCleanup = CLEANER.register(this, direct::close);
        } else {
            direct.refresh();
        }
        return direct;
    }

    /**
     * Search a fresh exact snapshot for up to five neighbors.
     * @param query coordinates matching the database dimension
     * @return nearest matches
     */
    public List<SearchHit> search(float[] query) { return search(query, 5); }

    /**
     * Search a fresh exact snapshot.
     * @param query coordinates matching the database dimension
     * @param k maximum number of matches
     * @return nearest matches
     */
    public List<SearchHit> search(float[] query, int k) { return search(query, k, null); }

    /**
     * Search current committed rows. Use {@link #readSession()} for a pinned snapshot.
     * @param query coordinates matching the database dimension
     * @param k maximum number of matches
     * @param tag required tag or null for all tags
     * @return nearest matches ordered by increasing squared distance
     */
    public synchronized List<SearchHit> search(float[] query, int k, Integer tag) {
        try { return current().search(query, k, tag); }
        finally { Reference.reachabilityFence(this); }
    }

    /** Search one fresh exact snapshot.
     * @param queries one vector per row
     * @return up to five matches per row
     */
    public List<List<SearchHit>> searchBatch(float[][] queries) { return searchBatch(queries, 5, null); }

    /** Search all tags.
     * @param queries one vector per row
     * @param k maximum hits per row
     * @return ordered hits per query
     */
    public List<List<SearchHit>> searchBatch(float[][] queries, int k) { return searchBatch(queries, k, null); }

    /** Search one fresh exact snapshot.
     * @param queries one vector per row
     * @param k maximum hits per row
     * @param tag optional tag shared by all queries
     * @return ordered hits per query
     */
    public synchronized List<List<SearchHit>> searchBatch(float[][] queries, int k, Integer tag) {
        try { return current().searchBatch(queries, k, tag); }
        finally { Reference.reachabilityFence(this); }
    }

    /** Release the ID table early. A later add starts a new writer. */
    public synchronized void closeWriter() {
        if (cleanup != null) cleanup.clean();
        writer = null;
        cleanup = null;
    }

    /**
     * Open an exact-search snapshot.
     * @return a snapshot to close after use
     */
    public ReadSession readSession() { return readSession(0, false); }

    /**
     * Open a snapshot for repeated searches.
     * @param ef zero for exact search or positive for HNSW search breadth
     * @param reorderGraph whether to reorder the HNSW graph for locality
     * @return a snapshot to close after use
     */
    public ReadSession readSession(int ef, boolean reorderGraph) {
        return readSession(ef, reorderGraph, false);
    }

    /**
     * Open an approximate reader with optional exact fallback for rare tags.
     * @param ef positive HNSW search breadth
     * @param reorderGraph whether to reorder for locality
     * @param filterFallback scan the snapshot if fewer than k eligible hits were retained
     * @return a snapshot to close after use
     */
    public ReadSession readSession(int ef, boolean reorderGraph, boolean filterFallback) {
        return new ReadSession(path, ef, reorderGraph, filterFallback);
    }

    /** Read a stable snapshot. Call {@link #refresh()} to see subsequent writes. */
    public static final class ReadSession implements AutoCloseable {
        private static final int HIT_BYTES = 16;
        private final long[] written = new long[1];
        private ByteBuffer view;
        private Pointer handle;
        private DatabaseInfo snapshot;
        private Memory results;

        private ReadSession(Path path, int ef, boolean reorderGraph, boolean filterFallback) {
            if (ef < 0) throw new IllegalArgumentException("Negative ef");
            var out = new PointerByReference();
            check(API.vdb_sdk_open(Engine.path(path), ef, (reorderGraph ? 1 : 0) | (filterFallback ? 2 : 0), out));
            handle = out.getValue();
        }

        private Pointer active() {
            if (handle == null) throw new IllegalStateException("Read session is closed");
            return handle;
        }

        /** @return current snapshot dimensions and row count */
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

        /**
         * Reload the snapshot after writes.
         * @return updated snapshot statistics
         */
        public synchronized DatabaseInfo refresh() {
            check(API.vdb_sdk_refresh(active()));
            snapshot = null;
            return info();
        }

        /**
         * Search for up to five neighbors.
         * @param query coordinates matching the snapshot dimension
         * @return nearest matches ordered by increasing squared distance
         */
        public List<SearchHit> search(float[] query) { return search(query, 5); }
        /**
         * Search all categories.
         * @param query coordinates matching the snapshot dimension
         * @param k positive maximum number of hits
         * @return nearest matches ordered by increasing squared distance
         */
        public List<SearchHit> search(float[] query, int k) { return search(query, k, null); }

        /**
         * Search the snapshot with an optional tag filter.
         * @param query coordinates matching the snapshot dimension
         * @param k positive maximum number of hits
         * @param tag required category, or {@code null} to search all categories
         * @return nearest matches ordered by increasing squared distance
         */
        public synchronized List<SearchHit> search(float[] query, int k, Integer tag) {
            if (k <= 0) throw new IllegalArgumentException("k must be positive");
            DatabaseInfo snapshot = info();
            if (query.length != snapshot.dimensions()) throw new IllegalArgumentException("Wrong dimensions");
            long bytes = HIT_BYTES * Math.max(1L, Math.min(k, snapshot.records()));
            if (results == null || results.size() < bytes) {
                Memory larger = new Memory(bytes);
                // A direct view avoids a JNA call for each result field. Memory
                // also supports large buffers beyond ByteBuffer's int limit.
                ByteBuffer next = bytes <= Integer.MAX_VALUE
                        ? larger.getByteBuffer(0, bytes).order(ByteOrder.nativeOrder()) : null;
                if (results != null) results.close();
                results = larger;
                view = next;
            }
            check(Search.vdb_sdk_search(handle, query, query.length, k,
                                        tag == null ? null : new int[]{tag}, results, written));
            int count = Math.toIntExact(written[0]);
            var hits = new ArrayList<SearchHit>(count);
            for (int i = 0; i < count; i++) {
                if (view != null) {
                    int offset = i * HIT_BYTES;
                    hits.add(new SearchHit(view.getLong(offset), view.getDouble(offset + 8)));
                } else {
                    long offset = (long) i * HIT_BYTES;
                    hits.add(new SearchHit(results.getLong(offset), results.getDouble(offset + 8)));
                }
            }
            return hits;
        }

        /** Search the current snapshot.
         * @param queries one vector per row
         * @return up to five matches per row
         */
        public List<List<SearchHit>> searchBatch(float[][] queries) { return searchBatch(queries, 5, null); }

        /** Search all tags.
         * @param queries one vector per row
         * @param k maximum hits per row
         * @return ordered hits per query
         */
        public List<List<SearchHit>> searchBatch(float[][] queries, int k) { return searchBatch(queries, k, null); }

        /** Search one snapshot with one native call.
         * @param queries one vector per row
         * @param k maximum hits per row
         * @param tag optional tag shared by all queries
         * @return ordered hits per query
         */
        public synchronized List<List<SearchHit>> searchBatch(float[][] queries, int k, Integer tag) {
            if (k <= 0) throw new IllegalArgumentException("k must be positive");
            DatabaseInfo state = info();
            if (queries.length == 0) return List.of();
            int width = Math.toIntExact(state.dimensions());
            float[] flat = new float[Math.multiplyExact(width, queries.length)];
            for (int i = 0; i < queries.length; i++) {
                if (queries[i].length != width) throw new IllegalArgumentException("Wrong dimensions");
                System.arraycopy(queries[i], 0, flat, i * width, width);
            }
            int stride = (int)Math.max(1L, Math.min(k, state.records()));
            long[] counts = new long[queries.length];
            var rows = new ArrayList<List<SearchHit>>(queries.length);
            try (var buffer = new Memory(Math.multiplyExact((long)stride * HIT_BYTES, queries.length))) {
                check(API.vdb_sdk_search_batch(handle, flat, queries.length, width, stride,
                                               filter(tag), buffer, counts));
                for (int i = 0; i < counts.length; i++) {
                    var row = new ArrayList<SearchHit>(Math.toIntExact(counts[i]));
                    for (int j = 0; j < counts[i]; j++) {
                        long offset = ((long)i * stride + j) * HIT_BYTES;
                        row.add(new SearchHit(buffer.getLong(offset), buffer.getDouble(offset + 8)));
                    }
                    rows.add(row);
                }
            }
            return rows;
        }

        @Override public synchronized void close() {
            if (handle != null) API.vdb_sdk_close(handle);
            handle = null;
            snapshot = null;
            if (results != null) results.close();
            view = null;
            results = null;
        }
    }
}
