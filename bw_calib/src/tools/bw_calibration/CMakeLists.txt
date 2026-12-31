# Copyright (c) 2026 TileXR Project.
#
# 功能：构建离线带宽标定 Host 程序（C++14）与纯 AICore MIX ELF（dav-3510），不嵌入内核二进制。
# 调用关系：bisheng 编译 bw_calibration_kernel.cpp 为独立 ELF，Host 经 ACL Binary API 加载执行。
# 边界：本工程仅生成离线标定可执行程序与设备 ELF，不嵌入内核二进制，也不自动运行测试。

cmake_minimum_required(VERSION 3.16)
project(TileXRBwCalibration LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 14)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

set(TILEXR_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." CACHE PATH "TileXR 仓库根目录")
set(TILEXR_BW_NPU_ARCH "dav-3510" CACHE STRING "目标 NPU 架构")
set(CANN "$ENV{ASCEND_HOME_PATH}")
if(NOT CANN)
    set(CANN "/usr/local/Ascend/cann")
endif()

string(TOLOWER "${CMAKE_SYSTEM_PROCESSOR}" HOST_ARCH)
if(HOST_ARCH MATCHES "^(amd64|x86_64)$")
    set(HOST_ARCH x86_64)
elseif(HOST_ARCH MATCHES "^(arm64|aarch64)$")
    set(HOST_ARCH aarch64)
else()
    message(FATAL_ERROR "不支持的宿主机架构: ${CMAKE_SYSTEM_PROCESSOR}")
endif()

set(PLATFORM "${CANN}/${HOST_ARCH}-linux")
find_program(BISHENG bisheng
    HINTS "${CANN}/compiler/ccec_compiler/bin" "${CANN}/tools/bisheng_compiler/bin"
    REQUIRED)
find_library(ACL ascendcl HINTS "${CANN}/lib64" "${PLATFORM}/lib64" REQUIRED)

set(KERNEL_INCLUDES
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${TILEXR_ROOT}/include"
    "${CANN}/compiler/tikcpp"
    "${CANN}/compiler/tikcpp/tikcfw"
    "${CANN}/compiler/tikcpp/tikcfw/impl"
    "${CANN}/compiler/tikcpp/tikcfw/interface"
    "${PLATFORM}/tikcpp"
    "${PLATFORM}/tikcpp/tikcfw"
    "${PLATFORM}/tikcpp/tikcfw/impl"
    "${PLATFORM}/tikcpp/tikcfw/interface"
    "${PLATFORM}/include"
    "${PLATFORM}/include/ascendc/basic_api"
    "${PLATFORM}/include/ascendc/basic_api/interface"
    "${PLATFORM}/pkg_inc"
    "${PLATFORM}/pkg_inc/runtime"
)
set(KERNEL_INCLUDE_FLAGS)
foreach(INC IN LISTS KERNEL_INCLUDES)
    list(APPEND KERNEL_INCLUDE_FLAGS "-I${INC}")
endforeach()

set(CALIB_KERNEL_OBJ "${CMAKE_CURRENT_BINARY_DIR}/bw_calibration_kernel.o")
add_custom_command(
    OUTPUT "${CALIB_KERNEL_OBJ}"
    COMMAND "${BISHENG}"
        -O2 -x asc --npu-arch=${TILEXR_BW_NPU_ARCH} --cce-aicore-only -std=gnu++17
        ${KERNEL_INCLUDE_FLAGS}
        -c "${CMAKE_CURRENT_SOURCE_DIR}/bw_calibration_kernel.cpp"
        -o "${CALIB_KERNEL_OBJ}"
    DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/bw_calibration_kernel.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/calib_abi.h"
        "${TILEXR_ROOT}/include/tilexr/comm/device/bw_limiter.h"
    VERBATIM
    COMMENT "编译 TileXR 离线带宽标定 MIX 内核"
)
add_custom_target(bw_calibration_kernel ALL DEPENDS "${CALIB_KERNEL_OBJ}")

add_executable(tilexr_bw_calibrate
    "${CMAKE_CURRENT_SOURCE_DIR}/bw_calibration.cpp"
)
target_include_directories(tilexr_bw_calibrate PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${TILEXR_ROOT}/include"
    "${PLATFORM}/include"
)
target_compile_options(tilexr_bw_calibrate PRIVATE -O2 -Wall -Wextra -Werror)
target_link_libraries(tilexr_bw_calibrate PRIVATE "${ACL}")
add_dependencies(tilexr_bw_calibrate bw_calibration_kernel)
