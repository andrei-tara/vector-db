package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.nio.file.Path;
import java.util.*;
import static io.github.andrei_tara.vectordb.Engine.*;

public final class VectorDB {
    public record DatabaseInfo(long dimensions, long records) {}
    public record SearchHit(long id, double squaredDistance) {}

    private final Path path;

    public VectorDB(Path path) { this.path = path.toAbsolutePath(); }
    public Path path() { return path; }

    public void create(int dimensions) {
        if (dimensions <= 0) throw new IllegalArgumentException("dimensions must be positive");
        check(API.vdb_sdk_create(Engine.path(path), dimensions));
    }

    public void add(long id, float[] vector) { add(id, vector, 0); }

    public void add(long id, float[] vector, int tag) {
        if (vector.length == 0) throw new IllegalArgumentException("Empty vector");
        check(API.vdb_sdk_add(Engine.path(path), id, tag, vector, vector.length));
    }

    public ReadSession readSession() { return readSession(0, false); }

    public ReadSession readSession(int ef, boolean reorderGraph) {
        return new ReadSession(path, ef, reorderGraph);
    }

    public static final class ReadSession implements AutoCloseable {
        private Pointer handle;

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
            try (var data = new Memory(16)) {
                check(API.vdb_sdk_info(active(), data));
                return new DatabaseInfo(data.getLong(0), data.getLong(8));
            }
        }

        public synchronized DatabaseInfo refresh() {
            check(API.vdb_sdk_refresh(active()));
            return info();
        }

        public List<SearchHit> search(float[] query) { return search(query, 5); }
        public List<SearchHit> search(float[] query, int k) { return search(query, k, null); }

        public synchronized List<SearchHit> search(float[] query, int k, Integer tag) {
            if (k <= 0) throw new IllegalArgumentException("k must be positive");
            DatabaseInfo snapshot = info();
            if (query.length != snapshot.dimensions()) throw new IllegalArgumentException("Wrong dimensions");
            var written = new LongByReference();
            var hits = new ArrayList<SearchHit>();
            try (var results = new Memory(16L * Math.max(1, Math.min(k, snapshot.records())))) {
                check(API.vdb_sdk_search(active(), query, query.length, k, filter(tag), results, written));
                for (long i = 0; i < written.getValue(); i++) {
                    hits.add(new SearchHit(results.getLong(i * 16), results.getDouble(i * 16 + 8)));
                }
            }
            return hits;
        }

        @Override public synchronized void close() {
            if (handle != null) API.vdb_sdk_close(handle);
            handle = null;
        }
    }
}
