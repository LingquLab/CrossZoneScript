"""Build and check one-chip SST cases with fixed GM addresses and inputs."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from minidemo_remote import ARCHIVE, manifest_levels, prepare_case, write_json
from sst_green_image import run_image


PROBES = {
    "queue-native": (1, 0, 16),
    "queue-mte": (1, 1, 16),
    "jetty-32": (2, 0, 2048),
    "jetty-2": (2, 1, 2048),
    "sdma-disabled": (3, 1, 4),
}
RESULT_ADDRESS = 0x100000200
STATE_ADDRESS = 0x1B0005000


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
    compiler.extend([f"-DPROBE_KIND={kind}", f"-DPROBE_MODE={mode}",
                     f"-DTILEXR_ALLTOALL_A5_SIM_MTE_QUEUE_STATE={mode}"])
    linker = ["/work/probe.rel.o" if arg.endswith("_sst_rel.o") else arg for arg in linker]
    linker[linker.index("-o") + 1] = "/work/case/probe.o"
    write_json(work / "compile.json", {"compiler": compiler, "linker": linker})
    for label, command in (("compile", compiler), ("link", linker)):
        code, _ = run_image(work, command, work / (label + ".log"), 90)
        if code:
            raise ValueError(f"{label} exit {code}: " + (work / (label + ".log")).read_text(errors="replace")[-450:])


def materialize(work, kind, report_size):
    suite = work / "case"
    with ZipFile(ARCHIVE) as archive:
        prepare_case(archive, {"name": "split-write-1"}, "8p-suite", work)
    (work / "8p-suite").rename(suite)
    manifest_levels(suite)
    config = json.loads((work / "8p-environment/environment.json").read_text())
    for path in suite.rglob("*.yml"):
        relative = path.relative_to(suite)
        if relative.parts[0] == "v310_config":
            import re
            text = path.read_text()
            text = re.sub(r"(?m)^(\s*chip_num:[ \t]*)[0-9]+", r"\g<1>1", text)
            path.write_text(text)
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
    for path in (suite / "workload.yml", suite / "v310_config/workload_config.yml"):
        write_json(path, workload)
    for filename in ("case_tools.py", "execution_adapter.py", "manifest.json", "scenario.json",
                     "production_provenance.json", "validation_summary.json", "queue_state_probe.py"):
        (suite / filename).unlink(missing_ok=True)
    snapshot_path = suite / "environment.snapshot.json"
    snapshot = json.loads(snapshot_path.read_text())
    write_json(snapshot_path, snapshot)
    return suite, config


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
    result = {"name": name, "bind": str(work), "chips": 1}
    try:
        kind, mode, report_size = PROBES[name]
        suite, _ = materialize(work, kind, report_size)
        compile_object(work, kind, mode)
        result["object_sha256"] = hashlib.sha256((suite / "probe.o").read_bytes()).hexdigest()
        command = ["/bin/bash", "-lc", "source /opt/sim/cann-env.sh && source /opt/sim/sst-env.sh && "
                   "cd /work/case && exec sst -n 8 ./test_UBusSim.py"]
        result["exit"], result["launcher"] = run_image(work, command, suite / "sim.log", 130)
        result["observed"] = analyze(suite, report_size)
        if result["exit"]:
            result["tail"] = (suite / "sim.log").read_text(errors="replace").splitlines()[-3:]
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        result["error"] = str(error)[-500:]
    write_json(work / "probe-result.json", result)
    return result


if __name__ == "__main__":
    print(json.dumps(run_probe(json.loads(Path(sys.argv[1]).read_text())["probe"]), separators=(",", ":")))
