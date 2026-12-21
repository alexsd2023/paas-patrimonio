"""Identidades descentralizadas (did:key, curva P-256) y credenciales verificables en JWT.

Lo usan la embajada del Data Space (emisor de credenciales de las instituciones del PaaS) y los scripts de
comprobación (presentaciones que una institución entrega al verificador de FIWARE).

    did:key   ES256 (P-256), clave pública comprimida con prefijo multicodec 0x1200, en base58btc ('z…')
    VC        JWT con la forma «jwt_vc» de W3C VC Data Model 1.1 (la que acepta el VCVerifier de FIWARE)
    VP        JWT firmado por el titular que envuelve una o varias VC (grant_type=vp_token)
"""
import json
import time
import uuid
from typing import Any, Dict, List, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_P256_PUB = b"\x80\x24"   # multicodec p256-pub (0x1200) en varint


def b58encode(datos: bytes) -> str:
    n = int.from_bytes(datos, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = _B58[r] + s
    return "1" * (len(datos) - len(datos.lstrip(b"\0"))) + s


def b58decode(texto: str) -> bytes:
    n = 0
    for c in texto:
        n = n * 58 + _B58.index(c)
    cuerpo = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(texto) - len(texto.lstrip("1"))) + cuerpo


class Identidad:
    """Un par de claves P-256 y su did:key."""

    def __init__(self, clave: ec.EllipticCurvePrivateKey):
        self.clave = clave
        comprimida = clave.public_key().public_bytes(serialization.Encoding.X962,
                                                     serialization.PublicFormat.CompressedPoint)
        self.did = "did:key:z" + b58encode(_P256_PUB + comprimida)

    @classmethod
    def nueva(cls) -> "Identidad":
        return cls(ec.generate_private_key(ec.SECP256R1()))

    @classmethod
    def desde_pem(cls, pem: bytes) -> "Identidad":
        return cls(serialization.load_pem_private_key(pem, password=None))

    def pem(self) -> bytes:
        return self.clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption())

    @property
    def kid(self) -> str:
        return f"{self.did}#{self.did.split(':')[-1]}"

    def firmar(self, payload: Dict[str, Any]) -> str:
        return jwt.encode(payload, self.clave, algorithm="ES256", headers={"kid": self.kid, "typ": "JWT"})


def clave_publica(did: str) -> ec.EllipticCurvePublicKey:
    """La clave pública de un did:key P-256 (para verificar sus firmas)."""
    if not did.startswith("did:key:z"):
        raise ValueError("solo did:key")
    crudo = b58decode(did[len("did:key:z"):])
    if not crudo.startswith(_P256_PUB):
        raise ValueError("el did:key no es P-256")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), crudo[len(_P256_PUB):])


def emitir_credencial(emisor: Identidad, *, titular: str, tipo: str, sujeto: Dict[str, Any],
                      validez_dias: int = 365, ahora: Optional[int] = None) -> str:
    """Una credencial verificable (jwt_vc) del emisor para el titular."""
    t = int(ahora if ahora is not None else time.time())
    vc = {
        "@context": ["https://www.w3.org/2018/credentials/v1"],
        "id": f"urn:uuid:{uuid.uuid4()}",
        "type": ["VerifiableCredential", tipo],
        "issuer": emisor.did,
        "issuanceDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)),
        "credentialSubject": {"id": titular, **sujeto},
    }
    return emisor.firmar({"iss": emisor.did, "sub": titular, "jti": vc["id"], "nbf": t,
                          "exp": t + validez_dias * 86400, "vc": vc})


def presentacion(titular: Identidad, credenciales: List[str], audiencia: Optional[str] = None) -> str:
    """Una presentación verificable (VP) firmada por el titular, como la pide el verificador (vp_token)."""
    vp = {"@context": ["https://www.w3.org/2018/credentials/v1"], "type": ["VerifiablePresentation"],
          "verifiableCredential": credenciales, "holder": titular.did}
    t = int(time.time())
    carga = {"iss": titular.did, "sub": titular.did, "jti": f"urn:uuid:{uuid.uuid4()}", "nbf": t, "exp": t + 300,
             "vp": vp}
    if audiencia:
        carga["aud"] = audiencia
    return titular.firmar(carga)


def leer_credencial(token: str, emisor: Optional[str] = None) -> Dict[str, Any]:
    """Verifica la firma de una jwt_vc emitida con did:key y devuelve su contenido."""
    sin_verificar = jwt.decode(token, options={"verify_signature": False})
    iss = sin_verificar.get("iss", "")
    if emisor and iss != emisor:
        raise ValueError(f"emisor inesperado: {iss}")
    return jwt.decode(token, clave_publica(iss), algorithms=["ES256"], options={"verify_aud": False})


def a_json(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))
