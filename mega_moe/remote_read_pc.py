#!/usr/bin/env python3
"""用原 Pod 构建的 CANN 工具检查 kernel ELF，并定位已记录的 AIV PC。"""
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/mega-moe-59264a68-0f6015e4")
BUILD = ROOT / "build-off"
OBJDIR = BUILD / "tools/urma_coalesce_bench"
INSTALLED = ROOT / "install-off/lib/tilexr/kernels/tilexr_urma_coalesce.o"
LINKED = OBJDIR / "tilexr_urma_coalesce.o"
DIGEST = sys.argv[2] if len(sys.argv) > 2 else "f58894af3389540fff1e834abd2e306ffeea32c9b4a74af790379907348c71b6"
SYMBOL = "tilexr_urma_coalesce"
PC_OFFSET = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x9000
CANN = Path("/usr/local/Ascend/cann-9.2.0")


def call(args, cwd=None, seconds=12):
    return subprocess.run([str(a) for a in args], cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace", timeout=seconds)


def inspect(path):
    p = call(["readelf", "-W", "-S", "-s", path])
    if p.returncode:
        raise RuntimeError("READELF_FAILED")
    section = re.search(r"\[\s*\d+\]\s+\.text\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", p.stdout, re.I)
    symbol = re.search(r"^\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+.*\s" + SYMBOL + r"\s*$", p.stdout, re.M | re.I)
    if not section or not symbol:
        raise RuntimeError("TEXT_OR_ENTRY_SYMBOL_UNAVAILABLE")
    addr, offset, size = [int(x, 16) for x in section.groups()]
    content = path.read_bytes()[offset:offset + size]
    if len(content) != size:
        raise RuntimeError("TEXT_RANGE_INVALID")
    entry_address, entry_size = int(symbol[1], 16), int(symbol[2])
    start = entry_address - addr
    if start < 0 or start + entry_size > size:
        raise RuntimeError("ENTRY_SYMBOL_OUTSIDE_TEXT")
    info = {"text_address": addr, "text_size": size, "text_sha256": hashlib.sha256(content).hexdigest(),
            "entry_address": entry_address, "entry_size": entry_size,
            "entry_code_sha256": hashlib.sha256(content[start:start + entry_size]).hexdigest(),
            "has_debug_line": bool(re.search(r"\s\.(?:z?debug_line)\s", p.stdout))}
    return info, content


def tools(names):
    roots = (CANN / "bin", CANN / "compiler/ccec_compiler/bin", CANN / "tools/ccec_compiler/bin",
             CANN / "aarch64-linux/bin", CANN / "toolkit/toolchain/bin")
    found = list(dict.fromkeys(str(root / name) for root in roots for name in names if (root / name).is_file()))
    return found + [p for name in names if (p := shutil.which(name)) and p not in found]


def locations(path, pc):
    for addr2line in tools(("llvm-addr2line", "ccec-addr2line", "addr2line")):
        r = call([addr2line, "-f", "-C", "-i", "-e", path, hex(pc)])
        if r.returncode == 0 and re.search(r"\.\w+:[1-9]\d*", r.stdout):
            return {"tool": addr2line, "lines": r.stdout.splitlines()[:10]}
    r = call(["readelf", "-W", "--debug-dump=decodedline", path], seconds=20)
    if r.returncode == 0:
        records = re.findall(r"^\s*(\S+\.(?:cpp|h|hpp))\s+(\d+)\s+(0x[0-9a-f]+|0)\b", r.stdout, re.M | re.I)
        exact = [{"file": name, "line": int(line)} for name, line, address in records if int(address, 0) == pc]
        if exact:
            return {"tool": "readelf --debug-dump=decodedline", "records": exact[:6]}
    return None


def disassemble(path, pc):
    attempts = []
    for tool in tools(("llvm-objdump", "ccec-objdump", "objdump")):
        r = call([tool, "-d", "--start-address=" + hex(max(0, pc - 32)),
                  "--stop-address=" + hex(pc + 48), path])
        instructions = [line.strip()[:220] for line in r.stdout.splitlines() if re.match(r"^\s*[0-9a-f]+:", line)]
        attempts.append({"tool": tool, "exit": r.returncode, "instructions": len(instructions)})
        for index, instruction in enumerate(instructions):
            if r.returncode == 0 and re.match(rf"^0*{pc:x}:", instruction, re.I):
                return {"tool": tool, "fault_pc_instruction": instruction,
                        "instructions": instructions[max(0, index - 3):index + 4], "attempts": attempts}
    return {"attempts": attempts}


def recorded_command(target, marker, required_option):
    makefile = OBJDIR / "CMakeFiles" / (target + ".dir") / "build.make"
    matches = [line.strip() for line in makefile.read_text().splitlines()
               if line.startswith("\t") and marker in line and required_option in line and line.strip().startswith("cd ")]
    if len(matches) != 1:
        raise RuntimeError("BUILD_COMMAND_NOT_UNIQUE")
    cwd, command = matches[0].split(" && ", 1)
    references = re.findall(r"\$\((CCE_[A-Z_]+)\)", command)
    if references:
        flags = dict(re.findall(r"^(CCE_[A-Z_]+)[ \t]*=[ \t]*(.*)$",
                                (makefile.parent / "flags.make").read_text(), re.M))
        if any(name not in flags for name in references):
            raise RuntimeError("ORIGINAL_CCE_FLAGS_UNAVAILABLE")
        command = re.sub(r"\$\((CCE_[A-Z_]+)\)", lambda match: flags[match[1]], command)
    if "$" in command:
        raise RuntimeError("UNRESOLVED_BUILD_VARIABLE")
    argv = shlex.split(command)
    if not Path(argv[0]).is_absolute() or (CANN.resolve() not in Path(argv[0]).resolve().parents):
        raise RuntimeError("EXPECTED_CANN_COMPILER_OR_LINKER")
    return shlex.split(cwd)[1], argv


def build_debug(report, flag):
    directory = Path(tempfile.mkdtemp(prefix="read-pc-", dir=BUILD))
    report["debug_output_dir"] = str(directory)
    cwd, argv = recorded_command("tilexr_urma_coalesce_cc", "kernel.cpp", " -c ")
    output_index = argv.index("-o") + 1
    object_path = Path(cwd) / argv[output_index]
    if not object_path.is_file():
        raise RuntimeError("ORIGINAL_COMPILE_OBJECT_UNAVAILABLE")
    debug_obj = directory / "kernel.debug.o"
    argv[output_index] = str(debug_obj)
    compile_args = [value for value in argv if value != "-g0"] + [flag]
    compiler = call([argv[0], "--version"])
    report["compiler"] = {"path": argv[0], "version": compiler.stdout.splitlines()[:2]}
    r = call(compile_args, cwd, 70)
    (directory / "compile-command.txt").write_text(shlex.join(compile_args) + "\n")
    (directory / "compile.log").write_text(r.stdout)
    report["debug_compile_exit"] = r.returncode
    if r.returncode != 0:
        report["debug_compile_error_types"] = re.findall(r"(?:error|fatal error):\s*([^\n]{0,160})", r.stdout)[:4]
        return None
    cwd, argv = recorded_command("tilexr_urma_coalesce_kernel", "-m aicorelinux", " -o ")
    debug_linked = directory / "tilexr_urma_coalesce.debug.o"
    argv[argv.index("-o") + 1] = str(debug_linked)
    indices = [i for i, value in enumerate(argv) if value.endswith("/kernel.cpp.o")]
    if len(indices) != 1 or (Path(cwd) / argv[indices[0]]).resolve() != object_path.resolve():
        raise RuntimeError("ORIGINAL_LINK_INPUT_MISMATCH")
    argv[indices[0]] = str(debug_obj)
    r = call(argv, cwd, 30)
    (directory / "link-command.txt").write_text(shlex.join(argv) + "\n")
    (directory / "link.log").write_text(r.stdout)
    report["debug_link_exit"] = r.returncode
    return debug_linked if r.returncode == 0 else None


def main():
    report = {"pc_offset": hex(PC_OFFSET), "status": "NO_VALID_SOURCE_LOCATION"}
    try:
        report["installed_sha256"] = hashlib.sha256(INSTALLED.read_bytes()).hexdigest()
        report["build_output_sha256"] = hashlib.sha256(LINKED.read_bytes()).hexdigest()
        if report["installed_sha256"] != DIGEST or report["build_output_sha256"] != DIGEST:
            raise RuntimeError("KERNEL_ARTIFACT_HASH_MISMATCH")
        original, original_text = inspect(INSTALLED)
        report["installed_elf"] = original
        if original["text_address"] != original["entry_address"]:
            raise RuntimeError("PC_BASE_AMBIGUOUS_TEXT_VS_ENTRY")
        pc = original["entry_address"] + PC_OFFSET
        report["elf_pc"] = hex(pc)
        if PC_OFFSET >= original["text_size"]:
            raise RuntimeError("PC_OFFSET_OUTSIDE_TEXT")
        report["pc_in_entry_symbol"] = PC_OFFSET < original["entry_size"]
        report["disassembly"] = disassemble(INSTALLED, pc)
        location = locations(INSTALLED, pc) if original["has_debug_line"] else None
        if location is None:
            builds = []
            full_debug = BUILD / "read-pc-d2rw9b32/tilexr_urma_coalesce.debug.o"
            if full_debug.is_file():
                builds.append(("-g", full_debug, {}))
            report["debug_variants"] = []
            line_tables = {}
            builds.append(("-gline-tables-only", build_debug(line_tables, "-gline-tables-only"), line_tables))
            fields = ("text_address", "entry_address", "entry_size", "entry_code_sha256")
            for flag, debug, attempt in builds:
                attempt["flag"] = flag
                report["debug_variants"].append(attempt)
                if debug is None:
                    continue
                info, debug_text = inspect(debug)
                attempt["elf"] = info
                attempt["exact_text_match"] = debug_text == original_text
                attempt["entire_loaded_text_matches_prefix"] = debug_text.startswith(original_text)
                attempt["entry_address_size_and_bytes_match"] = all(info[key] == original[key] for key in fields)
                attempt["difference_offsets_in_text"] = [hex(i) for i, (a, b) in
                                                         enumerate(zip(original_text, debug_text)) if a != b][:8]
                if attempt["entire_loaded_text_matches_prefix"] and attempt["entry_address_size_and_bytes_match"]:
                    location = locations(debug, pc)
                    if location is not None:
                        location["debug_flag"] = flag
                        break
        if location is not None:
            report.update(status="SOURCE_LOCATION_FOUND", source_location=location)
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        if isinstance(exc, RuntimeError):
            report["reason"] = str(exc)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
