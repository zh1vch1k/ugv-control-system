cmake_minimum_required(VERSION 3.16)
project(ugv_gcs_core LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

include(CheckIPOSupported)
check_ipo_supported(RESULT ipo_supported OUTPUT ipo_error)

add_library(ugv_gcs_core SHARED
  src/telemetry_parser.cpp
  src/guidance_engine.cpp
  src/alert_engine.cpp
  src/signal_stats.cpp
)

target_include_directories(ugv_gcs_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

if(MSVC)
  target_compile_options(ugv_gcs_core PRIVATE /O2 /W4)
else()
  target_compile_options(ugv_gcs_core PRIVATE
    -O3
    -Wall
    -Wextra
    -Wpedantic
    -fvisibility=hidden
    -fno-exceptions
    -fno-rtti
  )
endif()

if(ipo_supported)
  set_property(TARGET ugv_gcs_core PROPERTY INTERPROCEDURAL_OPTIMIZATION TRUE)
endif()

add_executable(ugv_core_bench tests/bench_core.cpp)
target_link_libraries(ugv_core_bench PRIVATE ugv_gcs_core)
if(NOT MSVC)
  target_compile_options(ugv_core_bench PRIVATE -O3 -Wall -Wextra)
endif()
