#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include "vector_db.h"
#include <string.h>

/* The Python session lock serializes refresh, search and close. The capsule
 * owns the snapshot and remains referenced throughout each native call. */
typedef struct {
    VdbReader *handle;
    VdbResult *hits;
    size_t capacity;
    int busy;
} Reader;

static const char capsule_name[] = "vector_db.Reader";

static void destroy_reader(PyObject *capsule)
{
    Reader *reader = PyCapsule_GetPointer(capsule, capsule_name);
    vdb_sdk_close(reader->handle);
    PyMem_Free(reader->hits);
    PyMem_Free(reader);
}

static PyObject *sdk_error(PyObject *module, VdbStatus status)
{
    PyObject *type = PyObject_GetAttrString(module, "VectorDBError");
    if (type != NULL) {
        PyObject *args = Py_BuildValue("(is)", (int)status, vdb_sdk_status_message(status));
        if (args != NULL) {
            PyErr_SetObject(type, args);
            Py_DECREF(args);
        }
        Py_DECREF(type);
    }
    return NULL;
}

/* Python 3.12 headers can expand Py_RETURN_NONE to a borrowed return.
 * An abi3 wheel also runs on 3.11, where None is reference counted. */
static PyObject *owned_none(void)
{
    Py_IncRef(Py_None);
    return Py_None;
}

static PyObject *create_db(PyObject *self, PyObject *args)
{
    const char *path;
    unsigned long long dimensions;
    if (!PyArg_ParseTuple(args, "yK", &path, &dimensions)) return NULL;
    VdbStatus status;
    Py_BEGIN_ALLOW_THREADS
    status = vdb_sdk_create(path, (size_t)dimensions);
    Py_END_ALLOW_THREADS
    if (status != VDB_OK) return sdk_error(self, status);
    return owned_none();
}

/* A buffer export pins the backing storage while the GIL is released. */
static int vector_buffer(PyObject *obj, Py_buffer *view)
{
    if (PyObject_GetBuffer(obj, view, PyBUF_FORMAT | PyBUF_C_CONTIGUOUS) < 0) return 0;
    if (view->ndim != 1 || view->itemsize != sizeof(float) || !view->format ||
        strcmp(view->format, "f") != 0 || view->len < 0 || view->len % sizeof(float)) {
        PyBuffer_Release(view);
        PyErr_SetString(PyExc_ValueError, "Expected a contiguous float32 vector");
        return 0;
    }
    return 1;
}

static const float *aligned_vector(const Py_buffer *view, void **copy)
{
    *copy = NULL;
    if (!view->len) return NULL;
    if ((uintptr_t)view->buf % _Alignof(float) == 0) return view->buf;
    *copy = PyMem_Malloc((size_t)view->len);
    if (*copy != NULL) memcpy(*copy, view->buf, (size_t)view->len);
    else PyErr_NoMemory();
    return *copy;
}

#define WRITER_CAPSULE "vector_db.Writer"

static void release_writer(PyObject *capsule)
{
    vdb_sdk_writer_close(PyCapsule_GetPointer(capsule, WRITER_CAPSULE));
}

static PyObject *open_writer(PyObject *self, PyObject *args)
{
    const char *path;
    if (!PyArg_ParseTuple(args, "y", &path)) return NULL;
    VdbWriter *writer;
    VdbStatus status = vdb_sdk_writer_open(path, &writer);
    if (status != VDB_OK) return sdk_error(self, status);
    PyObject *capsule = PyCapsule_New(writer, WRITER_CAPSULE, release_writer);
    if (!capsule) vdb_sdk_writer_close(writer);
    return capsule;
}

static PyObject *add_vector(PyObject *self, PyObject *args)
{
    PyObject *capsule;
    unsigned long long id;
    unsigned int tag;
    PyObject *obj;
    if (!PyArg_ParseTuple(args, "OKIO", &capsule, &id, &tag, &obj)) return NULL;
    VdbWriter *writer = PyCapsule_GetPointer(capsule, WRITER_CAPSULE);
    if (!writer) return NULL;
    Py_buffer view;
    if (!vector_buffer(obj, &view)) return NULL;
    void *copy;
    const float *values = aligned_vector(&view, &copy);
    if (!values && view.len) {
        PyBuffer_Release(&view);
        return NULL;
    }
    VdbStatus status;
    Py_BEGIN_ALLOW_THREADS
    status = vdb_sdk_writer_add(writer, id, tag, values, (size_t)view.len / sizeof(float));
    Py_END_ALLOW_THREADS
    PyMem_Free(copy);
    PyBuffer_Release(&view);
    if (status != VDB_OK) return sdk_error(self, status);
    return owned_none();
}

