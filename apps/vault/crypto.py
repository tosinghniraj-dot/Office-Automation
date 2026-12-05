"""
Encryption for the credential vault. No home-made cryptography: AES-256-GCM from the `cryptography` package,
scrypt from Python's hashlib, and Windows DPAPI (the same protection the GST Reco App uses).

    vault key   32 random bytes; encrypts every password (AES-GCM, with the client + portal bound in as
                associated data, so a password cannot be moved to another client's record).
    the vault key itself is kept only in two wrapped forms:
      * DPAPI     — Windows protects it for the Windows user running the server (normal daily unlock);
      * recovery  — AES-GCM under a key derived (scrypt) from the Partner's recovery passphrase, kept on paper.
                    Needed on a new PC, after Windows is reinstalled, or when restoring a backup elsewhere.
"""
import hashlib
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = b"\x01"
SCRYPT = dict(n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
DPAPI_CONTEXT = b"Office-Automation/credential-vault/v1"


class VaultError(ValueError):
    pass


def new_key():
    return secrets.token_bytes(32)


def seal(key, plaintext, context):
    nonce = secrets.token_bytes(12)
    return VERSION + nonce + AESGCM(key).encrypt(nonce, plaintext, context)


def open_sealed(key, blob, context):
    blob = bytes(blob)
    if not blob or blob[:1] != VERSION:
        raise VaultError("Unknown encrypted format.")
    try:
        return AESGCM(key).decrypt(blob[1:13], blob[13:], context)
    except InvalidTag:
        raise VaultError("The data could not be decrypted with this key.") from None


def passphrase_key(passphrase, salt):
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, **SCRYPT)


def wrap_with_passphrase(vault_key, passphrase):
    salt = secrets.token_bytes(16)
    return salt, seal(passphrase_key(passphrase, salt), vault_key, b"recovery")


def unwrap_with_passphrase(blob, salt, passphrase):
    try:
        return open_sealed(passphrase_key(passphrase, bytes(salt)), blob, b"recovery")
    except VaultError:
        raise VaultError("The recovery passphrase is not correct.") from None


# ── Windows DPAPI ───────────────────────────────────────────────────────────

def dpapi_available():
    return os.name == "nt"


def dpapi(data, decrypt=False):
    """CryptProtectData / CryptUnprotectData for the current Windows user, UI forbidden."""
    if not dpapi_available():
        raise VaultError("Windows account protection is available only on Windows.")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    def blob(value):
        buf = ctypes.create_string_buffer(value, len(value))
        return Blob(len(value), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf

    source, _b1 = blob(bytes(data))
    entropy, _b2 = blob(DPAPI_CONTEXT)
    out = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(out)):
        raise VaultError("Windows could not unlock the vault key for this Windows account. "
                         "Unlock with the recovery passphrase.")
    try:
        return ctypes.string_at(out.data, out.length)
    finally:
        ctypes.memset(out.data, 0, out.length)
        kernel.LocalFree(out.data)
