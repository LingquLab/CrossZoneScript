"""Run only LL RDMA dispatch with the required HCCL Host coordination."""
from test_dispatch import main

if __name__ == "__main__":
    main("remote_hccl.py")