static PyObject *add_batch(PyObject *self, PyObject *args)
{
    PyObject *capsule;
    Py_buffer ids, tags, vectors;
    if (!PyArg_ParseTuple(args, "Oy*y*y*", &capsule, &ids, &tags, &vectors)) return NULL;
    VdbWriter *writer = PyCapsule_GetPointer(capsule, WRITER_CAPSULE);
    size_t count = (size_t)ids.len / sizeof(uint64_t);
    VdbStatus status = VDB_INVALID_ARGUMENT;
    if (writer && count && (size_t)ids.len == count * sizeof(uint64_t) &&
        (size_t)tags.len == count * sizeof(uint32_t) &&
        (size_t)vectors.len % (count * sizeof(float)) == 0 &&
        (uintptr_t)ids.buf % _Alignof(uint64_t) == 0 &&
        (uintptr_t)tags.buf % _Alignof(uint32_t) == 0 &&
        (uintptr_t)vectors.buf % _Alignof(float) == 0) {
        size_t width = (size_t)vectors.len / (count * sizeof(float));
        Py_BEGIN_ALLOW_THREADS
        status = vdb_sdk_writer_add_batch(writer, ids.buf, tags.buf, vectors.buf, count, width);
        Py_END_ALLOW_THREADS
    }
    PyBuffer_Release(&vectors);
    PyBuffer_Release(&tags);
    PyBuffer_Release(&ids);
    if (!writer) return NULL;
    if (status != VDB_OK) return sdk_error(self, status);
    return owned_none();
}

static PyObject *open_reader(PyObject *self, PyObject *args)
{
    const char *path;
    unsigned long long ef;
    int reorder;
    if (!PyArg_ParseTuple(args, "yKi", &path, &ef, &reorder)) return NULL;
    Reader *reader = PyMem_Calloc(1, sizeof(*reader));
    if (!reader) return PyErr_NoMemory();
    VdbStatus status;
    Py_BEGIN_ALLOW_THREADS
    status = vdb_sdk_open(path, (size_t)ef, reorder, &reader->handle);
    Py_END_ALLOW_THREADS
    if (status != VDB_OK) {
        PyMem_Free(reader);
        return sdk_error(self, status);
    }
    PyObject *capsule = PyCapsule_New(reader, capsule_name, destroy_reader);
    if (!capsule) {
        vdb_sdk_close(reader->handle);
        PyMem_Free(reader);
    }
    return capsule;
}

static Reader *get_reader(PyObject *capsule)
{
    Reader *reader = PyCapsule_GetPointer(capsule, capsule_name);
    if (reader && reader->busy) {
        PyErr_SetString(PyExc_RuntimeError, "Reader is busy");
        return NULL;
    }
    return reader;
}

static PyObject *reader_info(PyObject *self, PyObject *args)
{
    PyObject *capsule;
    int refresh;
    if (!PyArg_ParseTuple(args, "Op", &capsule, &refresh)) return NULL;
    Reader *reader = get_reader(capsule);
    if (!reader) return NULL;
    if (refresh) {
        VdbStatus status;
        reader->busy = 1;
        Py_BEGIN_ALLOW_THREADS
        status = vdb_sdk_refresh(reader->handle);
        Py_END_ALLOW_THREADS
        reader->busy = 0;
        if (status != VDB_OK) return sdk_error(self, status);
    }
    VdbInfo info;
    VdbStatus status = vdb_sdk_info(reader->handle, &info);
    if (status != VDB_OK) return sdk_error(self, status);
    return Py_BuildValue("(KK)", (unsigned long long)info.dimensions, (unsigned long long)info.records);
}

/* FASTCALL borrows the arguments directly from the interpreter stack.
 * Convert the numeric arguments before acquiring the reader or buffer. */
