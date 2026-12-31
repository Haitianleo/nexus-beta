"""Gestión de claves del agente.

- Identidad TLS: certificado autofirmado (ECDSA P-256). El iPhone no confía en
  él por una autoridad, sino por su huella SHA-256, que recibe en el QR de
  emparejamiento (certificate pinning).
- La clave privada se guarda cifrada (PKCS#8) con una contraseña aleatoria, y esa
  contraseña se protege con DPAPI: solo esta cuenta de Windows puede descifrarla.
"""

from __future__ import annotations

import ctypes
import datetime
import hashlib
import ipaddress
import secrets
import socket
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function_name: str, data: bytes) -> bytes:
    if sys.platform != "win32":
        raise OSError("DPAPI solo existe en Windows")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    ok = getattr(crypt32, function_name)(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(result.pbData, ctypes.c_void_p))


def dpapi_protect(data: bytes) -> bytes:
    return _dpapi("CryptProtectData", data)


def dpapi_unprotect(data: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", data)


@dataclass(frozen=True)
class TlsIdentity:
    cert_file: Path
    key_file: Path
    key_password: str
    fingerprint: str  # SHA-256 del certificado (DER), en hexadecimal


def _fingerprint(cert_pem: bytes) -> str:
    cert = x509.load_pem_x509_certificate(cert_pem)
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def has_tls_identity(directory: Path) -> bool:
    directory = Path(directory)
    return all((directory / name).is_file() for name in ("agent-cert.pem", "agent-key.pem", "agent-key.pass.dpapi"))


def ensure_tls_identity(directory: Path, protect=dpapi_protect,
                        unprotect=dpapi_unprotect) -> TlsIdentity:
    """Devuelve la identidad TLS del agente, creándola la primera vez."""
    directory = Path(directory)
    cert_file, key_file = directory / "agent-cert.pem", directory / "agent-key.pem"
    pass_file = directory / "agent-key.pass.dpapi"
    if cert_file.is_file() and key_file.is_file() and pass_file.is_file():
        password = unprotect(pass_file.read_bytes()).decode()
        return TlsIdentity(cert_file, key_file, password, _fingerprint(cert_file.read_bytes()))

    directory.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    hostname = socket.gethostname()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"NEXUS Agent {hostname}"[:64])])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName(hostname),
                x509.DNSName("localhost"),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
            ]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    password = secrets.token_urlsafe(32)
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password.encode()),
        )
    )
    pass_file.write_bytes(protect(password.encode()))
    cert_file.write_bytes(cert_pem)
    return TlsIdentity(cert_file, key_file, password, _fingerprint(cert_pem))
