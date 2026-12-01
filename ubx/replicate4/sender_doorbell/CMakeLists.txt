cmake_minimum_required(VERSION 3.20)
project(ubx_sender_doorbell LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
include("${BASE}/cmake/AscendToolchain.cmake")
find_library(CANN_ACL ascendcl PATHS "${CANN}/lib64" "${PLATFORM}/lib64" NO_DEFAULT_PATH REQUIRED)
add_executable(bench host.cpp)
target_include_directories(bench PRIVATE ${CANN_INCLUDES} "${BASE}/include" "${BASE}/third_party/TileXR/include")
target_link_libraries(bench PRIVATE "${CANN_RUNTIME}" "${CANN_ACL}")

foreach(variant IN ITEMS base copy)
    if(variant STREQUAL "base")
        set(release "${BASE}")
    else()
        set(release "${COPY}")
    endif()
    set(flags "-I${release}/include" "-I${release}/third_party/TileXR/include")
    foreach(directory IN LISTS CANN_INCLUDES)
        list(APPEND flags "-I${directory}")
    endforeach()
    add_custom_command(OUTPUT "${CMAKE_BINARY_DIR}/${variant}.o"
        COMMAND "${BISHENG}" -O2 -xcce -std=gnu++17 --cce-aicore-only --cce-aicore-arch=dav-c310-vec
            -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000
            -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform
            -mllvm -cce-aicore-dcci-insert-for-scalar=false -DTILEXR_RDMA_DEBUG=0 ${flags}
            -c "${CMAKE_CURRENT_SOURCE_DIR}/${variant}.cpp" -o "${variant}_rel.o"
        COMMAND "${AICORE_LINKER}" -m aicorelinux -Ttext=0 "${variant}_rel.o"
            --static --allow-multiple-definition -o "${variant}.o"
        DEPENDS "${variant}.cpp" VERBATIM)
    add_custom_target(kernel_${variant} ALL DEPENDS "${CMAKE_BINARY_DIR}/${variant}.o")
endforeach()
