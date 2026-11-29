"""Prepare host-specific GID values while preserving original installs and caches."""
import concurrent.futures
import json
import pathlib
import shlex

import gid_config

gid_config.configure()
from common import BASE, HOSTS, emit, scp, ssh


def prepare(host):
    suffix = host.rsplit(".", 1)[1]
    ssh(host, "mkdir -p " + shlex.quote(BASE + "/ops"), "gid-mkdir-" + suffix, 25)
    script = pathlib.Path(__file__).with_name("gid_remote_prepare.py")
    scp(host, script, BASE + "/ops/gid_remote_prepare.py", "gid-upload-prepare-" + suffix)
    command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/gid_remote_prepare.py") + " --gid " + str(gid_config.GIDS[host])
    output = ssh(host, "timeout 260s bash -c " + shlex.quote(command), "gid-prepare-" + suffix, 285)
    result = json.loads(output.strip())
    assert result["prepared"] and result["gid_index"] == gid_config.GIDS[host]
    emit({"host": host, **result})


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prepare, HOSTS))
