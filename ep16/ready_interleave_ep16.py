"""Run the isolated ready interleave candidate against the SleepAt baseline."""
import sleepat_ep16

if __name__ == "__main__":
    raise SystemExit(sleepat_ep16.main(
        revision="0012a68a255d7036f4f2babde1e7ca327d9453c8",
        branch="codex/ep16-ready-interleave-38891165",
        comparison=(
            "/var/tmp/tilexr-ep16-1fe52041/sleepat-24ef327-a8dde2a7c6/ep16-recovery-dfeca3aa21",
            "24ef327cc291324c736ecff129b110486c7bc0e6",
        ),
    ))
