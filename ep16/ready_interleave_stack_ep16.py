"""Run the matched SleepAt suite with the repaired ACL initialization."""
import sleepat_ep16

if __name__ == "__main__":
    raise SystemExit(sleepat_ep16.main(
        revision="c1332cc11c72aa7e359dbcc6832e7c7a5025a5cf",
        branch="codex/ep16-ready-interleave-stack-38891165",
        dependency_source="sleepat-0012a68-45a8894cba/source",
        comparison=(
            "/var/tmp/tilexr-ep16-1fe52041/sleepat-24ef327-a8dde2a7c6/ep16-recovery-dfeca3aa21",
            "24ef327cc291324c736ecff129b110486c7bc0e6",
        ),
    ))
