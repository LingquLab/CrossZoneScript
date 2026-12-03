"""Run the published TileXR URMA cases through UniTest against the server 30 build."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys

from unified_validation import IMAGE, git, remote

CANN_ROOT = "/opt/sim/Ascend/cann-9.1.0"
CANN_ENV = "/opt/sim/cann-env.sh"
DRIVER_ROOT = "/usr/local/Ascend/driver"
UBUS = "/opt/sim/plugins/libUBusSimulator.so"
FULL_ASSETS = "/var/lib/tilexr/sst-assets/full/v1/tilexr-full-sst-assets-v1.zip"


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def command(arguments, log, timeout, cwd):
    with log.open("wb") as output:
        subprocess.run([sys.executable, "-B", *map(str, arguments)], cwd=cwd,
                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                       check=True, timeout=timeout)


def controller_checkout(revision):
    candidates = sorted(Path.cwd().glob("tilexr-sst-urma-build-*/source"),
                        key=lambda path: path.stat().st_mtime, reverse=True)
    for checkout in candidates:
        if git(checkout, "rev-parse", "HEAD") == revision:
            return checkout
    raise ValueError("No fixed controller checkout from the URMA build")


def run_case(checkout, work, case_path, settings):
    case = load(case_path)
    name = case_path.stem.removeprefix("alltoall_").removesuffix("_sst")
    ranks = case["world_size"]
    job = work / name
    job.mkdir()
    simulation_timeout = 1200 if ranks > 8 or name == "jetty_peers" else 600
    transport_timeout = simulation_timeout + 300
    prefix = f"/work/{work.name}-{name}"
    output = prefix + "-qualified"
    environment = prefix + "-environment"
    suite = prefix + "-suite"
    common = dict(settings, output=output, kernel_name=case["variant"], stage_profiling=0,
                  sim_variant="sim-split1", rank_size=ranks, elements_per_peer=case["elements_per_peer"],
                  threads=min(ranks, 32), timeout=transport_timeout, simulation_timeout=simulation_timeout)
    for stage, parameters in (
            ("verify", dict(cmake_build_dir="/work/build", cmake_build_log="/work/receipts/build.log")),
            ("abi", {}),
            ("inspect", dict(library_dir=str(Path(UBUS).parent).replace("\\", "/"),
                             inspection_output=environment))):
        arguments = [checkout / "scripts/run_alltoall_sim_kernel.py", stage]
        for key, value in dict(common, **parameters).items():
            arguments += ["--" + key.replace("_", "-"), value]
        arguments += ["--local-output", job / f"{stage}-report"]
        command(arguments, job / f"{stage}.log", 420, checkout)

    request = load(job / "verify-report/request.json")
    request["environment_report"] = environment
    save(job / "request.json", request)
    save(job / "sst.json", dict(
        schema="tilexr.unitest.sst.v1", tool_checkout=str(checkout), tool_commit=settings["runtime_commit"],
        request_file=str(job / "request.json"), inventory=str(settings["inventory"]),
        build_report=str(job / "verify-report"), abi_report=str(job / "abi-report"),
        suite_output=suite, rank_size=ranks, threads=common["threads"],
        simulation_timeout=simulation_timeout, timeout=transport_timeout))
    command(["-m", "tools.unitest.controller", "--case", case_path, "--mode", "single", "--target", "sst",
             "--no-profiling", "--sim-config", job / "sst.json", "--output-dir", job / "unitest"],
            job / "controller.log", 2 * (transport_timeout + 90), checkout)
    report = load(job / "unitest/result.json")
    evidence = report["tool_result"]["sst_result"]
    assert report["status"] == report["operator_result"]["status"] == "passed"
    assert list(report["phases"]) == ["prepare", "run"]
    assert evidence["runtime_commit"] == settings["runtime_commit"]
    assert evidence["validation"]["rank_count"] == ranks
    assert evidence["validation"]["guards"] == "passed"
    assert evidence["validation"]["kernel_status"] == "zero"
    assert evidence["loaded_libraries"]["state"] == "sst_library_mappings_verified"
    return dict(ranks=ranks, simulated_us=evidence["simulated_us"], entry=evidence["kernel"]["entry"],
                sha256=evidence["kernel"]["sha256"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = load(parser.parse_args().args_file)
    revision, bind = options["revision"], options["bind"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or not re.fullmatch(r"/opt/tilexr-unified-urma-build\.[A-Za-z0-9]+", bind):
        parser.error("Provide the fixed candidate revision and its URMA build bind")
    os.environ["MSYS2_ARG_CONV_EXCL"] = "*"
    checkout = controller_checkout(revision)
    work = Path.cwd().resolve() / ("urma-matrix-" + secrets.token_hex(5))
    work.mkdir()
    inventory = work / "inventory.json"
    save(inventory, {"version": 1, "clusters": {"sst30": {"user": "root", "hosts": [
        {"name": "server30", "address": "green-sst-30"}]}}})
    cases = sorted(path for path in (checkout / "tools/unitest/cases").glob("alltoall_*_sst.json")
                   if not path.name.startswith("alltoall_memory_"))
    assert len(cases) == 19
    if selected := options.get("cases"):
        case_names = {path.stem.removeprefix("alltoall_").removesuffix("_sst") for path in cases}
        if not set(selected) <= case_names:
            parser.error("Unknown URMA use case")
        cases = [path for path in cases if path.stem.removeprefix("alltoall_").removesuffix("_sst") in selected]
    name = "tilexr-unified-" + work.name
    container = ""
    failed = {}
    passed = {}
    stage = "preflight"
    cleaned = False
    with (work / "ssh.log").open("ab") as log:
        try:
            condition = shlex.join(["test", "-f", bind + "/receipts/build.log"])
            remote(condition + " && " + shlex.join(["test", "-f", bind + "/source-lock/SOURCE_LOCK.json"]),
                   log, 30)
            hostname = remote("hostname -s", log, 30).decode().strip()
            if any(case.name == "alltoall_full_sst.json" for case in cases):
                copy = shlex.join(["cp", FULL_ASSETS, bind + "/full-assets.zip"])
                remote(copy, log, 60)
            stage = "container"
            container = remote(shlex.join([
                "docker", "run", "-dt", "--name", name, "--runtime=ascend", "--network", "none",
                "--ipc=shareable", "--shm-size=4g", "--ulimit", "nofile=524288:524288", "--mount",
                f"type=bind,src={bind},dst=/work", IMAGE, "bash", "-l"]), log, 60).decode().strip()
            identity = remote(shlex.join(["docker", "inspect", "--format", "{{.Id}} {{.Image}}", container]),
                              log, 30).decode().split()
            assert identity == [container, IMAGE]
            source_lock, cann_hash, ubus_hash = [
                line.split()[0] for line in remote(shlex.join(["docker", "exec", container, "sha256sum",
                    "/work/source-lock/SOURCE_LOCK.json", CANN_ENV, UBUS]), log, 45).decode().splitlines()]
            if any(case.name == "alltoall_full_sst.json" for case in cases):
                stage = "full_asset"
                install = shlex.join(["docker", "exec", container, "python3", "-B",
                    "/work/source/tools/collectives/sst/assets.py", "/work/full-assets.zip", "/work/full-suite-assets"])
                remote(shlex.join(["test", "-f", bind + "/full-suite-assets/manifest.json"]) + " || " + install,
                       log, 90)
            settings = dict(inventory=inventory, cluster="sst30", host="server30", hostname=hostname,
                            container=name, container_id=container, image_id=IMAGE, sources="/work/source-lock",
                            runtime_commit=revision, source_lock_sha256=source_lock, cann_root=CANN_ROOT,
                            cann_env=CANN_ENV, cann_env_sha256=cann_hash, driver_root=DRIVER_ROOT,
                            ubus_library=UBUS, ubus_sha256=ubus_hash)
            for case in cases:
                stage = case.stem.removeprefix("alltoall_").removesuffix("_sst")
                try:
                    passed[stage] = run_case(checkout, work, case, settings)
                except (AssertionError, ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
                    failed[stage] = type(error).__name__
                    if isinstance(error, subprocess.CalledProcessError):
                        # Preserve which maintained stage failed, without exporting its local paths or logs.
                        failed[stage] = (Path(str(error.cmd[-1])).name if "--local-output" in error.cmd
                                         else "controller") + f" exit={error.returncode}"
                save(work / "progress.json", dict(revision=revision, passed=passed, failed=failed))
        except (AssertionError, ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
            failed[stage] = type(error).__name__
        finally:
            if container:
                try:
                    remote(shlex.join(["docker", "rm", "-f", container]), log, 60)
                    cleaned = True
                except (OSError, subprocess.SubprocessError):
                    failed["cleanup"] = "container_removal_unverified"

    result = dict(revision=revision, bind=bind, controller_receipts=work.name,
                  passed=len(passed), failed=failed, container_removed=cleaned, cases=passed)
    save(work / "acceptance.json", result)
    if failed or not cleaned or len(passed) != len(cases):
        error = dict(result)
        error["cases"] = list(passed)
        print(json.dumps(error), file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
