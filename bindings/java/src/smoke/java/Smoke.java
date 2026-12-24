import io.github.andrei_tara.vectordb.*;
import java.nio.file.*;
import java.nio.charset.StandardCharsets;

public class Smoke {
    public static void main(String[] args) throws Exception {
        Path dir = Files.createTempDirectory("vector-java-");
        Path path = dir.resolve("café.vdbcol");
        String text = "Restore a café database from backup.";
        try (var docs = DocumentCollection.open(path, 32)) {
            docs.upsert(-1L, "Old text", 7);
            docs.upsert(-1L, text, 7);
            docs.upsert(2, "Reset a password.", 8);
            assert docs.search("restore", 2).size() == 2;
            var hit = docs.search("backup", 1, 7).get(0);
            assert hit.id() == -1L && hit.tag() == 7 && hit.passage().equals(text);
            assert hit.byteStart() == 0 && hit.byteEnd() == text.getBytes(StandardCharsets.UTF_8).length;
            assert docs.search("backup", 1, 9).isEmpty();
            docs.delete(2);
            var stats = docs.compact();
            assert stats.beforeBytes() >= stats.afterBytes();
            docs.setAutoCompaction(1024);
            try {
                docs.upsert(3, "a\0b");
                throw new AssertionError("NUL accepted");
            } catch (IllegalArgumentException expected) {}
        }
        var reopened = DocumentCollection.openOrCreate(path);
        try (reopened) {
            var hits = reopened.search("restore");
            assert hits.size() == 1 && hits.get(0).passage().equals(text);
        }
        reopened.close();
        try {
            reopened.search("closed");
            throw new AssertionError("Closed handle accepted");
        } catch (IllegalStateException expected) {}

        Path direct = dir.resolve("direct.vdb");
        try {
            VectorDB.open(direct);
            throw new AssertionError("Missing dimensions accepted");
        } catch (IllegalArgumentException expected) {}
        assert !Files.exists(direct);
        try (var store = VectorDB.open(direct, 2); var snapshot = store.readSession()) {
            float[][] queries = {{1, 3}, {1, 2}};
            assert store.searchBatch(queries).get(0).isEmpty();
            store.add(1, new float[]{1, 2}, 7);
            assert store.searchBatch(queries, 1, 7).get(0).equals(store.search(queries[0], 1));
            assert store.searchBatch(queries, 1, 8).get(1).isEmpty();
            assert snapshot.searchBatch(queries, 1).get(1).isEmpty();
            assert snapshot.search(new float[]{1, 2}).isEmpty();
            assert store.search(new float[]{1, 3}, 1, 7).get(0).squaredDistance() == 1;
            assert store.search(new float[]{1, 3}, 1, 8).isEmpty();
        }
        try {
            VectorDB.open(direct, 3);
            throw new AssertionError("Dimension mismatch accepted");
        } catch (IllegalArgumentException expected) {}
        try (var store = VectorDB.openOrCreate(direct, 2)) {
            assert store.search(new float[]{1, 2}).get(0).id() == 1;
        }
        try (var store = VectorDB.open(direct)) {
            assert store.info().records() == 1;
            assert store.search(new float[]{1, 2}).get(0).id() == 1;
        }
        var db = new VectorDB(dir.resolve("vectors.vdb"));
        db.create(2);
        float[] query = {1, 2};
        db.add(1, query, 7);
        try (var reader = db.readSession()) {
            assert reader.info().equals(new VectorDB.DatabaseInfo(2, 1));
            var first = reader.search(query, Integer.MAX_VALUE);
            assert first.size() == 1;
            db.add(2, new float[]{1, 4}, 8);
            assert reader.info().records() == 1;
            assert reader.refresh().records() == 2;
            assert reader.search(query).get(1).equals(new VectorDB.SearchHit(2, 4));
            assert reader.search(query, 1, 8).get(0).id() == 2;
            assert reader.search(query, 2, 9).isEmpty();
            assert first.equals(java.util.List.of(new VectorDB.SearchHit(1, 0)));
        }
        try (var store = VectorDB.open(dir.resolve("results.vdb"), 2);
             var reader = store.readSession(34, true)) {
            assert reader.search(query, 10).isEmpty();
            store.add(-1L, query, -1);
            store.add(0, new float[]{2, 3}, 4);
            reader.refresh();
            var saved = reader.search(query, 1);
            assert saved.equals(java.util.List.of(new VectorDB.SearchHit(-1L, 0)));
            assert reader.search(query, Integer.MAX_VALUE).get(1).equals(new VectorDB.SearchHit(0, 2));
            assert reader.search(query, 10, 4).size() == 1;
            assert reader.search(query, 10, 8).isEmpty();
            assert reader.search(query, 10, -1).equals(saved);
            try {
                reader.search(new float[]{Float.NaN, 0});
                throw new AssertionError("Non-finite vector accepted");
            } catch (IllegalStateException expected) {}
            assert reader.search(query, 1).equals(saved);
        }
        var cached = db.readSession(32, true);
        try (cached) {
            assert cached.search(query, 1).get(0).id() == 1;
            assert cached.search(query, 2).size() == 2;
            float[][] rows = {{2, 3}, {4, 5}};
            try {
                db.addBatch(new long[]{3, 3}, rows);
                throw new AssertionError("Duplicate batch ID accepted");
            } catch (IllegalStateException expected) {}
            db.addBatch(new long[]{3, 4}, rows, new int[]{8, 9});
            assert cached.refresh().records() == 4;
            assert cached.searchBatch(rows, 2).get(1).equals(cached.search(rows[1], 2));
            try {
                cached.searchBatch(new float[][]{{1, 2}, {1}});
                throw new AssertionError("Ragged batch accepted");
            } catch (IllegalArgumentException expected) {}
            try {
                db.addBatch(new long[]{5, 6}, new float[]{0, 1}, 2, null);
                throw new AssertionError("Short flat batch accepted");
            } catch (IllegalArgumentException expected) {}
            db.addBatch(new long[]{5, 6}, new float[]{8, 9, 10, 11}, 2, new int[]{4, 5});
            db.addBatch(new long[]{7}, new float[]{0, 0}, 2);
            assert cached.refresh().records() == 7;
            assert cached.search(new float[]{0, 0}, 1, 0).get(0).id() == 7;
            assert cached.search(new float[]{10, 11}, 1, 5).get(0).id() == 6;
            assert cached.search(rows[1], 1, 9).get(0).id() == 4;
        }
        cached.close();
        db.closeWriter();
        db.closeWriter();
        try {
            db.add(2, query);
            throw new AssertionError("Duplicate ID accepted");
        } catch (IllegalStateException expected) {}
        db.closeWriter();
        try {
            cached.search(query);
            throw new AssertionError("Closed reader accepted");
        } catch (IllegalStateException expected) {}
        try (var files = Files.list(dir)) {
            for (var file : files.toList()) Files.delete(file);
        }
        Files.delete(dir);
        System.out.println("Vector and document checks passed");
    }
}
