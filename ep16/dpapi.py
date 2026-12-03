"""Decode credentials saved by the authorized green Windows account."""

import ctypes
from ctypes import wintypes

CRYPTPROTECT_UI_FORBIDDEN = 1

class DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def dpapi_transform(payload, *, encrypt):
    source = ctypes.create_string_buffer(payload)
    input_blob = DataBlob(len(payload), ctypes.addressof(source))
    output_blob = DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if encrypt:
        transform = crypt32.CryptProtectData
        description_type = wintypes.LPCWSTR
    else:
        transform = crypt32.CryptUnprotectData
        description_type = ctypes.POINTER(wintypes.LPWSTR)
    transform.argtypes = [
        ctypes.POINTER(DataBlob), description_type, ctypes.POINTER(DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
    ]
    transform.restype = wintypes.BOOL
    try:
        if not transform(
            ctypes.byref(input_blob), None, None, None, None,
            CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output_blob),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(output_blob.data, output_blob.size)
    finally:
        ctypes.memset(source, 0, len(source))
        if output_blob.data:
            if not encrypt:
                ctypes.memset(output_blob.data, 0, output_blob.size)
            kernel32.LocalFree(output_blob.data)
