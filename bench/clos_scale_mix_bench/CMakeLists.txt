cmake_minimum_required(VERSION 3.18)
project(ClosScaleMixBench LANGUAGES CXX)

set(TILEXR_ROOT "" CACHE PATH "TileXR source root")
set(TILEXR_INSTALL "" CACHE PATH "TileXR install prefix")
set(ASCEND_HOME_PATH "$ENV{ASCEND_HOME_PATH}" CACHE PATH "CANN install root")

if(NOT TILEXR_ROOT)
    message(FATAL_ERROR "Please set -DTILEXR_ROOT=/path/to/TileXR")
endif()

find_program(BISHENG_EXECUTABLE bisheng HINTS
    "${ASCEND_HOME_PATH}/bin"
    "${ASCEND_HOME_PATH}/tools/bisheng_compiler/bin"
    REQUIRED)

include("${TILEXR_ROOT}/src/cmake/TileXRAicoreKernel.cmake")

set(platform "${ASCEND_HOME_PATH}/${CMAKE_SYSTEM_PROCESSOR}-linux")
set(cann_includes
    "${ASCEND_HOME_PATH}/compiler/tikcpp"
    "${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw"
    "${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw/interface"
    "${ASCEND_HOME_PATH}/compiler/tikcpp/tikcfw/impl"
    "${platform}/ascendc/include"
    "${platform}/asc/include"
    "${platform}/include"
    "${platform}/pkg_inc"
    "${platform}/pkg_inc/runtime")
foreach(directory IN LISTS cann_includes)
    list(APPEND kernel_cann_includes "-I${directory}")
endforeach()

file(GLOB_RECURSE comm_headers CONFIGURE_DEPENDS "${TILEXR_ROOT}/include/tilexr/comm/*.h")

set(kernel_bin "${CMAKE_CURRENT_BINARY_DIR}/clos_scale_mix_kernel.o")
tilexr_add_aicore_kernel(clos_scale_mix_device
    SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/device/kernel.cpp"
    BINARY "${kernel_bin}"
    OPTIONS -xcce -O2 --cce-auto-sync --cce-aicore-arch=dav-c310-vec
        -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000
        -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false
    INCLUDES "-I${CMAKE_CURRENT_SOURCE_DIR}" "-I${TILEXR_ROOT}/include" ${kernel_cann_includes}
    DEPENDS abi.h ${comm_headers})

if(TILEXR_INSTALL)
    find_package(Threads REQUIRED)
    find_library(TILE_COMM tile-comm HINTS "${TILEXR_INSTALL}/lib" "${TILEXR_INSTALL}/lib64" REQUIRED)
    find_library(TILE_DIAGNOSTICS tilexr-diagnostics HINTS "${TILEXR_INSTALL}/lib" "${TILEXR_INSTALL}/lib64" REQUIRED)
    find_library(ACL ascendcl HINTS "${ASCEND_HOME_PATH}/lib64" "${platform}/lib64" REQUIRED)
    find_library(RUNTIME runtime HINTS "${ASCEND_HOME_PATH}/lib64" "${platform}/lib64" REQUIRED)

    add_executable(clos_scale_mix_bench
        host/main.cpp
        "${TILEXR_ROOT}/src/comm/tools/socket/tilexr_sock_exchange.cpp")
    target_compile_features(clos_scale_mix_bench PRIVATE cxx_std_17)
    target_compile_options(clos_scale_mix_bench PRIVATE -O2 -Wno-deprecated-declarations)
    target_include_directories(clos_scale_mix_bench PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${TILEXR_ROOT}/include"
        "${TILEXR_ROOT}/src/comm"
        "${TILEXR_ROOT}/3rdparty"
        ${cann_includes})
    target_link_libraries(clos_scale_mix_bench PRIVATE
        "${TILE_COMM}"
        "${TILE_DIAGNOSTICS}"
        "${ACL}"
        "${RUNTIME}"
        Threads::Threads)
    add_dependencies(clos_scale_mix_bench clos_scale_mix_device)
endif()
