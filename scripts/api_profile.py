"""Per-user Windows protection for the optional explanation service configuration."""
import ctypes as ct
from ctypes import wintypes as wt
import json
from pathlib import Path
import tempfile

from learning import validate_service


class _Blob(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("data", ct.c_void_p)]


def _dpapi(data, *, decrypt=False):
    # Current user only. No machine-wide flag, prompts or unprotected fallback.
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    transform.argtypes = [ct.POINTER(_Blob), ct.c_void_p, ct.POINTER(_Blob),
                          ct.c_void_p, ct.c_void_p, wt.DWORD, ct.POINTER(_Blob)]
    transform.restype = wt.BOOL
    free = ct.WinDLL("kernel32").LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p
    buf = ct.create_string_buffer(data)
    source = _Blob(len(data), ct.addressof(buf))
    dest = _Blob()
    try:
        if not transform(ct.byref(source), None, None, None, None, 1, ct.byref(dest)):
            raise ct.WinError(ct.get_last_error())
        return ct.string_at(dest.data, dest.size)
    finally:
        ct.memset(buf, 0, len(buf))
        if dest.data:
            ct.memset(dest.data, 0, dest.size)
            free(dest.data)


def save_profile(path, values):
    validate_service(*values)
    save_encrypted(path, values)


def save_encrypted(path, values):
    # Bind endpoint and key in one encrypted record. Only ciphertext reaches disk.
    encrypted = _dpapi(json.dumps(values, ensure_ascii=False).encode("utf-8"))
    write_ciphertext(path, encrypted)


def write_ciphertext(path, encrypted):
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(tmp.name)
    try:
        with tmp:
            tmp.write(encrypted)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def load_encrypted(path):
    with path.open("rb") as file:
        data = file.read(1024 * 1024 + 1)
    if not data or len(data) > 1024 * 1024:
        raise ValueError("无效的讲解配置")
    return json.loads(_dpapi(data, decrypt=True).decode("utf-8"))


def load_profile(path):
    values = load_encrypted(path)
    if not isinstance(values, list) or len(values) != 3 or not all(isinstance(v, str) for v in values):
        raise ValueError("无效的讲解配置")
    validate_service(*values)
    return values
