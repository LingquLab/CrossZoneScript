"""SCP and build the new baseline using verified reusable dependency downloads."""
import concurrent.futures
import json
import pathlib
import shlex
import shutil

import baseline_config

baseline_config.configure()
from common import ARTIFACTS, BASE, HOSTS, REPO, SHA, digest, emit, remote_python, run, scp, ssh


def main():
    assert run(["git", "rev-parse", "HEAD"], "baseline-head", 15, REPO).strip() == SHA
    assert not run(["git", "status", "--porcelain", "--untracked-files=no"], "baseline-clean", 20, REPO).strip()
    old_inputs = baseline_config.OLD_ARTIFACTS
    manifest = json.loads((old_inputs / "inputs.json").read_text(encoding="utf-8"))
    for name, expected in manifest["dependencies"].items():
        actual = run(["git", "ls-tree", "HEAD", "third-party/" + name], "baseline-pin-" + name, 15, REPO).split()[2]
        assert actual == expected, "baseline dependency differs; do not reuse it"
    ARTIFACTS.mkdir(exist_ok=True, parents=True)
    for relative, expected in manifest["files"].items():
        source = old_inputs / relative
        assert digest(source) == expected
        destination = ARTIFACTS / relative
        destination.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(source, destination)
    manifest["revision"] = SHA
    bundle = ARTIFACTS / "source.bundle"
    assert not bundle.exists(), "source bundle already exists; inspect previous preparation before retry"
    run(["git", "bundle", "create", str(bundle), "HEAD"], "baseline-source-bundle", 90, REPO)
    manifest["files"][bundle.name] = digest(bundle)
    (ARTIFACTS / "inputs.json").write_text(json.dumps(manifest), encoding="utf-8")
    templates = ARTIFACTS / "ops"
    templates.mkdir(exist_ok=True)
    source_directory = pathlib.Path(__file__).parent
    for name in ("remote_prepare.py", "remote_build.py", "remote_install.py", "remote_evidence.py"):
        text = (source_directory / name).read_text(encoding="utf-8")
        if name == "remote_prepare.py":
            assert baseline_config.OLD_SHA in text and baseline_config.OLD_BASE in text
            text = text.replace(baseline_config.OLD_BASE, BASE).replace(baseline_config.OLD_SHA, SHA)
        compile(text, name, "exec")
        (templates / name).write_text(text, encoding="utf-8")

    def prepare(host):
        suffix = host.rsplit(".", 1)[1]
        ssh(host, "mkdir -p " + BASE + "/ops " + BASE + "/inputs", "baseline-mkdir-" + suffix, 25)
        scp(host, ARTIFACTS, BASE + "/inputs/", "baseline-inputs-" + suffix, 300, recursive=True)
        inputs = BASE + "/inputs/" + ARTIFACTS.name
        command = "set -e\ntest ! -e " + shlex.quote(BASE + "/DeepEP/.git") + "\ngit clone --quiet --no-checkout " + shlex.quote(inputs + "/source.bundle") + " " + shlex.quote(BASE + "/DeepEP") + "\ngit -C " + shlex.quote(BASE + "/DeepEP") + " checkout --quiet --detach " + SHA + "\ngit -C " + shlex.quote(BASE + "/DeepEP") + " remote set-url origin https://github.com/lueelu/DeepEP.git\n"
        ssh(host, "timeout 90s bash -c " + shlex.quote(command), "baseline-checkout-" + suffix, 110)
        scp(host, templates / "remote_prepare.py", BASE + "/ops/remote_prepare.py", "baseline-prepare-script-" + suffix)
        result = json.loads(remote_python(host, "remote_prepare.py", "baseline-prepare-" + suffix, 240).strip())
        assert result["prepared"] and result["revision"] == SHA
        emit({"host": host, **result})

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prepare, HOSTS))
    import build
    build.main(templates)


if __name__ == "__main__":
    main()
