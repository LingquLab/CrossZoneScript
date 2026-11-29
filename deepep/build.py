"""Build once on .83; SCP the identical wheel to .86 and audit both installs."""
import concurrent.futures
import json
import pathlib

from common import ARTIFACTS, BASE, HOSTS, SHA, SSH_OPTIONS, digest, emit, remote_python, run, scp, ssh


def main(script_directory=None):
    scripts = pathlib.Path(script_directory) if script_directory else pathlib.Path(__file__).parent
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        for name in ("remote_prepare.py", "remote_build.py", "remote_install.py", "remote_evidence.py"):
            scp(host, scripts / name, BASE + "/ops/" + name, "scp-" + name.replace(".", "-") + "-" + suffix)
    output = remote_python(HOSTS[0], "remote_build.py", "build-node83", 2190)
    report = json.loads(output.strip())
    assert report["built"] and report["revision"] == SHA
    wheel_name = pathlib.PurePosixPath(report["wheel"]).name
    assert wheel_name.endswith(".whl") and report["wheel"] == BASE + "/wheels/" + wheel_name
    wheel = ARTIFACTS / wheel_name
    run(["scp", *SSH_OPTIONS, "root@" + HOSTS[0] + ":" + report["wheel"], str(wheel)], "download-built-wheel", 180)
    assert digest(wheel) == report["wheel_sha256"]
    manifest = ARTIFACTS / "wheel-result.json"
    manifest.write_text(json.dumps(report), encoding="utf-8")
    ssh(HOSTS[1], "mkdir -p " + BASE + "/wheels", "mkdir-wheels-node86", 25)
    scp(HOSTS[1], wheel, report["wheel"], "upload-wheel-node86", 180)
    scp(HOSTS[1], manifest, BASE + "/wheel-result.json", "upload-wheel-manifest-node86")

    def install(host):
        output = remote_python(host, "remote_install.py", "install-node" + host.rsplit(".", 1)[1], 240)
        result = json.loads(output.strip())
        assert result["installed"] and result["wheel_sha256"] == report["wheel_sha256"]
        emit({"host": host, **result})
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(install, HOSTS))
    assert results[0]["build_info_sha256"] == results[1]["build_info_sha256"]
    emit({"phase": "build-and-install", "completed": True, "revision": SHA})


if __name__ == "__main__":
    main()
