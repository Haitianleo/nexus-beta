"""Emparejamiento automático de un cliente de NEXUS con Sunshine.

Moonlight obliga a leer un PIN en el teléfono y teclearlo en el PC. Aquí el
agente hace las dos partes: crea la identidad del cliente (clave y certificado),
ejecuta el intercambio de emparejamiento contra el Sunshine de este PC y acepta
él mismo el PIN por la API local. El resultado se entrega al iPhone por el canal
ya autenticado de NEXUS, así que no hay PIN que copiar.

El intercambio es el del protocolo GameStream que usan Moonlight y Sunshine
(el cliente demuestra que conoce el PIN y cada parte firma un secreto).
"""

from __future__ import annotations

import datetime
import hashlib
import http.client
import os
import re
import secrets
import ssl
import tempfile
import threading
import time
import urllib.parse
from dataclasses import dataclass

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

HTTP_PORT = 47989
HTTPS_PORT = 47984
UNIQUE_ID = "0123456789ABCDEF"  # el mismo valor fijo que usa Moonlight


class PairingFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class ClientIdentity:
    name: str
    key_pem: bytes
    cert_pem: bytes
    server_cert_pem: bytes

    def pkcs12(self, password: str) -> bytes:
        """Clave y certificado en un contenedor que iOS sabe importar."""
        encryption = (
            serialization.PrivateFormat.PKCS12.encryption_builder()
            .kdf_rounds(50000)
            .key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC)
            .hmac_hash(hashes.SHA1())
            .build(password.encode())
        )
        key = serialization.load_pem_private_key(self.key_pem, None)
        cert = x509.load_pem_x509_certificate(self.cert_pem)
        return pkcs12.serialize_key_and_certificates(b"NEXUS Streaming", key, cert, None, encryption)


def new_client_keypair() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "NVIDIA GameStream Client")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365 * 20))
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _aes(key: bytes, data: bytes, encrypt: bool) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    worker = cipher.encryptor() if encrypt else cipher.decryptor()
    return worker.update(data) + worker.finalize()


def _tag(xml: str, name: str) -> str | None:
    match = re.search(rf"<{name}>([^<]*)</{name}>", xml)
    return match.group(1) if match else None


class _Exchange:
    """Las peticiones /pair de un cliente concreto."""

    def __init__(self, host: str, device_name: str, timeout: float) -> None:
        self.host = host
        self.device_name = device_name
        self.timeout = timeout
        self.uuid = secrets.token_hex(16)

    def _query(self, **extra: str) -> str:
        params = {"uniqueid": UNIQUE_ID, "uuid": self.uuid, "devicename": self.device_name,
                  "updateState": "1", **extra}
        return "/pair?" + urllib.parse.urlencode(params)

    def http(self, **extra: str) -> str:
        connection = http.client.HTTPConnection(self.host, HTTP_PORT, timeout=self.timeout)
        try:
            connection.request("GET", self._query(**extra))
            return connection.getresponse().read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as exc:
            raise PairingFailed(f"Sunshine no respondió al emparejamiento: {exc}") from exc
        finally:
            connection.close()

    def https(self, key_pem: bytes, cert_pem: bytes, server_cert_pem: bytes, **extra: str) -> str:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # se compara abajo con el certificado recibido
        # ssl solo carga identidades desde archivos: uno temporal, borrado al terminar.
        handle, path = tempfile.mkstemp(suffix=".pem")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(key_pem + cert_pem)
            context.load_cert_chain(path)
        finally:
            os.unlink(path)
        connection = http.client.HTTPSConnection(self.host, HTTPS_PORT, timeout=self.timeout,
                                                 context=context)
        try:
            connection.connect()
            expected = ssl.PEM_cert_to_DER_cert(server_cert_pem.decode("ascii"))
            if connection.sock.getpeercert(binary_form=True) != expected:
                raise PairingFailed("El certificado del servidor no coincide con el emparejado")
            connection.request("GET", self._query(**extra))
            return connection.getresponse().read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as exc:
            raise PairingFailed(f"Sunshine no aceptó la conexión cifrada: {exc}") from exc
        finally:
            connection.close()


