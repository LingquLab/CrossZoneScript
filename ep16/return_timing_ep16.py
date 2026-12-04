"""Run the original EP16 SleepAt cases and compare against the saved 64 KiB baseline."""

import sleepat_ep16


if __name__ == "__main__":
    raise SystemExit(sleepat_ep16.main(
        revision="7500c08f2bbf140ce54e4c49b1a6ef875548d274",
        branch="codex/combine-ht-return-timing",
        comparison=(
            "/var/tmp/tilexr-ep16-1fe52041/sleepat-c1332cc-ade137040c/ep16-results-eb34fe3418",
            "c1332cc11c72aa7e359dbcc6832e7c7a5025a5cf",
        ),
    ))
