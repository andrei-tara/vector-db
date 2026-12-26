import io.github.andrei_tara.vectordb.DocumentCollection;
import io.github.andrei_tara.vectordb.VectorDB;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

public class FullApi {
    static void documents(Path path) {
        try (var docs = DocumentCollection.open(path, 128)) {
            docs.setAutoCompaction(1024 * 1024);
            docs.upsert(101, "Old backup instructions.", 7);
            docs.upsert(102, "Update your billing address.", 8);
            docs.upsert(101, "Restore the database from a backup.", 7);
            docs.delete(102);
            var stats = docs.compact();
            System.out.println("Bytes reclaimed: " + (stats.beforeBytes() - stats.afterBytes()));
        }

        try (var saved = DocumentCollection.open(path)) {
            var hit = saved.search("restore", 1, 7).get(0);
            System.out.println("Document: " + hit.id() + " " + hit.passage());
            if (hit.id() != 101 || !saved.search("billing", 1, 8).isEmpty()) {
                throw new IllegalStateException("Unexpected document after compaction");
            }
        }
    }

    static void vectors(Path path) {
        float[] query = {1, 3};
        try (var db = VectorDB.open(path, 2)) {
            db.add(1, new float[]{1, 2}, 7);
            db.addBatch(new long[]{2, 3}, new float[][]{{8, 9}, {1, 3}}, new int[]{7, 8});
            db.closeWriter();
        }

        try (var store = VectorDB.open(path)) {
            System.out.println("Closest: " + store.search(query, 1).get(0).id());
            var rows = store.searchBatch(new float[][]{query, {8, 9}}, 1);
            if (rows.get(0).get(0).id() != 3 || rows.get(1).get(0).id() != 2) {
                throw new IllegalStateException("Unexpected batch results");
            }
            try (var reader = store.readSession()) {
                System.out.println("Snapshot: " + reader.info());
                store.add(4, query, 7);
                if (reader.search(query, 1, 7).get(0).id() != 1 ||
                        store.search(query, 1, 7).get(0).id() != 4) {
                    throw new IllegalStateException("Unexpected snapshot visibility");
                }
                System.out.println("After refresh: " + reader.refresh().records());
                var hit = reader.search(query, 1, 7).get(0);
                System.out.println("Exact: " + hit.id() + " " + hit.squaredDistance());
            }
            try (var index = store.readSession(32, true, true)) {
                var hit = index.search(query, 1, 7).get(0);
                System.out.println("HNSW: " + hit.id() + " " + hit.squaredDistance());
            }
        }
    }

    public static void main(String[] args) throws IOException {
        Path folder = Files.createTempDirectory("vector-db-");
        try {
            documents(folder.resolve("help.vdbcol"));
            vectors(folder.resolve("items.vdb"));
        } finally {
            try (var files = Files.list(folder)) {
                for (var file : files.toList()) Files.delete(file);
            }
            Files.delete(folder);
        }
    }
}
