"""Access the selected EP nodes through the Green Bridge jump host."""
import argparse
import json
import logging
import os
import shlex
import subprocess
import sys
import warnings
from ipaddress import IPv4Address
from pathlib import Path

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import paramiko

def inputs():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    nodes = [str(IPv4Address(value)) for value in args["nodes"]]
    if len(set(nodes)) != 8 or len(nodes) != 8:
        raise ValueError("Expected eight EP64 hosts.")
    return args, nodes

def connect(args):
    host, port = str(IPv4Address(args["jump"])), int(args["port"])
    query = r"""
$ErrorActionPreference='Stop'
$file = 'GreenSSH\ep64-' + $env:T7_JUMP + '-' + $env:T7_PORT + '.ssh.xml'
$c=Import-Clixml -LiteralPath (Join-Path $env:LOCALAPPDATA $file)
if ($c.UserName -ne 'root' -or !$c.Password.Length) {exit 2}
$b=[Text.Encoding]::UTF8.GetBytes($c.GetNetworkCredential().Password)
[Console]::OpenStandardOutput().Write($b,0,$b.Length)
"""
    password = subprocess.check_output(["powershell.exe","-NoProfile","-NonInteractive","-Command", query],
        env=dict(os.environ,T7_JUMP=host,T7_PORT=str(port)), stderr=subprocess.DEVNULL, timeout=10).decode("utf-8")
    logging.disable(logging.CRITICAL)
    jump = paramiko.SSHClient()
    jump.load_system_host_keys()
    jump.connect(host, port=port, username="root", password=password, look_for_keys=False, allow_agent=False,
                 timeout=8, banner_timeout=8, auth_timeout=8)
    return jump

def execute(jump, node, argv, *, data=None, archive=None, timeout=60):
    cmd = shlex.join(["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes",
                      "-o","UpdateHostKeys=no","-o","ConnectTimeout=8","-o","ServerAliveInterval=30",
                      "-o","ServerAliveCountMax=4","root@"+str(IPv4Address(node)),shlex.join(argv)])
    channel = jump.get_transport().open_session(timeout=10)
    with channel:
        channel.settimeout(timeout)
        channel.set_combine_stderr(True)
        channel.exec_command(cmd)
        if archive:
            with archive.open("rb") as stream:
                for buf in iter(lambda: stream.read(512*1024), b""):
                    channel.sendall(buf)
        elif data:
            channel.sendall(data)
        channel.shutdown_write()
        chunks = []
        while True:
            buf = channel.recv(65536)
            if not buf:
                break
            chunks.append(buf)
        status = channel.recv_exit_status()
        text = b"".join(chunks).decode("utf-8", "replace").splitlines()
    evidence = [line[3:] for line in text if line.startswith("T7 ")]
    if status:
        if status == 255 and not evidence:
            diagnostics = "\n".join(text).lower()
            known = ("connection timed out", "operation timed out", "connection refused",
                     "connection reset", "connection closed", "broken pipe", "no route to host",
                     "network is unreachable", "permission denied", "host key verification failed",
                     "timeout, server", "kex_exchange_identification", "connection to")
            evidence = [next((label for label in known if label in diagnostics), "unspecified SSH failure")]
        raise RuntimeError(f"{node} exit {status}: " + " | ".join(evidence[-10:]))
    return evidence
