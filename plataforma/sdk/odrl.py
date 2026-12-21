"""Políticas ODRL del Data Space: la de la oferta (lo que se acuerda) y la de acceso (lo que se hace cumplir).

Dos documentos distintos a propósito:

* La política de la **oferta** es la que se publica en el catálogo (DCAT) y firma el contrato: permiso de
  lectura y, además, deberes (citar) y prohibiciones (uso comercial, entrenar IA) que la puerta no puede
  comprobar en cada petición, pero que quedan acordados y en el notario.
* La política de **acceso** es la que la embajada carga en el ODRL-PAP de FIWARE, que la traduce a Rego para el
  OPA que consulta APISIX en cada petición: solo lo comprobable (quién, qué ruta, qué acción).
"""
from typing import Any, Dict, List, Optional

CONTEXTO = {
    "odrl": "http://www.w3.org/ns/odrl/2/",
    "dct": "http://purl.org/dc/terms/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "paas": "https://paas-patrimonio.example/vocab/dataspace#",
}
CONDICIONES = {
    # id: (texto para personas, cómo se expresa en ODRL)
    "cita": ("Citar la fuente", "deber"),
    "no_comercial": ("Sin uso comercial", "prohibicion"),
    "sin_ia": ("Sin entrenar modelos de IA", "prohibicion"),
    "sin_copia": ("Solo consulta: sin copia masiva", "prohibicion"),
}


def ruta_registros(oferta_id: str) -> str:
    """La ruta pública por la que un participante externo lee los registros de una oferta."""
    return f"/ds/ofertas/{oferta_id}/registros"


def politica_oferta(*, oferta_urn: str, proveedor: str, condiciones: List[str],
                    caduca: Optional[str] = None) -> Dict[str, Any]:
    """La política de la oferta: lo que se publica y se acuerda en el contrato."""
    desconocidas = sorted(set(condiciones) - set(CONDICIONES))
    if desconocidas:
        raise ValueError(f"condiciones desconocidas: {', '.join(desconocidas)}")
    permiso: Dict[str, Any] = {"odrl:target": oferta_urn, "odrl:assigner": proveedor,
                               "odrl:action": {"@id": "odrl:read"}}
    if caduca:
        permiso["odrl:constraint"] = [{"odrl:leftOperand": "odrl:dateTime", "odrl:operator": {"@id": "odrl:lteq"},
                                       "odrl:rightOperand": {"@value": caduca, "@type": "xsd:date"}}]
    if "cita" in condiciones:
        permiso["odrl:duty"] = [{"odrl:action": {"@id": "odrl:attribute"}}]
    prohibiciones = []
    if "no_comercial" in condiciones:
        prohibiciones.append({"odrl:target": oferta_urn, "odrl:action": {"@id": "odrl:commercialize"}})
    if "sin_ia" in condiciones:
        prohibiciones.append({"odrl:target": oferta_urn, "odrl:action": {"@id": "paas:entrenarModelo"}})
    if "sin_copia" in condiciones:
        prohibiciones.append({"odrl:target": oferta_urn, "odrl:action": {"@id": "odrl:reproduce"}})
    pol: Dict[str, Any] = {"@context": CONTEXTO, "@id": f"{oferta_urn}:politica", "odrl:uid": f"{oferta_urn}:politica",
                           "@type": "odrl:Offer", "odrl:permission": [permiso]}
    if prohibiciones:
        pol["odrl:prohibition"] = prohibiciones
    return pol


def politica_acceso(*, contrato_urn: str, oferta_id: str, proveedor: str, consumidor_did: str) -> Dict[str, Any]:
    """La política que se carga en el ODRL-PAP: el consumidor (su DID) puede leer (GET) la ruta de la oferta."""
    return {
        "@context": {"odrl": CONTEXTO["odrl"]},
        "@id": contrato_urn,
        "odrl:uid": contrato_urn,
        "@type": "odrl:Policy",
        "odrl:permission": {
            "odrl:assigner": proveedor,
            "odrl:target": {
                "@type": "odrl:AssetCollection",
                "odrl:source": "urn:asset",
                "odrl:refinement": [{"@type": "odrl:Constraint", "odrl:leftOperand": "http:path",
                                     "odrl:operator": "odrl:eq", "odrl:rightOperand": ruta_registros(oferta_id)}],
            },
            "odrl:assignee": consumidor_did,
            "odrl:action": "odrl:read",
        },
    }


def id_politica(contrato_urn: str) -> str:
    """El id con el que se guarda en el PAP (PUT /policy/{id}): sin caracteres raros."""
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in contrato_urn.split(":", 2)[-1])[:120]


def texto_condiciones(condiciones: List[str]) -> List[str]:
    return [CONDICIONES[c][0] for c in condiciones if c in CONDICIONES]
