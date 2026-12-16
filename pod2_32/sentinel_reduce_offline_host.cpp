// 在指定空闲设备上验证稳定输入的结果，复用现有ACL二进制加载接口。
#include <acl/acl.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

constexpr uint32_t H = 5120, REPEATS = 64;
constexpr uint16_t SENTINEL = 0x7fc0;

void check(aclError code, const char* name) {
    if (code != ACL_SUCCESS) {
        std::fprintf(stderr, "%s failed: %d\n", name, code);
        std::exit(2);
    }
}
#define CHECK(call) check((call), #call)

uint16_t bf16(float value) {
    uint32_t bits;
    std::memcpy(&bits, &value, sizeof(bits));
    return static_cast<uint16_t>(bits >> 16);
}
bool isnan16(uint16_t value) { return (value & 0x7f80) == 0x7f80 && (value & 0x7f) != 0; }

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    CHECK(aclInit(nullptr));
    CHECK(aclrtSetDevice(std::atoi(argv[1])));
    aclrtStream stream = nullptr;
    CHECK(aclrtCreateStream(&stream));
    aclrtBinHandle binary = nullptr;
    aclrtFuncHandle kernel = nullptr;
    CHECK(aclrtBinaryLoadFromFile(argv[2], nullptr, &binary));
    CHECK(aclrtBinaryGetFunction(binary, "sentinel_reduce_offline", &kernel));
    std::vector<uint16_t> input(7 * H), expected(H), output(REPEATS * H);
    uint32_t status[2]{};
    void *device_input = nullptr, *device_output = nullptr, *device_status = nullptr;
    CHECK(aclrtMalloc(&device_input, input.size() * 2, ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK(aclrtMalloc(&device_output, output.size() * 2, ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK(aclrtMalloc(&device_status, sizeof(status), ACL_MEM_MALLOC_HUGE_FIRST));
    int failures = 0;
    for (uint32_t scenario = 0; scenario < 5; ++scenario) {
        for (uint32_t channel = 0; channel < H; ++channel) {
            float sum = 0;
            for (uint32_t slot = 0; slot < 7; ++slot) {
                const int value = static_cast<int>((slot * 7 + channel * 3) % 31) - 15;
                input[slot * H + channel] = bf16(static_cast<float>(value));
                sum += value;
            }
            expected[channel] = bf16(sum);
        }
        uint32_t pending = 63, expected_ready = 63;
        if (scenario == 1)
            for (uint32_t channel = 0; channel < 192; ++channel) input[channel] = SENTINEL;
        if (scenario == 2) { input[255] = SENTINEL; expected_ready = 62; }
        if (scenario == 3) { input[6 * H - 1] = SENTINEL; expected_ready = 31; }
        if (scenario == 4) { input[2 * H + 255] = SENTINEL; pending = expected_ready = 11; }
        CHECK(aclrtMemcpy(device_input, input.size() * 2, input.data(), input.size() * 2, ACL_MEMCPY_HOST_TO_DEVICE));
        CHECK(aclrtMemset(device_output, output.size() * 2, 0, output.size() * 2));
        CHECK(aclrtMemset(device_status, sizeof(status), 0, sizeof(status)));
        struct Args { void* input; void* output; void* status; uint32_t pending; } args{
            device_input, device_output, device_status, pending};
        CHECK(aclrtLaunchKernelWithHostArgs(kernel, 1, stream, nullptr, &args, sizeof(args), nullptr, 0));
        CHECK(aclrtSynchronizeStream(stream));
        CHECK(aclrtMemcpy(status, sizeof(status), device_status, sizeof(status), ACL_MEMCPY_DEVICE_TO_HOST));
        CHECK(aclrtMemcpy(output.data(), output.size() * 2, device_output, output.size() * 2, ACL_MEMCPY_DEVICE_TO_HOST));
        uint32_t finite_mismatch = 0, nan_count = 0, nan_per128[4]{};
        const uint32_t expected_repeats = scenario < 2 ? REPEATS : 0;
        for (uint32_t repeat = 0; repeat < status[1] && repeat < REPEATS; ++repeat)
            for (uint32_t channel = 0; channel < H; ++channel) {
                const uint16_t actual = output[repeat * H + channel];
                const bool wanted_nan = scenario == 1 && channel < 192;
                if (isnan16(actual)) {
                    ++nan_count;
                    if (repeat == 0 && channel < 256) ++nan_per128[channel / 64];
                }
                if (wanted_nan ? !isnan16(actual) : actual != expected[channel]) ++finite_mismatch;
            }
        const bool pass = status[0] == expected_ready && status[1] == expected_repeats && finite_mismatch == 0 &&
            nan_count == (scenario == 1 ? 192 * REPEATS : 0);
        failures += !pass;
        std::printf("{\"stage\":\"SENTINEL_OFFLINE_SCENARIO\",\"scenario\":%u,\"ready\":%u,\"expected_ready\":%u,\"repeats\":%u,\"mismatch\":%u,\"nan\":%u,\"nan_per128_first_packet\":[%u,%u,%u,%u],\"pass\":%s}\n",
            scenario, status[0], expected_ready, status[1], finite_mismatch, nan_count,
            nan_per128[0], nan_per128[1], nan_per128[2], nan_per128[3], pass ? "true" : "false");
    }
    CHECK(aclrtFree(device_input));
    CHECK(aclrtFree(device_output));
    CHECK(aclrtFree(device_status));
    CHECK(aclrtBinaryUnLoad(binary));
    CHECK(aclrtDestroyStream(stream));
    CHECK(aclFinalize());
    return failures ? 1 : 0;
}
