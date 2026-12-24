#include <node_api.h>
#include "vector_db.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    VdbReader *reader;
} ReaderHandle;

static const napi_type_tag reader_tag = {UINT64_C(0x7802fa212ee578a5), UINT64_C(0x32707072d7e3d622)};

static napi_value error(napi_env env, const char *message)
{
    napi_throw_error(env, NULL, message);
    return NULL;
}

static napi_value status_error(napi_env env, VdbStatus status)
{
    char code[24];
    (void)snprintf(code, sizeof(code), "VDB_%d", (int)status);
    napi_throw_error(env, code, vdb_sdk_status_message(status));
    return NULL;
}

static bool arguments(napi_env env, napi_callback_info info, size_t length, napi_value *values)
{
    size_t actual = length;
    return napi_get_cb_info(env, info, &actual, values, NULL, NULL) == napi_ok && actual == length;
}

static bool size_value(napi_env env, napi_value value, size_t *number)
{
    double result;
    if (napi_get_value_double(env, value, &result) != napi_ok || !isfinite(result) ||
        result < 0 || result > 9007199254740991.0 || result > (double)SIZE_MAX || floor(result) != result) {
        return false;
    }
    *number = (size_t)result;
    return true;
}

static char *string_value(napi_env env, napi_value value)
{
    size_t length;
    if (napi_get_value_string_utf8(env, value, NULL, 0, &length) != napi_ok || length == SIZE_MAX) {
        return NULL;
    }
    char *path = malloc(length + 1);
    if (path == NULL) {
        return NULL;
    }
    if (napi_get_value_string_utf8(env, value, path, length + 1, NULL) != napi_ok ||
        memchr(path, '\0', length) != NULL) {
        free(path);
        return NULL;
    }
    return path;
}

static bool vector_value(napi_env env, napi_value value, const float **vector, size_t *dimensions)
{
    napi_typedarray_type type;
    void *data;
    if (napi_get_typedarray_info(env, value, &type, dimensions, &data, NULL, NULL) != napi_ok ||
        type != napi_float32_array) {
        return false;
    }
    *vector = data;
    return true;
}

static void finalize_reader(napi_env env, void *data, void *hint)
{
    (void)env;
    (void)hint;
    ReaderHandle *handle = data;
    vdb_sdk_close(handle->reader);
    free(handle);
}

static ReaderHandle *unwrap_reader(napi_env env, napi_value value)
{
    bool matches;
    void *data;
    if (napi_check_object_type_tag(env, value, &reader_tag, &matches) != napi_ok || !matches ||
        napi_unwrap(env, value, &data) != napi_ok) {
        return NULL;
    }
    return data;
}

static napi_value undefined(napi_env env)
{
    napi_value value;
    return napi_get_undefined(env, &value) == napi_ok ? value : NULL;
}

