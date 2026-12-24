package io.github.andrei_tara.vectordb;

import com.sun.jna.*;
import com.sun.jna.ptr.*;
import java.io.*;
import java.lang.reflect.Proxy;
import java.nio.file.Path;
import java.util.Map;

// All supported ABIs use 64-bit size_t and pointers, including Windows.
interface Engine extends Library {
    Engine API = load();

    private static Engine load() {
        if (Native.POINTER_SIZE != 8 || Native.SIZE_T_SIZE != 8)
            throw new UnsatisfiedLinkError("Vector DB requires a 64-bit JVM");
        String resource;
        if (Platform.isMac() && (Platform.isIntel() || Platform.isARM()))
            resource = "macos-universal/libvector_db.1.dylib";
        else if (Platform.isWindows() && Platform.isIntel())
            resource = "windows-x64/vector_db.dll";
        else if (Platform.isLinux() && (Platform.isIntel() || Platform.isARM()))
            resource = (Platform.isARM() ? "linux-arm64-gnu" : "linux-x64-gnu") + "/libvector_db.so.1";
        else throw new UnsatisfiedLinkError("Unsupported platform: " + Platform.RESOURCE_PREFIX);
        try {
            File file = Native.extractFromResourcePath("/native/" + resource, Engine.class.getClassLoader());
            Engine api = Native.load(file.getAbsolutePath(), Engine.class, Map.of(OPTION_STRING_ENCODING, "UTF-8"));
            if (api.vdb_sdk_abi_version() != 1) throw new UnsatisfiedLinkError("Incompatible Vector DB ABI");
            // Bind the hot call directly to the same loaded SDK that owns the reader.
            var handler = (Library.Handler) Proxy.getInvocationHandler(api);
            Native.register(Search.class, handler.getNativeLibrary());
            return api;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    static String string(String value) {
        if (value.indexOf(0) >= 0) throw new IllegalArgumentException("Embedded NUL");
        return value;
    }

    static String path(Path path) { return string(path.toAbsolutePath().toString()); }

    static final class AlreadyExists extends IllegalStateException {
        private static final long serialVersionUID = 1L;
        AlreadyExists() { super("Database already exists (9)"); }
    }

    static void check(int status) {
        if (status == 9) throw new AlreadyExists();
        if (status != 0) throw new IllegalStateException(API.vdb_sdk_status_message(status) + " (" + status + ")");
    }

    static IntByReference filter(Integer tag) { return tag == null ? null : new IntByReference(tag); }

    int vdb_sdk_abi_version();
    String vdb_sdk_status_message(int status);
    int vdb_sdk_create(String path, long dimensions);
    int vdb_sdk_writer_open(String path, PointerByReference out);
    int vdb_sdk_writer_add(Pointer writer, long id, int tag, float[] vector, long dimensions);
    int vdb_sdk_writer_add_batch(Pointer writer, long[] ids, int[] tags, float[] vectors,
                                 long count, long dimensions);
    void vdb_sdk_writer_close(Pointer writer);
    int vdb_sdk_open(String path, long ef, int reorder, PointerByReference out);
    int vdb_sdk_inspect(String path, Pointer info);
    int vdb_sdk_search_batch(Pointer reader, float[] queries, long count, long width, long k,
                             IntByReference tag, Pointer results, long[] written);
    int vdb_sdk_info(Pointer reader, Pointer info);
    int vdb_sdk_refresh(Pointer reader);
    final class Search {
        private Search() {}
        static native int vdb_sdk_search(Pointer reader, float[] query, long dimensions, long k,
                                         int[] tag, Pointer results, long[] written);
    }
    void vdb_sdk_close(Pointer reader);
    int vdb_collection_open(String path, long chunkTokens, PointerByReference out);
    int vdb_collection_upsert(Pointer collection, long id, int tag, String text);
    int vdb_collection_delete(Pointer collection, long id);
    int vdb_collection_compact(Pointer collection, Pointer stats);
    int vdb_collection_set_auto_compaction(Pointer collection, long bytes);
    int vdb_collection_search(Pointer collection, String query, long k, IntByReference tag,
                              PointerByReference results, LongByReference count);
    void vdb_collection_results_free(Pointer results, long count);
    void vdb_collection_close(Pointer collection);
}
