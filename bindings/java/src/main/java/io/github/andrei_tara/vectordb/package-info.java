/**
 * Embedded document and vector search for Java 17 and later.
 * Use {@link io.github.andrei_tara.vectordb.DocumentCollection} for text with
 * bundled offline embeddings, or {@link io.github.andrei_tara.vectordb.VectorDB}
 * for fixed-dimensional vectors. Store collections and vectors in separate files.
 *
 * <p>Declare the Maven dependency {@code io.github.andrei-tara:vector-db}.
 * Maven and Gradle supply JNA at runtime. Allow native libraries to load from
 * the temporary directory. Close stores, collections and read sessions with
 * try-with-resources.</p>
 *
 * <pre>{@code
 * var path = java.nio.file.Path.of("help.vdbcol");
 * try (var docs = DocumentCollection.openOrCreate(path)) {
 *     docs.upsert(101L, "Restore the database from a scheduled backup.", 7);
 *     System.out.println(docs.search("restore", 1, 7).get(0).passage());
 * }
 * }</pre>
 *
 * <p>For precomputed vectors, insert each ID once. This example needs a fresh
 * file. On subsequent runs, omit the call to {@code add}.</p>
 *
 * <pre>{@code
 * var vectors = java.nio.file.Path.of("items.vdb");
 * try (var db = VectorDB.openOrCreate(vectors, 2)) {
 *     db.add(1L, new float[]{1, 2}, 7);
 *     var hit = db.search(new float[]{1, 3}, 1, 7).get(0);
 *     System.out.println(hit.id() + " " + hit.squaredDistance());
 * }
 * }</pre>
 *
 * <p>Direct searches load a fresh exact snapshot. For repeated searches,
 * reuse a {@link io.github.andrei_tara.vectordb.VectorDB.ReadSession} and
 * call {@code refresh()} after writes. A positive search breadth selects HNSW.</p>
 *
 * <p>Open <a href="doc-files/FullApi.java">FullApi.java</a> for a complete
 * program covering updates, compaction, batch writes and filtered search.
 * Run its main method in a project with the Maven dependency above.</p>
 */
package io.github.andrei_tara.vectordb;
