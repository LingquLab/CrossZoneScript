"""Resume the measured workload while retaining actual SSE event boundaries."""
import argparse
import json
import random
import time
import urllib.request
from pathlib import Path


def read_stream(response, start_ns):
    tokens, arrivals, counts = [], [], []
    usage = None
    done = False
    for line in response:
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            done = True
            break
        event = json.loads(payload)
        if event.get("error"):
            raise ValueError("Server returned a streaming error")
        usage = event.get("usage") or usage
        choices = event.get("choices", [])
        if len(choices) > 1:
            raise ValueError("Expected one completion")
        for choice in choices:
            ids = choice.get("token_ids")
            if not ids:
                continue
            if not isinstance(ids, list) or any(type(x) is not int for x in ids):
                raise ValueError("Invalid token ID list")
            arrivals.append((time.perf_counter_ns() - start_ns) / 1e9)
            counts.append(len(ids))
            tokens.extend(ids)
    if not done or len(tokens) != 128 or not usage:
        raise ValueError("Incomplete stream, token count, or usage")
    if (usage["prompt_tokens"], usage["completion_tokens"]) != (8192, 128):
        raise ValueError("Unexpected request token counts")
    return tokens, arrivals, counts, usage


def measure(seed):
    rng = random.Random(seed)
    body = dict(model="glm-5.2", prompt=[rng.randrange(1000, 10000) for _ in range(8192)],
                temperature=0, max_tokens=128, ignore_eos=True, return_token_ids=True,
                stream=True, stream_options={"include_usage": True})
    request = urllib.request.Request("http://127.0.0.1:18082/v1/completions",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    wall = time.time_ns()
    start = time.perf_counter_ns()
    with opener.open(request, timeout=300) as response:
        tokens, arrivals, counts, usage = read_stream(response, start)
    return dict(seed=seed, wall_start_ns=wall, wall_end_ns=time.time_ns(),
                ttft_ms=arrivals[0] * 1000, token_ids=tokens, usage=usage,
                stream_chunk_times_s=arrivals, stream_chunk_token_counts=counts,
                timing_semantics="Arrival time of each nonempty SSE event")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    existing = sorted(args.output.glob("*.json"))
    assert len(existing) == 7, "Inspect existing requests before resuming"
    for seed in range(1710, 1717):
        row = json.loads((args.output / f"request-{seed}.json").read_text())
        assert row["seed"] == seed and len(row["token_ids"]) == 128
        assert (row["usage"]["prompt_tokens"], row["usage"]["completion_tokens"]) == (8192, 128)
        assert row["phase"] == ("warmup" if seed == 1710 else "measured")
    # Seed 1717 was interrupted and may already be present in the prefix cache.
    for iteration, seed in enumerate(range(1718, 1762), start=7):
        path = args.output / f"request-{seed}.json"
        assert not path.exists(), "Never overwrite a completed request"
        row = measure(seed)
        row.update(phase="measured", iteration=iteration, client_version=2)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(row))
        temporary.replace(path)
        print(json.dumps(dict(iteration=iteration, seed=seed, ttft_ms=row["ttft_ms"])), flush=True)


if __name__ == "__main__":
    main()
