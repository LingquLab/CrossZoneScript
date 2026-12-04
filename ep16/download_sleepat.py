"""Copy both SleepAt EP16 result directories to the green archive."""
import download_retests

download_retests.RUNS = {
    "24ef327": (
        "sleepat-24ef327-a8dde2a7c6/ep16-recovery-dfeca3aa21",
        "sleepat-24ef327-a8dde2a7c6/ep16-results-c5aaf5599f",
    ),
}

if __name__ == "__main__":
    raise SystemExit(download_retests.main())
