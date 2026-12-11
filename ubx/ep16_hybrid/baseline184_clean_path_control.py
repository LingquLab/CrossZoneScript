"""Repeat the path control after cleanup, rejecting foreign NPU processes at both measurement boundaries."""
from baseline184_timeout_pair import main

if __name__=='__main__':
    main(path_warm=True,clean_path=True)