static napi_value create(napi_env env, napi_callback_info info)
{
    napi_value args[2];
    size_t dimensions;
    if (!arguments(env, info, 2, args) || !size_value(env, args[1], &dimensions)) {
        return error(env, "Expected a path and dimensions");
    }
    char *path = string_value(env, args[0]);
    if (path == NULL) {
        return error(env, "Expected a valid database path");
    }
    VdbStatus status = vdb_sdk_create(path, dimensions);
    free(path);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static const napi_type_tag writer_tag = {UINT64_C(0x06f613ba45b78323), UINT64_C(0x035a710cea4649da)};

static void finalize_writer(napi_env env, void *data, void *hint)
{
    (void)env;
    (void)hint;
    vdb_sdk_writer_close(data);
}

static napi_value open_writer(napi_env env, napi_callback_info info)
{
    napi_value args[1], value;
    if (!arguments(env, info, 1, args) || napi_create_object(env, &value) != napi_ok ||
        napi_type_tag_object(env, value, &writer_tag) != napi_ok) {
        return error(env, "Could not create a writer");
    }
    char *path = string_value(env, args[0]);
    if (!path) return error(env, "Expected a valid database path");
    VdbWriter *writer;
    VdbStatus status = vdb_sdk_writer_open(path, &writer);
    free(path);
    if (status != VDB_OK) return status_error(env, status);
    if (napi_wrap(env, value, writer, finalize_writer, NULL, NULL) != napi_ok) {
        vdb_sdk_writer_close(writer);
        return error(env, "Could not wrap writer");
    }
    return value;
}

static napi_value close_writer(napi_env env, napi_callback_info info)
{
    napi_value args[1];
    bool matches;
    void *writer;
    if (!arguments(env, info, 1, args) ||
        napi_check_object_type_tag(env, args[0], &writer_tag, &matches) != napi_ok || !matches ||
        napi_remove_wrap(env, args[0], &writer) != napi_ok) {
        return error(env, "Expected an open writer");
    }
    vdb_sdk_writer_close(writer);
    return undefined(env);
}

static napi_value add(napi_env env, napi_callback_info info)
{
    napi_value args[4];
    uint64_t id;
    bool lossless;
    size_t tag, dimensions;
    const float *vector;
    if (!arguments(env, info, 4, args) ||
        napi_get_value_bigint_uint64(env, args[1], &id, &lossless) != napi_ok || !lossless ||
        !size_value(env, args[2], &tag) || tag > UINT32_MAX ||
        !vector_value(env, args[3], &vector, &dimensions)) {
        return error(env, "Expected a writer, uint64 ID, uint32 tag, and Float32Array");
    }
    bool matches;
    void *writer;
    if (napi_check_object_type_tag(env, args[0], &writer_tag, &matches) != napi_ok || !matches ||
        napi_unwrap(env, args[0], &writer) != napi_ok) {
        return error(env, "Expected a writer");
    }
    VdbStatus status = vdb_sdk_writer_add(writer, id, (uint32_t)tag, vector, dimensions);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static napi_value add_batch(napi_env env, napi_callback_info info)
{
    napi_value args[4];
    void *writer, *ids, *tags;
    bool matches;
    size_t count, labels, length;
    napi_typedarray_type key_type, tag_type;
    const float *vectors;
    if (!arguments(env, info, 4, args) ||
        napi_check_object_type_tag(env, args[0], &writer_tag, &matches) != napi_ok || !matches ||
        napi_unwrap(env, args[0], &writer) != napi_ok ||
        napi_get_typedarray_info(env, args[1], &key_type, &count, &ids, NULL, NULL) != napi_ok ||
        key_type != napi_biguint64_array || !count ||
        napi_get_typedarray_info(env, args[2], &tag_type, &labels, &tags, NULL, NULL) != napi_ok ||
        tag_type != napi_uint32_array || labels != count ||
        !vector_value(env, args[3], &vectors, &length) || length % count != 0) {
        return error(env, "Expected writer, uint64 IDs, uint32 tags and flat float32 vectors");
    }
    VdbStatus status = vdb_sdk_writer_add_batch(writer, ids, tags, vectors, count, length / count);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static napi_value open_reader(napi_env env, napi_callback_info info)
{
    napi_value args[4], value;
    size_t ef;
    size_t argc = 4;
    bool reorder, fallback = false;
    if (napi_get_cb_info(env, info, &argc, args, NULL, NULL) != napi_ok ||
        argc < 3 || !size_value(env, args[1], &ef) ||
        napi_get_value_bool(env, args[2], &reorder) != napi_ok ||
        (argc == 4 && napi_get_value_bool(env, args[3], &fallback) != napi_ok)) {
        return error(env, "Expected a path, ef and boolean reader flags");
    }
    if (napi_create_object(env, &value) != napi_ok ||
        napi_type_tag_object(env, value, &reader_tag) != napi_ok) {
        return error(env, "Could not create a read session");
    }
    char *path = string_value(env, args[0]);
    if (path == NULL) {
        return error(env, "Expected a valid database path");
    }
    ReaderHandle *handle = malloc(sizeof(*handle));
    if (handle == NULL) {
        free(path);
        return status_error(env, VDB_ALLOCATION_FAILED);
    }
    VdbStatus status = vdb_sdk_open(path, ef, (reorder ? VDB_REORDER_GRAPH : 0) |
                                    (fallback ? VDB_FILTER_FALLBACK : 0), &handle->reader);
    free(path);
    if (status != VDB_OK) {
        free(handle);
        return status_error(env, status);
    }
    if (napi_wrap(env, value, handle, finalize_reader, NULL, NULL) != napi_ok) {
        finalize_reader(env, handle, NULL);
        return error(env, "Could not attach the read session");
    }
    return value;
}

static ReaderHandle *reader_argument(napi_env env, napi_callback_info info)
{
    napi_value value;
    return arguments(env, info, 1, &value) ? unwrap_reader(env, value) : NULL;
}

static napi_value close_reader(napi_env env, napi_callback_info info)
{
    ReaderHandle *handle = reader_argument(env, info);
    if (handle == NULL) {
        return error(env, "Expected a read session");
    }
    vdb_sdk_close(handle->reader);
    handle->reader = NULL;
    return undefined(env);
}

static napi_value encode_info(napi_env env, VdbInfo state)
{
    napi_value value, dimensions, records;
    if (napi_create_object(env, &value) != napi_ok ||
        napi_create_double(env, (double)state.dimensions, &dimensions) != napi_ok ||
        napi_create_double(env, (double)state.records, &records) != napi_ok ||
        napi_set_named_property(env, value, "dimensions", dimensions) != napi_ok ||
        napi_set_named_property(env, value, "records", records) != napi_ok) {
        return error(env, "Could not create snapshot information");
    }
    return value;
}

static napi_value reader_info(napi_env env, ReaderHandle *handle)
{
    VdbInfo state;
    VdbStatus status = vdb_sdk_info(handle->reader, &state);
    return status == VDB_OK ? encode_info(env, state) : status_error(env, status);
}

static napi_value inspect_store(napi_env env, napi_callback_info info)
{
    napi_value arg;
    char *path = arguments(env, info, 1, &arg) ? string_value(env, arg) : NULL;
    if (!path) return error(env, "Expected a path");
    VdbInfo state;
    VdbStatus status = vdb_sdk_inspect(path, &state);
    free(path);
    return status == VDB_OK ? encode_info(env, state) : status_error(env, status);
}

static napi_value get_info(napi_env env, napi_callback_info info)
{
    ReaderHandle *handle = reader_argument(env, info);
    return handle == NULL || handle->reader == NULL ? error(env, "The read session is closed") : reader_info(env, handle);
}

static napi_value refresh(napi_env env, napi_callback_info info)
{
    ReaderHandle *handle = reader_argument(env, info);
    if (handle == NULL || handle->reader == NULL) {
        return error(env, "The read session is closed");
    }
    VdbStatus status = vdb_sdk_refresh(handle->reader);
    return status == VDB_OK ? reader_info(env, handle) : status_error(env, status);
}

static napi_value encode_results(napi_env env, const VdbResult *results, size_t count)
{
    napi_value array;
    if (napi_create_array_with_length(env, count, &array) != napi_ok) {
        return error(env, "Could not create the result array");
    }
    for (size_t i = 0; i < count; ++i) {
        napi_value hit, id, distance;
        if (napi_create_object(env, &hit) != napi_ok ||
            napi_create_bigint_uint64(env, results[i].id, &id) != napi_ok ||
            napi_create_double(env, results[i].squared_distance, &distance) != napi_ok ||
            napi_set_named_property(env, hit, "id", id) != napi_ok ||
            napi_set_named_property(env, hit, "squaredDistance", distance) != napi_ok ||
            napi_set_element(env, array, (uint32_t)i, hit) != napi_ok) {
            return error(env, "Could not encode a search hit");
        }
    }
    return array;
}

static napi_value search_batch(napi_env env, napi_callback_info info)
{
    napi_value args[5], output;
    napi_valuetype type;
    const float *data;
    size_t n, length, k, value = 0;
    if (!arguments(env, info, 5, args) || !size_value(env, args[2], &n) || !n || n > UINT32_MAX ||
        !size_value(env, args[3], &k) || !k || napi_typeof(env, args[4], &type) != napi_ok ||
        (type != napi_null && (!size_value(env, args[4], &value) || value > UINT32_MAX)) ||
        !vector_value(env, args[1], &data, &length) || !length || length % n)
        return error(env, "Expected a matrix of queries, positive k and optional tag");
    ReaderHandle *handle = unwrap_reader(env, args[0]);
    if (!handle || !handle->reader) return error(env, "The read session is closed");
    VdbInfo state;
    VdbStatus rc = vdb_sdk_info(handle->reader, &state);
    if (rc != VDB_OK) return status_error(env, rc);
    if (length / n != state.dimensions) return error(env, "Wrong dimensions");
    if (k > state.records) k = state.records ? state.records : 1;
    if (n > SIZE_MAX / sizeof(VdbResult) / k) return status_error(env, VDB_ALLOCATION_FAILED);
    VdbResult *hits = malloc(n * k * sizeof(*hits));
    size_t *counts = malloc(n * sizeof(*counts));
    uint32_t tag = (uint32_t)value;
    rc = hits && counts ? vdb_sdk_search_batch(handle->reader, data, n, state.dimensions,
        k, type == napi_null ? NULL : &tag, hits, counts) : VDB_ALLOCATION_FAILED;
    if (rc != VDB_OK) output = status_error(env, rc);
    else if (napi_create_array_with_length(env, n, &output) != napi_ok)
        output = error(env, "Cannot allocate batch results");
    else for (size_t i = 0; i < n; ++i) {
        napi_value row = encode_results(env, hits + i * k, counts[i]);
        if (!row || napi_set_element(env, output, (uint32_t)i, row) != napi_ok) {
            output = error(env, "Cannot encode batch results");
            break;
        }
    }
    free(counts);
    free(hits);
    return output;
}

static napi_value search_impl(napi_env env, napi_callback_info info, bool into_buffer)
{
    napi_value args[5];
    size_t dimensions, k;
    const float *vector;
    napi_valuetype type;
    if (!arguments(env, info, into_buffer ? 5 : 4, args) || !vector_value(env, args[1], &vector, &dimensions) ||
        !size_value(env, args[2], &k) || k == 0 || napi_typeof(env, args[3], &type) != napi_ok) {
        return error(env, "Expected a read session, Float32Array, positive k, and optional tag");
    }
    ReaderHandle *handle = unwrap_reader(env, args[0]);
    if (handle == NULL || handle->reader == NULL) {
        return error(env, "The read session is closed");
    }
    uint32_t tag = 0;
    if (type != napi_null) {
        size_t value;
        if (!size_value(env, args[3], &value) || value > UINT32_MAX) {
            return error(env, "Expected a uint32 tag");
        }
        tag = (uint32_t)value;
    }
    if (into_buffer) {
        // The JS reader views each result as two native-endian 64-bit words.
        _Static_assert(sizeof(VdbResult) == 16 && offsetof(VdbResult, squared_distance) == 8,
                       "Unexpected result layout");
        void *data;
        size_t bytes;
        if (napi_get_arraybuffer_info(env, args[4], &data, &bytes) != napi_ok || data == NULL ||
            k > bytes / sizeof(VdbResult) || k > UINT32_MAX ||
            (uintptr_t)data % _Alignof(VdbResult) != 0) {
            return error(env, "Expected an aligned result buffer large enough for k hits");
        }
        size_t count;
        VdbStatus status = vdb_sdk_search(handle->reader, vector, dimensions, k,
                                          type == napi_null ? NULL : &tag, data, &count);
        if (status != VDB_OK) {
            return status_error(env, status);
        }
        napi_value written;
        return napi_create_uint32(env, (uint32_t)count, &written) == napi_ok
            ? written : error(env, "Could not encode the result count");
    }
    VdbInfo state;
    VdbStatus status = vdb_sdk_info(handle->reader, &state);
    if (status != VDB_OK) {
        return status_error(env, status);
    }
    if (state.records != 0 && k > state.records) {
        k = state.records;
    } else if (state.records == 0) {
        k = 1;
    }
    if (k > UINT32_MAX || k > SIZE_MAX / sizeof(VdbResult)) {
        return error(env, "Result set is too large");
    }
    VdbResult *results = malloc(k * sizeof(*results));
    if (results == NULL) {
        return status_error(env, VDB_ALLOCATION_FAILED);
    }
    size_t count;
    status = vdb_sdk_search(handle->reader, vector, dimensions, k, type == napi_null ? NULL : &tag,
                            results, &count);
    napi_value output = status == VDB_OK ? encode_results(env, results, count) : status_error(env, status);
    free(results);
    return output;
}

static napi_value search(napi_env env, napi_callback_info info)
{
    return search_impl(env, info, false);
}

static napi_value search_into(napi_env env, napi_callback_info info)
{
    return search_impl(env, info, true);
}

typedef struct {
    VdbCollection *collection;
} CollectionHandle;

static const napi_type_tag collection_tag = {UINT64_C(0x68ebdf2b288d923f), UINT64_C(0x4c008baca3dfd309)};

static void finalize_collection(napi_env env, void *data, void *hint)
{
    (void)env;
    (void)hint;
    CollectionHandle *handle = data;
    vdb_collection_close(handle->collection);
    free(handle);
}

static CollectionHandle *unwrap_collection(napi_env env, napi_value value)
{
    bool matches;
    void *data;
    if (napi_check_object_type_tag(env, value, &collection_tag, &matches) != napi_ok || !matches ||
        napi_unwrap(env, value, &data) != napi_ok) {
        return NULL;
    }
    return data;
}

static napi_value open_collection(napi_env env, napi_callback_info info)
{
    napi_value args[2], value;
    size_t tokens;
    if (!arguments(env, info, 2, args) || !size_value(env, args[1], &tokens)) {
        return error(env, "Expected a collection path and chunk size");
    }
    if (napi_create_object(env, &value) != napi_ok ||
        napi_type_tag_object(env, value, &collection_tag) != napi_ok) {
        return error(env, "Could not create a document collection handle");
    }
    char *path = string_value(env, args[0]);
    if (path == NULL) {
        return error(env, "Expected a valid collection path");
    }
    CollectionHandle *handle = malloc(sizeof(*handle));
    if (handle == NULL) {
        free(path);
        return status_error(env, VDB_ALLOCATION_FAILED);
    }
    VdbStatus status = vdb_collection_open(path, tokens, &handle->collection);
    free(path);
    if (status != VDB_OK) {
        free(handle);
        return status_error(env, status);
    }
    if (napi_wrap(env, value, handle, finalize_collection, NULL, NULL) != napi_ok) {
        finalize_collection(env, handle, NULL);
        return error(env, "Could not attach the document collection");
    }
    return value;
}

static napi_value close_collection(napi_env env, napi_callback_info info)
{
    napi_value value;
    CollectionHandle *handle = arguments(env, info, 1, &value) ? unwrap_collection(env, value) : NULL;
    if (handle == NULL) {
        return error(env, "Expected a document collection");
    }
    vdb_collection_close(handle->collection);
    handle->collection = NULL;
    return undefined(env);
}

static bool uint64_value(napi_env env, napi_value value, uint64_t *number)
{
    bool lossless;
    return napi_get_value_bigint_uint64(env, value, number, &lossless) == napi_ok && lossless;
}

static napi_value upsert_document(napi_env env, napi_callback_info info)
{
    napi_value args[4];
    size_t tag;
    uint64_t id;
    if (!arguments(env, info, 4, args) || !uint64_value(env, args[1], &id) ||
        !size_value(env, args[2], &tag) || tag > UINT32_MAX) {
        return error(env, "Expected a collection, uint64 ID, uint32 tag, and document text");
    }
    CollectionHandle *handle = unwrap_collection(env, args[0]);
    if (handle == NULL || handle->collection == NULL) {
        return error(env, "The document collection is closed");
    }
    char *text = string_value(env, args[3]);
    if (text == NULL) {
        return error(env, "Expected UTF-8 document text without NUL bytes");
    }
    VdbStatus status = vdb_collection_upsert(handle->collection, id, (uint32_t)tag, text);
    free(text);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static napi_value delete_document(napi_env env, napi_callback_info info)
{
    napi_value args[2];
    uint64_t id;
    if (!arguments(env, info, 2, args) || !uint64_value(env, args[1], &id)) {
        return error(env, "Expected a collection and uint64 ID");
    }
    CollectionHandle *handle = unwrap_collection(env, args[0]);
    if (handle == NULL || handle->collection == NULL) {
        return error(env, "The document collection is closed");
    }
    VdbStatus status = vdb_collection_delete(handle->collection, id);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static napi_value compact_collection(napi_env env, napi_callback_info info)
{
    napi_value arg;
    CollectionHandle *handle = arguments(env, info, 1, &arg) ? unwrap_collection(env, arg) : NULL;
    if (handle == NULL || handle->collection == NULL) {
        return error(env, "The document collection is closed");
    }
    VdbCompactionStats stats;
    VdbStatus status = vdb_collection_compact(handle->collection, &stats);
    if (status != VDB_OK) {
        return status_error(env, status);
    }
    napi_value output, before, after;
    if (napi_create_object(env, &output) != napi_ok ||
        napi_create_bigint_uint64(env, stats.before_bytes, &before) != napi_ok ||
        napi_create_bigint_uint64(env, stats.after_bytes, &after) != napi_ok ||
        napi_set_named_property(env, output, "beforeBytes", before) != napi_ok ||
        napi_set_named_property(env, output, "afterBytes", after) != napi_ok) {
        return error(env, "Could not encode compaction statistics");
    }
    return output;
}

static napi_value set_auto_compaction(napi_env env, napi_callback_info info)
{
    napi_value args[2];
    uint64_t minimum;
    if (!arguments(env, info, 2, args) || !uint64_value(env, args[1], &minimum)) {
        return error(env, "Expected a collection and a uint64 byte count");
    }
    CollectionHandle *handle = unwrap_collection(env, args[0]);
    if (handle == NULL || handle->collection == NULL) {
        return error(env, "The document collection is closed");
    }
    VdbStatus status = vdb_collection_set_auto_compaction(handle->collection, minimum);
    return status == VDB_OK ? undefined(env) : status_error(env, status);
}

static bool set_number(napi_env env, napi_value object, const char *name, double number)
{
    napi_value value;
    return napi_create_double(env, number, &value) == napi_ok &&
           napi_set_named_property(env, object, name, value) == napi_ok;
}

static napi_value encode_document_results(napi_env env, const VdbDocumentResult *results, size_t count)
{
    napi_value array;
    if (napi_create_array_with_length(env, count, &array) != napi_ok) {
        return error(env, "Could not create the document result array");
    }
    for (size_t i = 0; i < count; ++i) {
        const VdbDocumentResult *row = results + i;
        napi_value hit, id, passage;
        if (napi_create_object(env, &hit) != napi_ok ||
            napi_create_bigint_uint64(env, row->id, &id) != napi_ok ||
            napi_set_named_property(env, hit, "id", id) != napi_ok ||
            !set_number(env, hit, "tag", row->tag) ||
            !set_number(env, hit, "squaredDistance", row->squared_distance) ||
            !set_number(env, hit, "byteStart", (double)row->byte_start) ||
            !set_number(env, hit, "byteEnd", (double)row->byte_end) ||
            napi_create_string_utf8(env, row->passage, row->byte_end - row->byte_start, &passage) != napi_ok ||
            napi_set_named_property(env, hit, "passage", passage) != napi_ok ||
            napi_set_element(env, array, (uint32_t)i, hit) != napi_ok) {
            return error(env, "Could not encode a document hit");
        }
    }
    return array;
}

static napi_value search_documents(napi_env env, napi_callback_info info)
{
    napi_value args[4];
    size_t k, tag_value = 0;
    napi_valuetype type;
    if (!arguments(env, info, 4, args) || !size_value(env, args[2], &k) || k == 0 || k > UINT32_MAX ||
        napi_typeof(env, args[3], &type) != napi_ok ||
        (type != napi_null && (!size_value(env, args[3], &tag_value) || tag_value > UINT32_MAX))) {
        return error(env, "Expected a collection, query text, positive k, and optional uint32 tag");
    }
    CollectionHandle *handle = unwrap_collection(env, args[0]);
    if (handle == NULL || handle->collection == NULL) {
        return error(env, "The document collection is closed");
    }
    char *query = string_value(env, args[1]);
    if (query == NULL) {
        return error(env, "Expected UTF-8 query text without NUL bytes");
    }
    uint32_t tag = (uint32_t)tag_value;
    VdbDocumentResult *results;
    size_t count;
    VdbStatus status = vdb_collection_search(handle->collection, query, k, type == napi_null ? NULL : &tag,
                                            &results, &count);
    free(query);
    if (status != VDB_OK) {
        return status_error(env, status);
    }
    napi_value output = encode_document_results(env, results, count);
    vdb_collection_results_free(results, count);
    return output;
}

#define METHOD(name, handler) {name, NULL, handler, NULL, NULL, NULL, napi_default, NULL}

NAPI_MODULE_INIT()
{
    if (vdb_sdk_abi_version() != VDB_SDK_ABI_VERSION) {
        return error(env, "Incompatible Vector DB SDK ABI");
    }
    const napi_property_descriptor properties[] = {
        METHOD("create", create), METHOD("writer", open_writer), METHOD("closeWriter", close_writer),
        METHOD("add", add), METHOD("addBatch", add_batch), METHOD("open", open_reader),
        METHOD("close", close_reader), METHOD("info", get_info), METHOD("refresh", refresh),
        METHOD("inspect", inspect_store), METHOD("searchBatch", search_batch),
        METHOD("search", search), METHOD("searchInto", search_into),
        METHOD("openCollection", open_collection), METHOD("closeCollection", close_collection),
        METHOD("upsertDocument", upsert_document), METHOD("deleteDocument", delete_document),
        METHOD("compactCollection", compact_collection), METHOD("setAutoCompaction", set_auto_compaction),
        METHOD("searchDocuments", search_documents),
    };
    return napi_define_properties(env, exports, sizeof(properties) / sizeof(properties[0]), properties) == napi_ok
        ? exports : error(env, "Could not initialize the Vector DB addon");
}
