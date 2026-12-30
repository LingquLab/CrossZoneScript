cmake_minimum_required(VERSION 3.16)
project(clos_scale_mix_bench LANGUAGES CXX)

set(ASCEND_HOME_PATH "$ENV{ASCEND_HOME_PATH}" CACHE PATH "Ascend CANN toolkit root")
set(TILEXR_ROOT "/data/dhp/TileXR" CACHE PATH "TileXR repository root")
set(TILEXR_INSTALL "${TILEXR_ROOT}/install" CACHE PATH "TileXR install root")
set(BISHENG "${ASCEND_HOME_PATH}/bin/bisheng" CACHE FILEPATH "bisheng compiler")

if(NOT EXISTS "${BISHENG}")
    message(FATAL_ERROR "bisheng not found at ${BISHENG}")
endif()

set(ARCH_DIR "${ASCEND_HOME_PATH}/aarch64-linux")
set(KERNEL_SRC "${CMAKE_CURRENT_SOURCE_DIR}/device/kernel.cpp")
set(KERNEL_OBJ "${CMAKE_CURRENT_BINARY_DIR}/clos_scale_mix_kernel.o")

add_custom_command(
    OUTPUT "${KERNEL_OBJ}"
    COMMAND "${BISHENG}"
        -xcce -O2 -std=c++17
        --cce-aicore-only
        --cce-aicore-arch=dav-c310-vec
        -mllvm -cce-aicore-stack-size=0x8000
        -mllvm -cce-aicore-function-stack-size=0x8000
        -mllvm -cce-aicore-record-overflow=false
        -mllvm -cce-aicore-addr-transform
        -mllvm -cce-aicore-dcci-insert-for-scalar=false
        -mllvm -cce-aicore-jump-expand=true
        -mllvm -cce-aicore-enable-fast-fp16-to-fp32=true
        -I "${CMAKE_CURRENT_SOURCE_DIR}"
        -I "${TILEXR_ROOT}/include"
        -I "${TILEXR_ROOT}/src/include"
        -I "${TILEXR_INSTALL}/include"
        -I "${ARCH_DIR}/ascendc/include/basic_api/impl"
        -I "${ARCH_DIR}/ascendc/include/basic_api/interface"
        -I "${ARCH_DIR}/ascendc/include/basic_api/inner_interface"
        -I "${ARCH_DIR}/ascendc/include/basic_api"
        -I "${ARCH_DIR}/ascendc/include/highlevel_api"
        -I "${ARCH_DIR}/tikcpp/tikcfw/impl"
        -I "${ARCH_DIR}/tikcpp/tikcfw/interface"
        -I "${ARCH_DIR}/tikcpp/tikcfw/inner_interface"
        -I "${ARCH_DIR}/tikcpp/tikcfw"
        -I "${ARCH_DIR}/include"
        -c "${KERNEL_SRC}"
        -o "${KERNEL_OBJ}"
    DEPENDS "${KERNEL_SRC}" "${CMAKE_CURRENT_SOURCE_DIR}/abi.h"
    COMMENT "Compiling AIV kernel clos_scale_mix_kernel.o"
)

add_custom_target(clos_scale_mix_kernel ALL DEPENDS "${KERNEL_OBJ}")

add_executable(clos_scale_mix_bench host/main.cpp)
target_compile_features(clos_scale_mix_bench PRIVATE cxx_std_17)
target_compile_options(clos_scale_mix_bench PRIVATE -O2 -Wall -Wextra)
target_include_directories(clos_scale_mix_bench PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${TILEXR_ROOT}/include"
    "${TILEXR_ROOT}/src/include"
    "${TILEXR_INSTALL}/include"
    "${ARCH_DIR}/include"
    "${ARCH_DIR}/include/experiment/runtime"
)

find_library(TILE_COMM_LIB NAMES tile-comm PATHS "${TILEXR_INSTALL}/lib64" "${TILEXR_INSTALL}/lib" REQUIRED)
find_library(TILE_DIAG_LIB NAMES tilexr-diagnostics PATHS "${TILEXR_INSTALL}/lib64" "${TILEXR_INSTALL}/lib" REQUIRED)
find_library(ASCENDCL_LIB NAMES ascendcl PATHS "${ARCH_DIR}/lib64" REQUIRED)
find_library(RUNTIME_LIB NAMES runtime PATHS "${ARCH_DIR}/lib64" REQUIRED)

target_link_libraries(clos_scale_mix_bench PRIVATE
    "${TILE_COMM_LIB}"
    "${TILE_DIAG_LIB}"
    "${ASCENDCL_LIB}"
    "${RUNTIME_LIB}"
    pthread
)
set_target_properties(clos_scale_mix_bench PROPERTIES
    BUILD_RPATH "${TILEXR_INSTALL}/lib64;${TILEXR_INSTALL}/lib;${ARCH_DIR}/lib64"
)
add_dependencies(clos_scale_mix_bench clos_scale_mix_kernel)