def pair_client(api, name: str, host: str = "127.0.0.1", timeout: float = 30.0) -> ClientIdentity:
    """Empareja un cliente nuevo con Sunshine. `api` es la API local de Sunshine
    (para aceptar el PIN). Devuelve la identidad que debe usar el cliente."""
    key, cert = new_client_keypair()
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    pin = f"{secrets.randbelow(10000):04d}"
    salt = secrets.token_bytes(16)
    aes_key = hashlib.sha256(salt + pin.encode()).digest()[:16]
    # Nombre irrepetible para reconocer esta solicitud entre las pendientes.
    marker = "nexus-" + secrets.token_hex(4)
    exchange = _Exchange(host, marker, timeout)

    # 1) Pedir el certificado del servidor. Sunshine no contesta hasta que
    #    alguien acepta el PIN, así que va en un hilo mientras se acepta.
    first: dict = {}

    def ask_server_cert() -> None:
        try:
            first["xml"] = exchange.http(phrase="getservercert", salt=salt.hex(),
                                         clientcert=cert_pem.hex())
        except PairingFailed as exc:
            first["error"] = exc

    asking = threading.Thread(target=ask_server_cert, daemon=True)
    asking.start()
    pairing_id = None
    deadline = time.monotonic() + timeout
    while pairing_id is None and time.monotonic() < deadline and "error" not in first:
        for pending in api.request("GET", "/api/pin").get("pairings", []):
            if isinstance(pending, dict) and pending.get("name") == marker:
                pairing_id = str(pending.get("id"))
        if pairing_id is None:
            time.sleep(0.15)
    if pairing_id is None:
        raise first.get("error") or PairingFailed("Sunshine no registró la solicitud de emparejamiento")

    accepted: dict = {}

    def accept_pin() -> None:  # responde cuando el intercambio termina
        try:
            accepted["reply"] = api.request(
                "POST", "/api/pin", {"pairing_id": pairing_id, "pin": pin, "name": name},
                timeout=timeout)
        except Exception as exc:  # el resultado se comprueba al final
            accepted["error"] = exc

    accepting = threading.Thread(target=accept_pin, daemon=True)
    accepting.start()
    asking.join(timeout)
    if "error" in first:
        raise first["error"]
    xml = first.get("xml", "")
    plaincert = _tag(xml, "plaincert")
    if _tag(xml, "paired") != "1" or not plaincert:
        raise PairingFailed("Sunshine rechazó la solicitud de emparejamiento")
    server_cert_pem = bytes.fromhex(plaincert)
    server_cert = x509.load_pem_x509_certificate(server_cert_pem)

    # 2) Reto del cliente, cifrado con la clave derivada del PIN.
    client_challenge = secrets.token_bytes(16)
    xml = exchange.http(clientchallenge=_aes(aes_key, client_challenge, True).hex())
    response = _tag(xml, "challengeresponse")
    if _tag(xml, "paired") != "1" or not response:
        raise PairingFailed("Sunshine no respondió al reto")
    decrypted = _aes(aes_key, bytes.fromhex(response), False)
    server_hash, server_challenge = decrypted[:32], decrypted[32:48]

    # 3) Respuesta al reto del servidor.
    client_secret = secrets.token_bytes(16)
    answer = hashlib.sha256(server_challenge + cert.signature + client_secret).digest()
    xml = exchange.http(serverchallengeresp=_aes(aes_key, answer, True).hex())
    pairing_secret = _tag(xml, "pairingsecret")
    if _tag(xml, "paired") != "1" or not pairing_secret:
        raise PairingFailed("Sunshine no aceptó la respuesta al reto")
    raw = bytes.fromhex(pairing_secret)
    server_secret, server_signature = raw[:16], raw[16:]

    # 4) Comprobar que el servidor es quien dice ser y que el PIN coincidía.
    try:
        server_cert.public_key().verify(server_signature, server_secret, padding.PKCS1v15(),
                                        hashes.SHA256())
    except InvalidSignature as exc:
        raise PairingFailed("La firma del servidor no es válida") from exc
    expected = hashlib.sha256(client_challenge + server_cert.signature + server_secret).digest()
    if expected != server_hash:
        raise PairingFailed("El servidor no demostró conocer el PIN")

    # 5) Secreto del cliente, firmado con su clave.
    signature = key.sign(client_secret, padding.PKCS1v15(), hashes.SHA256())
    xml = exchange.http(clientpairingsecret=(client_secret + signature).hex())
    if _tag(xml, "paired") != "1":
        raise PairingFailed("Sunshine no aceptó el secreto del cliente")

    # 6) Confirmación por el canal cifrado, ya con el certificado del cliente.
    xml = exchange.https(key_pem, cert_pem, server_cert_pem, phrase="pairchallenge")
    if _tag(xml, "paired") != "1":
        raise PairingFailed("Sunshine no confirmó el emparejamiento")

    accepting.join(timeout)
    if accepted.get("reply", {}).get("status") is not True:
        raise PairingFailed("Sunshine no dio por terminado el emparejamiento")
    return ClientIdentity(name=name, key_pem=key_pem, cert_pem=cert_pem,
                          server_cert_pem=server_cert_pem)
