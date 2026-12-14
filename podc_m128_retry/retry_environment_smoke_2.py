"""Second user-authorized retry, preserving the first retry and its receipt."""
import retry_environment_smoke as retry

retry.PREVIOUS_RUN = '20261214T051144Z-m128-bs256-environment-smoke'
retry.ATTEMPT = 'm128-bs256-explicit-retry-20261214-2'

if __name__ == '__main__':
    raise SystemExit(retry.main())
