"""Build and check one-chip SST cases with fixed GM addresses and inputs."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile
import yaml

from minidemo_remote import ARCHIVE, manifest_levels, prepare_case, write_json
from minidemo_check import observe
from sst_green_image import run_image


PROBES = {
    "queue-native": (1, 0, 16),
    "queue-mte": (1, 1, 16),
    "jetty-32": (2, 0, 2048),
    "jetty-2": (2, 1, 2048),
    "sdma-disabled": (3, 1, 4),
    "write-unsplit": (4, 0, 16),
    "write-split": (4, 1, 16),
    "cq-gm": (4, 2, 16),
    "sq-unbatched": (5, 0, 20),
    "sq-batched": (5, 1, 20),
}
RESULT_ADDRESS = 0x100000200
STATE_ADDRESS = 0x1B0005000
PEER_WINDOW = 0x200002600
CHIP_STRIDE = 0x2000000000


def compile_object(work, kind, mode):
    source_code = Path(__file__).with_name("minidemo_aicore.cpp")
    shutil.copyfile(source_code, work / source_code.name)
    existing = Path("/opt/tilexr-sst-08f501a0-lr8-sim-split1.P9yM1g9z/source")
    for relative in ("include", "src/collectives/kernels", "src/include"):
        source = existing / relative
        if source.is_dir():
            shutil.copytree(source, work / "source" / relative)
    with ZipFile(ARCHIVE) as archive:
        artifact = json.loads(archive.read("cases/split-write-1/8p-qualified/cmake-artifact.json"))
    compiler, linker = artifact["commands"]
    compiler = [arg for arg in compiler
                if not arg.startswith("-DTILEXR_ALLTOALL_A5_SIM_")]
    source_index = compiler.index("-c") + 1
    compiler[source_index] = "/work/minidemo_aicore.cpp"
    compiler[compiler.index("-o") + 1] = "/work/probe.rel.o"
    compiler.extend([f"-DPROBE_KIND={kind}", f"-DPROBE_MODE={0 if kind >= 4 else mode}",
                     f"-DTILEXR_ALLTOALL_A5_SIM_MTE_QUEUE_STATE={1 if kind >= 4 else mode}"])
    if kind == 4:
        compiler.extend([f"-DTILEXR_ALLTOALL_A5_SIM_SPLIT_UDMA_WRITES={int(mode != 0)}",
                         f"-DTILEXR_ALLTOALL_A5_SIM_CQ_GM_DOORBELL={int(mode == 2)}"])
    if kind == 5:
        compiler.extend(["-DTILEXR_ALLTOALL_A5_SIM_SPLIT_UDMA_WRITES=1",
                         f"-DTILEXR_ALLTOALL_A5_SIM_SPLIT_SQ_FETCH={mode}"])
    linker = ["/work/probe.rel.o" if arg.endswith("_sst_rel.o") else arg for arg in linker]
    linker[linker.index("-o") + 1] = "/work/case/probe.o"
    write_json(work / "compile.json", {"compiler": compiler, "linker": linker})
    for label, command in (("compile", compiler), ("link", linker)):
        code, _ = run_image(work, command, work / (label + ".log"), 90)
        if code:
            raise ValueError(f"{label} exit {code}: " + (work / (label + ".log")).read_text(errors="replace")[-450:])


def materialize(work, kind, report_size):
    suite = work / "case"
    group, suite_name = ("sq-fetch-1", "16p-suite") if kind == 5 else ("split-write-1", "8p-suite")
    with ZipFile(ARCHIVE) as archive:
        prepare_case(archive, {"name": group}, suite_name, work)
    (work / suite_name).rename(suite)
    manifest_levels(suite)
    chips = 2 if kind >= 4 else 1
    for path in (suite / "v310_config").rglob("*.yml"):
        updated = re.sub(r"(?m)^(\s*chip_num:[ \t]*)[0-9]+", rf"\g<1>{chips}", path.read_text())
        path.write_text(updated)
    if chips == 1:
        shutil.rmtree(suite / "input_bin")
    shutil.rmtree(suite / "kernel")
    shutil.rmtree(suite / "golden")
    layout = {
        "gm_size": 137438953472, "sys_va_base_addr": 0,
        "ub_base_addr": 0x80000, "stack_base_addr": 0x100000,
        "param_base_addr": 0x80000000, "block_dim": 1, "subblock_dim": 1,
        "kernel_file": "/work/case/probe.o", "vec_func": "tilexr_sst_minidemo",
        "bin_param": {"addr": 0x40000000, "size": 0xA00000},
        "kernel_param": {},
        "output_param": {"probeResult": {"addr": RESULT_ADDRESS, "size": 2048 if report_size == 2048 else 512}},
    }
    initial = {"initial_result": (RESULT_ADDRESS, b"\xcc" * (2048 if report_size == 2048 else 512))}
    if kind == 1:
        initial["queue_state"] = (STATE_ADDRESS, struct.pack("<16I", 0, *([0x5A5A5A5A] * 15)))
    if kind == 3:
        initial["comm_args"] = (0x2FF000000, bytes(529944))
    for index, (name, (address, blob)) in enumerate(initial.items()):
        (suite / (name + ".bin")).write_bytes(blob)
        layout["kernel_param"]["load_" + name] = {
            "value": address, "param_offset": str(32 + index * 8), "param_type": "11",
            "input_bin": f"/work/case/{name}.bin",
        }
    workload = {"workload_config": {"chip0": layout}}
    if kind >= 4:
        original = yaml.safe_load((suite / "workload.yml").read_text())["workload_config"]
        workload["workload_config"] = {}
        sender = 1 if kind == 4 else 0
        peer = 1 - sender
        for rank in range(chips):
            name = f"chip{rank}"
            config = {**original[name], "kernel_file": layout["kernel_file"], "vec_func": layout["vec_func"],
                      "block_dim": 1, "subblock_dim": 1}
            config["kernel_param"] = {
                key: {**value, "input_bin": value["input_bin"].replace(f"/work/{suite_name}/", "/work/case/")}
                for key, value in original[name]["kernel_param"].items()
                if "input_bin" in value
            }
            next_offset = max(int(value["param_offset"]) for value in config["kernel_param"].values()) + 8
            config["kernel_param"]["load_initial_result"] = {
                **layout["kernel_param"]["load_initial_result"], "param_offset": str(next_offset),
                "value": rank * CHIP_STRIDE + RESULT_ADDRESS
            }
            if rank == peer:
                if kind == 4:
                    window = PEER_WINDOW
                else:
                    window = original[name]["kernel_param"]["arg_24"]["value"]
                config["output_param"] = {"peerPayload": {"addr": window, "size": 1024}}
            else:
                config["output_param"] = {"probeResult": {"addr": rank * CHIP_STRIDE + RESULT_ADDRESS, "size": 512}}
            workload["workload_config"][name] = config
        for rank in range(chips, len(original)):
            shutil.rmtree(suite / "input_bin" / f"rank{rank}", ignore_errors=True)
        input_key = "inputGM" if kind == 4 else "arg_24"
        fixed_input = Path(workload["workload_config"][f"chip{sender}"]["kernel_param"][input_key]["input_bin"])
        fixed_input = suite / fixed_input.relative_to("/work/case")
        if kind == 4:
            golden = fixed_input.read_bytes()[:516]
        else:
            golden = bytes(range(1, 41))
            with fixed_input.open("r+b") as source:
                source.write(golden)
        (suite / "payload.golden").write_bytes(golden)
    for path in (suite / "workload.yml", suite / "v310_config/workload_config.yml"):
        write_json(path, workload)
    for filename in ("case_tools.py", "execution_adapter.py", "manifest.json", "scenario.json",
                     "production_provenance.json", "validation_summary.json", "queue_state_probe.py"):
        (suite / filename).unlink(missing_ok=True)
    return suite


def analyze(suite, report_size):
    result = {}
    for path in sorted((suite / "bin").glob("*probeResult.bin")):
        with path.open("rb") as stream:
            pages = {}
            for record in iter(lambda: stream.read(520), b""):
                if len(record) != 520:
                    raise ValueError("Invalid addressed dump record")
                pages[struct.unpack_from("<Q", record)[0]] = record[8:]
        try:
            data = b"".join(pages[RESULT_ADDRESS + i] for i in range(0, report_size, 512))[:report_size]
        except KeyError:
            continue
        if data == b"\xcc" * len(data):
            continue
        if report_size == 2048:
            result[path.name] = [i for i in range(32) if data[i*64:(i+1)*64] != b"\xa5" * 64]
        else:
            result[path.name] = list(struct.unpack("<" + "I" * (report_size // 4), data))
    return result


def run_probe(name):
    work = Path(tempfile.mkdtemp(prefix=f"tilexr-sst-demo-{name}-", dir="/opt"))
    result = {"name": name, "bind": str(work)}
    try:
        kind, mode, report_size = PROBES[name]
        result["chips"] = 2 if kind >= 4 else 1
        suite = materialize(work, kind, report_size)
        compile_object(work, kind, mode)
        result["object_sha256"] = hashlib.sha256((suite / "probe.o").read_bytes()).hexdigest()
        command = ["/bin/bash", "-lc", "source /opt/sim/cann-env.sh && source /opt/sim/sst-env.sh && "
                   "cd /work/case && exec sst -n 8 ./test_UBusSim.py"]
        result["exit"], result["launcher"] = run_image(work, command, suite / "sim.log", 130)
        semantic = {1: "queue", 2: "jetty", 3: "sdma", 4: "udma", 5: "sq"}[kind]
        try:
            result["observed"] = observe(suite, {"kind": semantic})
        except KeyError as missing:
            result["missing_dump_address"] = str(missing)
            result["observed"] = analyze(suite, report_size)
        if result["exit"]:
            result["tail"] = (suite / "sim.log").read_text(errors="replace").splitlines()[-3:]
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        result["error"] = str(error)[-500:]
    write_json(work / "probe-result.json", result)
    return result


if __name__ == "__main__":
    print(json.dumps(run_probe(json.loads(Path(sys.argv[1]).read_text())["probe"]), separators=(",", ":")))
