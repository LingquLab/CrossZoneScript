#!/bin/sh
# Run on the bastion, using its existing SSH authentication for Pod-C.
exec python3 /home/hzy/npu-status/scripts/check_npu_status.py /home/hzy/npu-status/podc-env-list.json --max-workers 8 --pretty "$@"
