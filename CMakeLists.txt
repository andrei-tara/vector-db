cmake_minimum_required(VERSION 3.20)
project(vector_db LANGUAGES C)

set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

if(WIN32)
    set(store_backend src/store_file_windows.c)
else()
    set(store_backend src/store_file_posix.c)
endif()

function(vdb_configure target)
    # Keep one executable path with both single- and multi-config generators.
    set_target_properties(${target} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "$<1:${CMAKE_BINARY_DIR}>"
        LIBRARY_OUTPUT_DIRECTORY "$<1:${CMAKE_BINARY_DIR}>")
    if(MSVC)
        target_compile_options(${target} PRIVATE /W4 /WX /utf-8)
        target_compile_definitions(${target} PRIVATE _CRT_SECURE_NO_WARNINGS)
    else()
        target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic -Werror)
    endif()
    if(NOT WIN32)
        target_compile_definitions(${target} PRIVATE _POSIX_C_SOURCE=200809L _FILE_OFFSET_BITS=64)
        target_link_libraries(${target} PRIVATE m)
    endif()
endfunction()

set(engine_sources src/store.c "${store_backend}" src/log_hash.c src/platform.c
    src/search.c src/hnsw.c src/graph_cache.c src/planner.c)
add_executable(vector-db src/main.c ${engine_sources} src/bench.c src/bench_real.c
    src/embed.c src/blink_text.c src/doc_search.c src/doc_index.c src/bench_chunks.c)
vdb_configure(vector-db)
if(MINGW)
    target_link_options(vector-db PRIVATE -municode)
endif()

add_library(vdb-benchmark SHARED EXCLUDE_FROM_ALL ${engine_sources})
set_target_properties(vdb-benchmark PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)
vdb_configure(vdb-benchmark)

option(BUILD_TESTING "Enable Vector DB integration tests" OFF)
include(CTest)
if(BUILD_TESTING)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    add_executable(test-document-search tests/test_document_search.c src/search.c)
    target_include_directories(test-document-search PRIVATE src)
    vdb_configure(test-document-search)
    add_test(NAME native-document-search COMMAND test-document-search)
    add_test(NAME integration
        COMMAND "${CMAKE_COMMAND}" -E env "VECTOR_DB_BIN=$<TARGET_FILE:vector-db>"
            "${Python3_EXECUTABLE}" -B -m unittest discover -s tests -v)
    set_tests_properties(integration PROPERTIES WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME python-document-search
        COMMAND "${CMAKE_COMMAND}" -E env "VECTOR_DB_BIN=$<TARGET_FILE:vector-db>"
            "${Python3_EXECUTABLE}" -B -m examples.document_search)
    set_tests_properties(python-document-search PROPERTIES WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
endif()
