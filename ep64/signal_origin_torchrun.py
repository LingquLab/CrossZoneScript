"""Log SIGTERM origin in this launcher and preserve torchrun's handler."""
import ctypes,os,runpy,signal
from pathlib import Path
root=Path(os.environ['MEGAMOE_RUN_ROOT'])
lib=ctypes.CDLL(str(root/'libsignal_origin.so'),use_errno=True)
lib.configure_signal_log.argtypes=[ctypes.c_char_p]
lib.configure_signal_log.restype=ctypes.c_int
lib.install_term_logger.restype=ctypes.c_int
assert lib.configure_signal_log(os.fsencode(root/'signal-origin.jsonl'))==0
original_signal=signal.signal
def register_signal(signum,handler):
    previous=original_signal(signum,handler)
    if signum==signal.SIGTERM:
        assert lib.install_term_logger()==0
    return previous
signal.signal=register_signal
runpy.run_module('torch.distributed.run',run_name='__main__')
