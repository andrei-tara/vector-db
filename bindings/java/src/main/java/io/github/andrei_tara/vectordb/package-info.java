/**
 * Embedded document and vector search for Java 17 and later.
 * Use {@link io.github.andrei_tara.vectordb.DocumentCollection} for text with
 * bundled offline embeddings, or {@link io.github.andrei_tara.vectordb.VectorDB}
 * for fixed-dimensional vectors. Store collections and vectors in separate files.
 *
 * <p>Declare the Maven dependency {@code io.github.andrei-tara:vector-db}.
 * Maven and Gradle supply JNA at runtime. Allow native libraries to load from
 * the temporary directory. Close open collections and read sessions with
 * try-with-resources.</p>
 *
 * <pre>{@code
 * var path = java.nio.file.Path.of("help.vdbcol");
 * try (var docs = java.nio.file.Files.exists(path)
 *         ? new DocumentCollection(path) : DocumentCollection.create(path)) {
 *     docs.upsert(101L, "Restore the database from a scheduled backup.", 7);
 *     System.out.println(docs.search("restore", 1, 7).get(0).passage());
 * }
 * }</pre>
 *
 * <p>Use a fresh path for creation. Reopen an existing collection with
 * {@code new DocumentCollection(path)}.</p>
 */
package io.github.andrei_tara.vectordb;
