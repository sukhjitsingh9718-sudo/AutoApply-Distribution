"""User-bound Windows encrypted fallback; never persist plaintext secrets."""
from __future__ import annotations

import base64
import ctypes
import sys

PREFIX = 'dpapi:v1:'


class SecretStorageError(RuntimeError):
    pass


def _crypt(value: bytes, decrypt: bool = False) -> bytes:
    if sys.platform != 'win32':
        raise SecretStorageError('OS keyring unavailable; secure storage is required')
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel.LocalFree.restype = wintypes.HLOCAL
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise SecretStorageError('Unable to unlock secure storage; re-enter credentials')
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(ctypes.cast(output.data, wintypes.HLOCAL))


def protect(value: str) -> str:
    return PREFIX + base64.b64encode(_crypt(value.encode('utf-8'))).decode('ascii')


def unprotect(value: str) -> str:
    if not value.startswith(PREFIX):
        raise SecretStorageError('Unprotected credential requires migration')
    try:
        return _crypt(base64.b64decode(value[len(PREFIX):], validate=True), True).decode('utf-8')
    except (ValueError, UnicodeError) as exc:
        raise SecretStorageError('Unable to unlock credential; re-enter it') from exc
