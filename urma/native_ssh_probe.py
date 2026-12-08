"""Probe the approved Pod with existing OpenSSH; never export credentials."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


class ProbeError(Exception):
    pass


def read_credentials(path, target_host):
    raw = Path(path).read_bytes()
    if len(raw) > 8192:
        raise ProbeError("DOCUMENT_TOO_LARGE")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    aliases = {
        "user": "user|username|用户名|用户|账号|账户|登录用户|ssh用户",
        "password": "password|passwd|pwd|密码|口令|登录密码",
        "port": "port|端口|ssh端口",
    }
    sections = []
    section = {"fields": {key: [] for key in aliases}, "hosts": set(), "host_passwords": {}}
    sections.append(section)
    for line in text.splitlines():
        line = re.sub(r"^\s*[-*]\s+", "", line.strip())
        if line.startswith("|"):
            cells = [v.strip() for v in line.strip("|").split("|")]
            if len(cells) == 2:
                line = cells[0] + ":" + cells[1]
        matched = False
        for key, names in aliases.items():
            match = re.fullmatch(r"\s*[*`]*(?:" + names + r")[*`]*(?:\s*[:：=]\s*|\s+)(.*?)\s*", line, re.I)
            if match:
                value = match.group(1)
                if len(value) >= 2 and value.startswith("`") and value.endswith("`"):
                    value = value[1:-1]
                section["fields"][key].append(value)
                matched = True
        if not matched:
            hosts = re.findall(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", line)
            if not hosts and re.search(r"pod|pc16|a5-1d", line, re.I):
                section = {"fields": {key: [] for key in aliases}, "hosts": set(), "host_passwords": {}}
                sections.append(section)
            section["hosts"].update(hosts)
            if len(hosts) == 1:
                inline = re.fullmatch(re.escape(hosts[0]) + r"\s+(\S+)", line)
                if inline:
                    section["host_passwords"].setdefault(hosts[0], []).append(inline.group(1))
    selected = [s for s in sections if target_host in s["hosts"]]
    if len(selected) != 1:
        raise ProbeError("HOST_GROUP_MISSING_OR_AMBIGUOUS")
    fields, hosts = selected[0]["fields"], selected[0]["hosts"]
    if target_host in selected[0]["host_passwords"]:
        fields = dict(fields, password=selected[0]["host_passwords"][target_host])
    fields = {key: list(dict.fromkeys(values)) for key, values in fields.items()}
    if len(fields["user"]) != 1 or len(fields["password"]) != 1:
        raise ProbeError("CREDENTIAL_FIELDS_MISSING_OR_AMBIGUOUS")
    user, password = fields["user"][0], fields["password"][0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", user) or not password or any(c in password for c in "\r\n\0"):
        raise ProbeError("CREDENTIAL_FORMAT_UNRECOGNIZED")
    ports = fields["port"] or ["22"]
    if len(ports) != 1 or not ports[0].isdigit() or not 1 <= int(ports[0]) <= 65535:
        raise ProbeError("PORT_FIELD_INVALID")
    return user, password, int(ports[0]), hosts


def find_ssh():
    if os.name != "nt":
        exe = shutil.which("ssh")
        if exe:
            return Path(exe)
    # Git's existing OpenSSH runs shell askpass helpers without another package.
    candidates = []
    for name in ("git", "bash", "ssh"):
        exe = shutil.which(name)
        if exe:
            path = Path(exe).resolve()
            if path.parent.name.lower() == "bin" and path.parent.parent.name.lower() == "usr":
                candidates.append(path.parent / "ssh.exe")
            for parent in list(path.parents)[:3]:
                candidates.append(parent / "usr" / "bin" / "ssh.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.extend([Path(base) / "Git/usr/bin/ssh.exe", Path(base) / "Programs/Git/usr/bin/ssh.exe"])
    for candidate in candidates:
        if candidate.is_file() and candidate.with_name("sh.exe").is_file():
            return candidate
    raise ProbeError("SHELL_CAPABLE_OPENSSH_NOT_FOUND")


def classify_error(text):
    for needle, code in (
        ("remote host identification has changed", "HOST_KEY_CHANGED"),
        ("host key verification failed", "HOST_KEY_NOT_VERIFIED"),
        ("permission denied", "AUTHENTICATION_FAILED"),
        ("ssh_askpass", "ASKPASS_FAILED"),
        ("connection refused", "CONNECTION_REFUSED"),
        ("timed out", "CONNECTION_TIMEOUT"),
        ("python3: command not found", "REMOTE_PYTHON_UNAVAILABLE"),
        ("python3: not found", "REMOTE_PYTHON_UNAVAILABLE"),
    ):
        if needle in text.lower():
            return code
    return "SSH_OR_REMOTE_PROBE_FAILED"


def probe(args):
    host = args["host"]
    user, password, port, hosts = read_credentials(args["credential_file"], host)
    del password
    if host not in hosts:
        raise ProbeError("HOST_NOT_IN_APPROVED_DOCUMENT")
    ssh = find_ssh()
    known_hosts = Path.home() / ".ssh/known_hosts"
    if not known_hosts.is_file():
        raise ProbeError("KNOWN_HOSTS_MISSING")
    with tempfile.TemporaryDirectory(prefix="native-ssh-", dir=Path.cwd()) as directory:
        helper = Path(directory) / "askpass.sh"
        helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n', encoding="utf-8", newline="\n")
        helper.chmod(0o700)
        env = os.environ.copy()
        env.update(SSH_ASKPASS=helper.as_posix(), SSH_ASKPASS_REQUIRE="force", DISPLAY="unused:0",
                   MEGAMOE_PYTHON=Path(sys.executable).as_posix(),
                   MEGAMOE_ASKPASS_READER=Path(__file__).resolve().as_posix(),
                   MEGAMOE_CREDENTIAL_FILE=args["credential_file"], MEGAMOE_TARGET_HOST=host)
        command = [str(ssh), "-T", "-o", "BatchMode=no", "-o", "StrictHostKeyChecking=accept-new",
                   "-o", "UserKnownHostsFile=" + known_hosts.as_posix(), "-o", "ConnectTimeout=10",
                   "-o", "ConnectionAttempts=1", "-o", "NumberOfPasswordPrompts=1",
                   "-o", "PreferredAuthentications=password", "-o", "PubkeyAuthentication=no",
                   "-p", str(port), user + "@" + host, "python3 -"]
        if args.get("mode") == "auth-diagnosis":
            shell = ssh.with_name("sh.exe") if os.name == "nt" else Path(shutil.which("sh"))
            local = subprocess.run([str(shell), helper.as_posix(), user + "@" + host + "'s password:"],
                                   stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=15)
            _, expected, _, _ = read_credentials(args["credential_file"], host)
            helper_matches = local.returncode == 0 and local.stdout.replace(b"\r\n", b"\n") == (expected + "\n").encode("utf-8")
            del expected
            # Query offered methods without submitting a password or public key.
            diagnostic_command = [
                {"BatchMode=no": "BatchMode=yes", "PreferredAuthentications=password": "PreferredAuthentications=none",
                 "python3 -": "true"}.get(arg, arg) for arg in command]
            diagnostic_command.insert(1, "-vv")
            result = subprocess.run(diagnostic_command, stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=25)
            stderr = result.stderr.decode("utf-8", errors="replace")
            methods = set()
            for value in re.findall(r"Authentications that can continue:\s*([a-z0-9,@._-]+)", stderr):
                methods.update(value.split(","))
            methods &= {"publickey", "password", "keyboard-interactive", "gssapi-with-mic", "hostbased"}
            return {"status": "DIAGNOSTICS_COLLECTED", "host": host,
                    "password_submitted_to_server": False,
                    "askpass_local_exit_code": local.returncode, "askpass_matches_document": helper_matches,
                    "ssh_exit_code": result.returncode, "server_auth_methods": sorted(methods),
                    "ssh_failure_category": classify_error(stderr) if result.returncode else None}
        remote_script = args.get("remote_script", "remote_environment.py")
        if remote_script not in {"remote_environment.py", "remote_connectivity.py", "remote_container_readiness.py", "remote_container_compile.py", "remote_urma_loader_diagnostic.py", "remote_container_fix_loader.py", "remote_prepare_dispatch.py"}:
            raise ProbeError("REMOTE_SCRIPT_NOT_ALLOWED")
        remote = Path(__file__).with_name(remote_script).read_bytes()
        if remote_script == "remote_prepare_dispatch.py":
            revision = args["candidate_revision"]
            if not re.fullmatch(r"[0-9a-f]{40}", revision):
                raise ProbeError("CANDIDATE_REVISION_INVALID")
            remote = ("TASK_REVISION = " + repr(revision) + "\n").encode() + remote
        try:
            result = subprocess.run(command, input=remote, capture_output=True, env=env,
                                    timeout={"remote_container_readiness.py": 140, "remote_container_compile.py": 200, "remote_urma_loader_diagnostic.py": 90, "remote_container_fix_loader.py": 110, "remote_prepare_dispatch.py": 1150}.get(remote_script, 70))
        except subprocess.TimeoutExpired:
            raise ProbeError("SSH_PROBE_TIMEOUT") from None
    if result.returncode:
        raise ProbeError(classify_error(result.stderr.decode("utf-8", errors="replace")))
    try:
        observations = json.loads(result.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProbeError("REMOTE_RESPONSE_NOT_JSON") from None
    expected = {"remote_connectivity.py": "pod-connectivity-v1", "remote_container_readiness.py": "pod-container-readiness-v1", "remote_container_compile.py": "pod-container-compile-v1", "remote_urma_loader_diagnostic.py": "pod-urma-loader-v1", "remote_container_fix_loader.py": "pod-container-loader-fix-v1", "remote_prepare_dispatch.py": "pod-dispatch-prepare-v1"}.get(remote_script, "urma-read-environment-v1")
    if not isinstance(observations, dict) or observations.get("probe") != expected:
        raise ProbeError("REMOTE_RESPONSE_UNEXPECTED")
    return {"status": "CONNECTED", "host": host, "ssh_client": str(ssh), "environment": observations}


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--askpass":
        try:
            prompt = " ".join(sys.argv[2:]).lower()
            if "password" not in prompt and "密码" not in prompt:
                return 1
            _, password, _, _ = read_credentials(os.environ["MEGAMOE_CREDENTIAL_FILE"], os.environ["MEGAMOE_TARGET_HOST"])
            # Only the SSH client's private askpass pipe receives this output.
            sys.stdout.write(password + "\n")
            return 0
        except Exception:
            return 1
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    options = parser.parse_args()
    try:
        args = json.loads(Path(options.args_file).read_text(encoding="utf-8"))
        report = probe(args)
    except ProbeError as exc:
        report = {"status": str(exc)}
    except Exception:
        report = {"status": "LOCAL_PROBE_ERROR"}
    encoded = json.dumps(report, ensure_ascii=False)
    Path(options.args_file).with_name("diagnostic.json").write_text(encoded, encoding="utf-8")
    print(encoded)
    return 0 if report["status"] in {"CONNECTED", "DIAGNOSTICS_COLLECTED"} else 1


if __name__ == "__main__":
    sys.exit(main())
