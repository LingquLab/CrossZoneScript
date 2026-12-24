#!/usr/bin/env python3
"""Compact generic entry wrapper invoking run_pangu32p_driver with standard model hyperparameters."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
import warnings

warnings.simplefilter("ignore")

import run_pangu32p_driver as drv

DEFAULT_PANGU_ARGS = [
    "--num-layers", "6",
    "--hidden-size", "1024",
    "--num-attention-heads", "8",
    "--group-query-attention",
    "--num-query-groups", "4",
    "--ffn-hidden-size", "2816",
    "--seq-length", "1024",
    "--max-position-embeddings", "1024",
    "--micro-batch-size", "1",
    "--global-batch-size", "32",
    "--tensor-model-parallel-size", "2",
    "--pipeline-model-parallel-size", "2",
    "--sequence-parallel",
    "--use-distributed-optimizer",
    "--normalization", "RMSNorm",
    "--untie-embeddings-and-output-weights",
    "--position-embedding-type", "rope",
    "--rotary-base", "500000",
    "--tokenizer-type", "NullTokenizer",
    "--vocab-size", "32000",
    "--lr", "1e-4",
    "--min-lr", "1e-5",
    "--lr-decay-style", "cosine",
    "--weight-decay", "0.1",
    "--clip-grad", "1.0",
    "--eval-iters", "0",
    "--eval-interval", "1000",
    "--transformer-impl", "local",
    "--use-deter-comp",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    raw = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
    ws = raw["ws"]
    data_dir = f"{ws}/{raw.get('data_subdir', 'mock_data_dir')}"
    pangu_args = list(raw["pangu_override"]) if raw.get("pangu_override") else list(DEFAULT_PANGU_ARGS)
    pangu_args += ["--data-path", data_dir]
    if raw.get("mock_data", False):
        pangu_args += ["--mock-data"]
    if raw.get("mr_mode", False):
        pangu_args += ["--is-dataset-from-mr", "--simple-blend", "intra", "--skip-data-check"]
    if raw.get("extra_args"):
        pangu_args += list(raw["extra_args"])
    mode = raw.get("mode", "smoke")
    run_tag = raw["run_tag"]
    remote_cfg = {
            "mode": mode,
            "run_root": f"{ws}/runs/{run_tag}",
            "local_tmp_root": raw["tmp"],
            "pangu_source": f"{ws}/pangu-source",
            "rank_table_32p": f"{ws}/jobstart_hccl_32p.json",
            "worker_indices": raw.get("widx"),
            "clean_self_first": bool(raw.get("clean_self", False)),
            "wheel_path": f"{ws}/pkgs/tilexr_straggler-0.2.6-py3-none-linux_aarch64.whl",
            "mkdir_dirs": [data_dir],
            "worker_ips": raw.get("ips", []),
            "worker_ssh_port": int(raw.get("wport", 2222)),
            "module": "PanGu.entrypoints.pretrain_omni",
            "check_args_first": bool(raw.get("chk_args", False)),
            "base_master_port": int(raw.get("mport", 29631)),
            "smoke_iters": int(raw.get("iters", 10)),
            "smoke_step_every": int(raw.get("every", 1)),
            "full_iters": int(raw.get("iters", 100)),
            "full_step_every": int(raw.get("every", 10)),
            "round_timeout": int(raw.get("rtimeout", 900 if mode == "full" else 420)),
            "pangu_args": pangu_args,
    }
    if raw.get("pool"):
        remote_cfg["auto_pick_pool"] = raw["pool"]
        remote_cfg["auto_pick_count"] = int(raw.get("pick_n", 4))
    if raw.get("build_mr", False):
        remote_cfg["build_mr_data"] = {
            "data_dir": data_dir,
            "n_docs": int(raw.get("n_docs", 4096)),
            "doc_len": int(raw.get("doc_len", 1025)),
            "vocab": 32000,
            "force": bool(raw.get("force_mr", False)),
        }
    expanded = {
        "ssh_bin": raw["ssh_bin"],
        "key_path": raw["key_path"],
        "entry_host": raw["host"],
        "entry_port": int(raw["port"]),
        "entry_user": "root",
        "exec_timeout": int(raw.get("timeout", 1500 if mode == "full" else 540)),
        "remote_cfg": remote_cfg,
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(expanded, tf)
        tmp_path = tf.name
    try:
        sys.argv = [sys.argv[0], "--args-file", tmp_path]
        return drv.main()
    finally:
        Path(tmp_path).unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