static PyObject *search(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
    if (nargs != 4) {
        PyErr_SetString(PyExc_TypeError, "search expects reader, vector, k and tag");
        return NULL;
    }
    PyObject *capsule = args[0], *obj = args[1], *filter = args[3];
    size_t k = PyLong_AsSize_t(args[2]);
    if (k == (size_t)-1 && PyErr_Occurred()) return NULL;
    if (!k) return sdk_error(self, VDB_INVALID_ARGUMENT);
    uint32_t tag = 0;
    const uint32_t *predicate = NULL;
    if (filter != Py_None) {
        unsigned long long value = PyLong_AsUnsignedLongLong(filter);
        if (PyErr_Occurred()) return NULL;
        if (value > UINT32_MAX) return sdk_error(self, VDB_INVALID_ARGUMENT);
        tag = (uint32_t)value;
        predicate = &tag;
    }
    Py_buffer view;
    if (!vector_buffer(obj, &view)) return NULL;
    Reader *reader = get_reader(capsule);
    PyObject *result = NULL;
    void *copy = NULL;
    if (!reader) goto done;
    if (k > reader->capacity) {
        VdbInfo info;
        VdbStatus rc = vdb_sdk_info(reader->handle, &info);
        if (rc != VDB_OK) {
            sdk_error(self, rc);
            goto done;
        }
        if (k > info.records) k = info.records ? info.records : 1;
        if (k > (size_t)PY_SSIZE_T_MAX / sizeof(VdbResult)) {
            PyErr_NoMemory();
            goto done;
        }
        if (k > reader->capacity) {
            VdbResult *hits = PyMem_Realloc(reader->hits, k * sizeof(VdbResult));
            if (!hits) {
                PyErr_NoMemory();
                goto done;
            }
            reader->hits = hits;
            reader->capacity = k;
        }
    }
    const float *values = aligned_vector(&view, &copy);
    if (!values && view.len) goto done;
    size_t written = 0;
    VdbStatus status;
    reader->busy = 1;
    Py_BEGIN_ALLOW_THREADS
    status = vdb_sdk_search(reader->handle, values, (size_t)view.len / sizeof(float), k,
                            predicate, reader->hits, &written);
    Py_END_ALLOW_THREADS
    reader->busy = 0;
    /* Detach before the next call reuses the workspace. Python constructs
     * public hits outside the session lock, using the same ABI layout. */
    if (status != VDB_OK) sdk_error(self, status);
    else result = PyBytes_FromStringAndSize((const char *)reader->hits,
                                            (Py_ssize_t)(written * sizeof(VdbResult)));
done:
    PyMem_Free(copy);
    PyBuffer_Release(&view);
    return result;
}

/* Rows are detached from the reader before releasing the session lock.
 * Build the same frozen dataclasses without an intermediate tuple per hit. */
static PyObject *decode_hits(PyObject *self, PyObject *const *args, Py_ssize_t nargs)
{
    (void)self;
    if (nargs != 5 || !PyBytes_Check(args[0]) || !PyTuple_Check(args[2]) ||
        !PyUnicode_Check(args[3]) || !PyUnicode_Check(args[4])) {
        PyErr_SetString(PyExc_TypeError, "invalid hit decoder arguments");
        return NULL;
    }
    Py_ssize_t size = PyBytes_Size(args[0]);
    if (size % sizeof(VdbResult)) {
        PyErr_SetString(PyExc_ValueError, "incomplete search result");
        return NULL;
    }
    const char *rows = PyBytes_AsString(args[0]);
    Py_ssize_t count = size / sizeof(VdbResult);
    PyObject *hits = PyList_New(count);
    if (!hits) return NULL;
    for (Py_ssize_t i = 0; i < count; ++i) {
        VdbResult row;
        memcpy(&row, rows + i * sizeof(row), sizeof(row));
        PyObject *hit = PyObject_CallObject(args[1], args[2]);
        if (!hit) goto fail;
        PyObject *id = PyLong_FromUnsignedLongLong(row.id);
        PyObject *distance = id ? PyFloat_FromDouble(row.squared_distance) : NULL;
        PyObject *fields = distance ? PyObject_GenericGetDict(hit, NULL) : NULL;
        int ok = fields && PyDict_SetItem(fields, args[3], id) == 0 &&
                 PyDict_SetItem(fields, args[4], distance) == 0;
        Py_XDECREF(fields);
        Py_XDECREF(id);
        Py_XDECREF(distance);
        if (!ok) {
            Py_DECREF(hit);
            goto fail;
        }
        if (PyList_SetItem(hits, i, hit) < 0) goto fail;
    }
    return hits;
fail:
    Py_DECREF(hits);
    return NULL;
}

