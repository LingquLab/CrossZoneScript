"""Reuse the frozen diagnostic Host for one BS512 warmup after limited NIC path probes."""
from baseline184_timeout_pair import main

if __name__=='__main__':
    main(path_warm=True)
