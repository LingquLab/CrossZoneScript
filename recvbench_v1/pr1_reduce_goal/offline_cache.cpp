// Task-only offline preparation. Never construct Device/Runtime or load a kernel.
#define DJ_DISABLE_GIL 1
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <deep_jit/backend/ascend/backend.hpp>

int main(int argc, char** argv) {
    DJ_HOST_ASSERT(argc == 9);
    const std::filesystem::path library = argv[1], source1 = argv[2], source0 = argv[3];
    const std::string expected_key = argv[4], signature = argv[5], tilexr = argv[7];
    deep_jit::Env env("DG");
    deep_jit::Config config(library, "DG", signature, {library / "include"}, {"deep_gemm/"});
    deep_jit::Ascend backend(env);  // Compiler/linker version commands only.
    deep_jit::ascend::CompilerOptions options{
        .optimize_level = "2", .arch = 3510, .debug_info = false, .dump_asm = false,
        .bisheng_flags = std::vector<std::string>{
            "--cce-aicore-only", "-mllvm", "-enable-hiipu-vf-loop-unroll",
            "-mllvm", "-cce-aicore-dcpreload-args=false"},
        .linker_flags = std::vector<std::string>{"-m", "aicorelinux", "-Ttext", "0", "--no-mmap-output-file"},
        .extra_bisheng_flags = {"--cce-disable-vf-stack-reserved-ubuf", "-std=c++20", "-std=c++17", "-I" + tilexr},
    };
    auto key = [&](const std::string& source, const deep_jit::Config& cfg) {
        deep_jit::Parser parser(cfg.include_dirs, cfg.include_prefixes);
        deep_jit::hash::FNV1a hash;
        hash.update(cfg.extra_signature).update(backend.compiler_info.get_hash());
        options.update_hash(hash);
        return hash.update(options.get_post_hook_hash(cfg)).update(parser.parse_into_hash(source)).get_hex_digest();
    };
    const auto existing_source = deep_jit::read(source1);
    const std::filesystem::path qualified_library = argv[8];
    deep_jit::Config qualified(qualified_library, "DG", signature, {qualified_library / "include"}, {"deep_gemm/"});
    DJ_HOST_ASSERT(key(existing_source, qualified) == expected_key, "Qualified JIT identity differs");
    deep_jit::DiskCache cache({std::filesystem::path(argv[6])});
    deep_jit::json::array_t entries;
    for (const auto& source : {source1, source0}) {
        const auto code = deep_jit::read(source);
        const auto digest = key(code, config);
        auto entry = cache.entry("mega_moe_dispatch_urma", digest);
        if (!entry.hit) {
            backend.compile(code, entry.path, env, config, options);
            entry.commit();
        }
        entries.emplace_back(deep_jit::json::object_t{
            {"key", digest}, {"cache_path", entry.path.string()}});
    }
    std::cout << '\n' << deep_jit::json(deep_jit::json::object_t{
        {"status", "PASS"}, {"scope", "Offline backend compile and official disk-cache publication only"},
        {"existing_key_verified", expected_key}, {"entries", entries},
        {"npu_workload_started", false}}).dump() << '\n';
}
