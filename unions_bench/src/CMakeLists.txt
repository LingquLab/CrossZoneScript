#
# Copyright (c) 2026 TileXR Project.
# CMakeLists.txt for A5 Pod TileXR MEM/URMA Unions & Bandwidth Benchmark
#

cmake_minimum_required(VERSION 3.16)
project(TileXR_UnionsBench LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

option(TILEXR_UNIONS_ENABLE_SIMT "Enable A5 SIMT (__simt_vf__) fast path for small MEM packets and WQE batch patch" OFF)
set(TILEXR_UNIONS_AICORE_ARCH "dav-c310-vec" CACHE STRING "AICore target arch (Ascend 950 / A5 = dav-c310-vec)")

set(ASCEND_HOME_PATH "$ENV{ASCEND_HOME_PATH}")
if(NOT ASCEND_HOME_PATH)
    set(ASCEND_HOME_PATH "/usr/local/Ascend/ascend-toolkit/latest")
endif()

set(ARCH "$ENV{ARCH}")
if(NOT ARCH)
    set(ARCH "$ENV{TILEXR_OS_ARCH}")
endif()
if(NOT ARCH)
    execute_process(
        COMMAND uname -m
        OUTPUT_VARIABLE ARCH
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )
    if(ARCH STREQUAL "arm64")
        set(ARCH "aarch64")
    endif()
endif()

set(ASCEND_DRIVER_PATH "$ENV{ASCEND_DRIVER_PATH}")
if(NOT ASCEND_DRIVER_PATH)
    set(ASCEND_DRIVER_PATH "/usr/local/Ascend/driver")
endif()

set(TILEXR_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../..")
set(TILEXR_INSTALL_PREFIX "${TILEXR_ROOT}/install" CACHE PATH "TileXR core install prefix")

find_library(TILEXR_COMM_LIB tile-comm
    HINTS
        "${TILEXR_INSTALL_PREFIX}/lib64"
        "${TILEXR_INSTALL_PREFIX}/lib"
        "${TILEXR_ROOT}/install/lib64"
        "${TILEXR_ROOT}/install/lib"
        "${TILEXR_ROOT}/build/src/comm"
    REQUIRED
)

find_library(TILEXR_DIAG_LIB tilexr-diagnostics
    HINTS
        "${TILEXR_INSTALL_PREFIX}/lib64"
        "${TILEXR_INSTALL_PREFIX}/lib"
        "${TILEXR_ROOT}/install/lib64"
        "${TILEXR_ROOT}/install/lib"
        "${TILEXR_ROOT}/build/src/diagnostics"
)

find_program(BISHENG_EXECUTABLE bisheng REQUIRED)
find_program(TILEXR_CCE_LINKER
    NAMES ld.lld cce-ld
    HINTS
        "${ASCEND_HOME_PATH}/bin"
        "${ASCEND_HOME_PATH}/tools/bisheng_compiler/bin"
    REQUIRED
)

set(UNIONS_KERNEL_INCLUDES
    -I${ASCEND_HOME_PATH}/compiler/tikcpp
    -I${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw
    -I${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw/impl
    -I${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw/interface
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/tikcpp
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/tikcpp/tikcfw
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/tikcpp/tikcfw/impl
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/tikcpp/tikcfw/interface
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc/
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc/runtime/
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/include/
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/asc/include
    -I${ASCEND_HOME_PATH}/${ARCH}-linux/ascendc/include
    -I${ASCEND_DRIVER_PATH}/kernel/inc
    -I${TILEXR_ROOT}/include
    -I${CMAKE_CURRENT_SOURCE_DIR}/common
    -I${CMAKE_CURRENT_SOURCE_DIR}/kernels
)

set(UNIONS_KERNEL_DEFINES "")
if(TILEXR_UNIONS_ENABLE_SIMT)
    list(APPEND UNIONS_KERNEL_DEFINES -DTILEXR_UNIONS_ENABLE_SIMT=1)
endif()

set(EMBED_SCRIPT "${TILEXR_ROOT}/tests/udma/cmake/embed_aicore_kernel.cmake")

function(add_unions_aicore_kernel TARGET_NAME SOURCE_FILE DATA_SYM SIZE_SYM OUT_EMBED_VAR)
    set(REL_OBJ "${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}_rel.o")
    set(BIN_OBJ "${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}.o")
    set(EMBED_CPP "${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}_embed.cpp")

    add_custom_command(
        OUTPUT "${BIN_OBJ}"
        COMMAND ${BISHENG_EXECUTABLE}
            -xcce
            -O2
            -mllvm -cce-aicore-stack-size=0x8000
            -mllvm -cce-aicore-function-stack-size=0x8000
            -mllvm -cce-aicore-record-overflow=false
            -mllvm -cce-aicore-addr-transform
            -mllvm -cce-aicore-dcci-insert-for-scalar=false
            --cce-aicore-arch=${TILEXR_UNIONS_AICORE_ARCH}
            --cce-aicore-only
            -std=gnu++17
            ${UNIONS_KERNEL_DEFINES}
            ${UNIONS_KERNEL_INCLUDES}
            -c "${SOURCE_FILE}"
            -o "${REL_OBJ}"
        COMMAND ${TILEXR_CCE_LINKER}
            -m aicorelinux -Ttext=0
            "${REL_OBJ}"
            --static --allow-multiple-definition
            -o "${BIN_OBJ}"
        DEPENDS
            "${SOURCE_FILE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/common/unions_bench_abi.h"
            "${CMAKE_CURRENT_SOURCE_DIR}/kernels/unions_bench_device_common.h"
            "${TILEXR_ROOT}/include/tilexr/comm/args.h"
            "${TILEXR_ROOT}/include/tilexr/comm/udma/device/api.h"
            "${TILEXR_ROOT}/include/tilexr/diagnostics/device/clock.h"
        VERBATIM
        COMMENT "Building pure AICore kernel ${TARGET_NAME} (${TILEXR_UNIONS_AICORE_ARCH})"
    )

    add_custom_target(${TARGET_NAME}_bin ALL DEPENDS "${BIN_OBJ}")

    add_custom_command(
        OUTPUT "${EMBED_CPP}"
        COMMAND ${CMAKE_COMMAND}
            -DTILEXR_MOONEP_KERNEL_BINARY=${BIN_OBJ}
            -DTILEXR_MOONEP_KERNEL_EMBED_CPP=${EMBED_CPP}
            -DTILEXR_MOONEP_KERNEL_DATA_SYMBOL=${DATA_SYM}
            -DTILEXR_MOONEP_KERNEL_SIZE_SYMBOL=${SIZE_SYM}
            -P "${EMBED_SCRIPT}"
        DEPENDS "${BIN_OBJ}" "${EMBED_SCRIPT}"
        VERBATIM
        COMMENT "Embedding AICore kernel ${TARGET_NAME}"
    )

    set(${OUT_EMBED_VAR} "${EMBED_CPP}" PARENT_SCOPE)
endfunction()

add_unions_aicore_kernel(
    unions_bench_mem_kernel
    "${CMAKE_CURRENT_SOURCE_DIR}/kernels/unions_bench_mem_kernel.cpp"
    TileXRUnionsBenchMemKernelBinaryData
    TileXRUnionsBenchMemKernelBinarySize
    MEM_KERNEL_EMBED_CPP
)

add_unions_aicore_kernel(
    unions_bench_urma_kernel
    "${CMAKE_CURRENT_SOURCE_DIR}/kernels/unions_bench_urma_kernel.cpp"
    TileXRUnionsBenchUrmaKernelBinaryData
    TileXRUnionsBenchUrmaKernelBinarySize
    URMA_KERNEL_EMBED_CPP
)

add_executable(tilexr_unions_bench
    host/unions_bench_main.cpp
    "${MEM_KERNEL_EMBED_CPP}"
    "${URMA_KERNEL_EMBED_CPP}"
)

add_dependencies(tilexr_unions_bench
    unions_bench_mem_kernel_bin
    unions_bench_urma_kernel_bin
)

target_include_directories(tilexr_unions_bench PRIVATE
    ${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc/
    ${ASCEND_HOME_PATH}/${ARCH}-linux/pkg_inc/runtime/
    ${ASCEND_HOME_PATH}/${ARCH}-linux/include/
    ${ASCEND_DRIVER_PATH}/kernel/inc
    ${TILEXR_ROOT}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/common
    ${CMAKE_CURRENT_SOURCE_DIR}/host
)

# 链接期允许从 devlib 解析符号，但严禁写入运行时 RPATH（运行时由驱动目录解析真实 libascend_hal.so）
target_link_directories(tilexr_unions_bench PRIVATE
    ${ASCEND_DRIVER_PATH}/lib64/driver
    ${ASCEND_HOME_PATH}/${ARCH}-linux/lib64
    ${ASCEND_HOME_PATH}/${ARCH}-linux/devlib
)

target_link_libraries(tilexr_unions_bench PRIVATE
    ${TILEXR_COMM_LIB}
    ascendcl
    runtime
    ascend_hal
)

if(TILEXR_DIAG_LIB)
    target_compile_definitions(tilexr_unions_bench PRIVATE TILEXR_UNIONS_HAS_DIAGNOSTICS=1)
    target_link_libraries(tilexr_unions_bench PRIVATE ${TILEXR_DIAG_LIB})
    message(STATUS "TileXR diagnostics found (${TILEXR_DIAG_LIB}); clock sync enabled")
else()
    message(WARNING "tilexr-diagnostics not found; building without TileXRClockSynchronize")
endif()

set_target_properties(tilexr_unions_bench PROPERTIES
    BUILD_WITH_INSTALL_RPATH TRUE
    INSTALL_RPATH "$ORIGIN/../lib64:$ORIGIN/../lib:${TILEXR_INSTALL_PREFIX}/lib64:${TILEXR_INSTALL_PREFIX}/lib:${TILEXR_ROOT}/install/lib64:${TILEXR_ROOT}/install/lib"
)

install(TARGETS tilexr_unions_bench
    RUNTIME DESTINATION ${CMAKE_INSTALL_PREFIX}/bin
)
