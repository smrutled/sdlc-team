cmake_minimum_required(VERSION 3.20)
project(MetricsCore LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(MetricsCore SHARED
    metrics_core.cpp
    metrics_core.h
)
target_compile_definitions(MetricsCore PRIVATE METRICS_CORE_EXPORTS)

add_executable(LoaderTest
    loader_test.cpp
)
add_dependencies(LoaderTest MetricsCore)

enable_testing()
add_test(NAME DynamicDllLoaderTest COMMAND LoaderTest $<TARGET_FILE:MetricsCore>)
