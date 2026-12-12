#!/bin/sh
# Execute on the bastion with its existing SSH authentication.
exec python3 /home/hzy/npu-status/scripts/scan_all_pods.py "$@"