static PyObject *inspect_store(PyObject *self, PyObject *args)
{
    const char *path;
    if (!PyArg_ParseTuple(args, "y", &path)) return NULL;
    VdbInfo info;
    VdbStatus status;
    Py_BEGIN_ALLOW_THREADS
    status = vdb_sdk_inspect(path, &info);
    Py_END_ALLOW_THREADS
    if (status != VDB_OK) return sdk_error(self, status);
    return Py_BuildValue("(KK)", (unsigned long long)info.dimensions, (unsigned long long)info.records);
}

static PyObject *search_batch(PyObject *self, PyObject *args)
{
    PyObject *capsule;
    Py_buffer view;
    Py_ssize_t rows, limit;
    long long tag;
    if (!PyArg_ParseTuple(args, "Oy*nnL", &capsule, &view, &rows, &limit, &tag)) return NULL;
    Reader *reader = get_reader(capsule);
    PyObject *output = NULL;
    void *copy = NULL;
    VdbResult *hits = NULL;
    size_t *counts = NULL;
    if (!reader) goto done;
    VdbInfo state;
    VdbStatus rc = vdb_sdk_info(reader->handle, &state);
    if (rc != VDB_OK) { sdk_error(self, rc); goto done; }
    if (rows <= 0 || limit <= 0 || tag < -1 || tag > UINT32_MAX ||
        (size_t)rows > SIZE_MAX / sizeof(float) / state.dimensions ||
        (size_t)view.len != (size_t)rows * state.dimensions * sizeof(float)) {
        PyErr_SetString(PyExc_ValueError, "Invalid search batch");
        goto done;
    }
    size_t k = (size_t)limit;
    if (k > state.records) k = state.records ? state.records : 1;
    if ((size_t)rows > (size_t)PY_SSIZE_T_MAX / sizeof(*hits) / k) {
        PyErr_NoMemory();
        goto done;
    }
    hits = PyMem_Malloc((size_t)rows * k * sizeof(*hits));
    counts = PyMem_Malloc((size_t)rows * sizeof(*counts));
    if (!hits || !counts) { PyErr_NoMemory(); goto done; }
    const float *values = aligned_vector(&view, &copy);
    if (!values) goto done;
    uint32_t filter = (uint32_t)tag;
    reader->busy = 1;
    Py_BEGIN_ALLOW_THREADS
    rc = vdb_sdk_search_batch(reader->handle, values, (size_t)rows, state.dimensions, k,
                              tag < 0 ? NULL : &filter, hits, counts);
    Py_END_ALLOW_THREADS
    reader->busy = 0;
    if (rc != VDB_OK) { sdk_error(self, rc); goto done; }
    output = PyList_New(rows);
    for (Py_ssize_t i = 0; output && i < rows; ++i) {
        PyObject *row = PyBytes_FromStringAndSize((const char *)(hits + (size_t)i * k),
                                                  (Py_ssize_t)(counts[i] * sizeof(*hits)));
        if (!row || PyList_SetItem(output, i, row) < 0) Py_CLEAR(output);
    }
done:
    PyMem_Free(hits);
    PyMem_Free(counts);
    PyMem_Free(copy);
    PyBuffer_Release(&view);
    return output;
}

static PyMethodDef methods[] = {
    {"decode_hits", (PyCFunction)(void (*)(void))decode_hits, METH_FASTCALL, NULL},
    {"create", create_db, METH_VARARGS, NULL},
    {"writer", open_writer, METH_VARARGS, NULL},
    {"add_batch", add_batch, METH_VARARGS, NULL},
    {"add", add_vector, METH_VARARGS, NULL},
    {"inspect", inspect_store, METH_VARARGS, NULL},
    {"search_batch", search_batch, METH_VARARGS, NULL},
    {"open", open_reader, METH_VARARGS, NULL},
    {"info", reader_info, METH_VARARGS, NULL},
    {"search", (PyCFunction)(void (*)(void))search, METH_FASTCALL, NULL},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_native", NULL, 0, methods, NULL, NULL, NULL, NULL
};

PyMODINIT_FUNC PyInit__native(void)
{
    if (vdb_sdk_abi_version() != VDB_SDK_ABI_VERSION) {
        PyErr_SetString(PyExc_ImportError, "Expected Vector DB SDK ABI 1");
        return NULL;
    }
    return PyModule_Create(&module);
}
