"""Discover documented read-only vendor queries; do not run a benchmark or modify settings."""
from baseline184_driver_static import main

if __name__ == '__main__':
    main('baseline184_vendor_queries_remote.py', 'ep16-baseline184-vendor-queries.green.log')
