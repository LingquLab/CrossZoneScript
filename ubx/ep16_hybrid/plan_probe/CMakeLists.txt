cmake_minimum_required(VERSION 3.20)
project(ep16_plan_probe LANGUAGES CXX)
include("${RELEASE}/cmake/AscendToolchain.cmake")
set(INCLUDES "${RELEASE}/include" "${RELEASE}/third_party/TileXR/include" ${CANN_INCLUDES})
set(FLAGS)
foreach(path IN LISTS INCLUDES)
  list(APPEND FLAGS "-I${path}")
endforeach()
add_custom_command(OUTPUT "${CMAKE_BINARY_DIR}/probe.o"
  COMMAND "${BISHENG}" -O2 -xcce -std=gnu++17 --cce-aicore-only --cce-aicore-arch=dav-c310-vec
    -mllvm -cce-aicore-stack-size=0x8000 -mllvm -cce-aicore-function-stack-size=0x8000
    -mllvm -cce-aicore-record-overflow=true -mllvm -cce-aicore-addr-transform
    -mllvm -cce-aicore-dcci-insert-for-scalar=false ${FLAGS}
    -DUBX_EP_SIZE=16 -DTILEXR_RDMA_DEBUG=0 -c "${CMAKE_SOURCE_DIR}/kernel.cpp" -o probe_rel.o
  COMMAND "${AICORE_LINKER}" -m aicorelinux -Ttext=0 probe_rel.o --static --allow-multiple-definition -o probe.o
  DEPENDS kernel.cpp VERBATIM)
add_custom_target(kernel ALL DEPENDS "${CMAKE_BINARY_DIR}/probe.o")
find_library(CANN_ACL ascendcl PATHS "${CANN}/lib64" "${PLATFORM}/lib64" NO_DEFAULT_PATH REQUIRED)
add_executable(probe host.cpp)
target_include_directories(probe PRIVATE ${INCLUDES})
target_compile_definitions(probe PRIVATE UBX_EP_SIZE=16)
target_link_libraries(probe PRIVATE "${CANN_ACL}" "${CANN_RUNTIME}")
