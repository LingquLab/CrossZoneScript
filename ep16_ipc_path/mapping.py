"""Native IPC mapping controls for the EP16 diagnostic; keys stay in the test job."""
import ctypes as ct
from pathlib import Path


class Mapping:
    def __init__(self, library, gather, rank, local, arena):
        self.library = library
        self.gather = gather
        self.rank = rank
        self.key = ct.create_string_buffer(65)
        self.exported = False
        self.pointers = {}
        self.identity = self.step("identity", lambda: self._identity(local))
        self.step("export", lambda: self._export(arena))
        self.keys = gather(self.key.value)
        self.step("allow", self._allow)

    def step(self, stage, action):
        value, error = None, None
        try:
            value = action()
        except Exception as exc:
            error = str(exc)[:180]
        errors = self.gather(error)
        if any(errors):
            raise RuntimeError("IPC " + stage + " failed: " + repr(errors))
        return value

    @staticmethod
    def check(stage, rc):
        if rc:
            raise RuntimeError(stage + " rc=" + str(rc))

    def _identity(self, local):
        pid, sdid = ct.c_int32(), ct.c_int64()
        self.check("identity", self.library.ep16_ipc_identity(local, ct.byref(pid), ct.byref(sdid)))
        assert pid.value > 0 and 0 <= sdid.value <= 0xffffffff
        return dict(pid=pid.value, sdid=sdid.value)

    def _export(self, arena):
        self.check("export", self.library.ep16_ipc_export(
            arena.buffer.data_ptr(), arena.buffer.numel(), self.key, len(self.key)))
        self.exported = True

    def _allow(self):
        identities = self.gather(self.identity)
        for peer, identity in enumerate(identities):
            if peer // 8 != self.rank // 8:
                self.check("allow", self.library.ep16_ipc_allow(
                    self.key, identity["sdid"], identity["pid"]))

    def open(self, multi_port):
        def action():
            assert not self.pointers
            if self.rank < 8:
                for peer in [8, 12]:
                    pointer = ct.c_void_p()
                    self.check("import", self.library.ep16_ipc_import(
                        self.keys[peer], int(multi_port), ct.byref(pointer)))
                    assert pointer.value
                    self.pointers[peer] = pointer.value
        self.step("import", action)

    def close(self):
        def action():
            for pointer in self.pointers.values():
                self.check("unmap", self.library.ep16_ipc_unmap(pointer))
            self.pointers.clear()
        self.step("unmap", action)

    def finish(self):
        self.close()
        def action():
            if self.exported:
                self.check("unexport", self.library.ep16_ipc_unexport(self.key))
                self.exported = False
        self.step("unexport", action)


def load_library(path):
    lib = ct.CDLL(str(Path(path).resolve()))
    lib.ep16_ipc_identity.argtypes = [ct.c_int, ct.POINTER(ct.c_int32), ct.POINTER(ct.c_int64)]
    lib.ep16_ipc_export.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_char_p, ct.c_size_t]
    lib.ep16_ipc_allow.argtypes = [ct.c_char_p, ct.c_uint32, ct.c_int32]
    lib.ep16_ipc_import.argtypes = [ct.c_char_p, ct.c_int, ct.POINTER(ct.c_void_p)]
    lib.ep16_ipc_unmap.argtypes = [ct.c_void_p]
    lib.ep16_ipc_unexport.argtypes = [ct.c_char_p]
    for name in ["identity", "export", "allow", "import", "unmap", "unexport"]:
        getattr(lib, "ep16_ipc_" + name).restype = ct.c_int
    return lib
