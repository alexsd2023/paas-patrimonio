"""Registros del catálogo y su capa de enriquecimiento (compartido por el servicio de catálogo y la embajada).

Un RegistroCatalografico llega por cosecha (OAI-PMH) y cada cosecha vuelve a escribir sus campos: es una copia del
catálogo de origen. Lo que la institución añade en el PaaS va en otra entidad, EnriquecimientoRegistro, enlazada
al registro (refRegistro). La cosecha no la toca nunca, así que lo añadido no se pierde ni se mezcla con lo cosechado.
"""
import json
import re
from typing import Any, Dict, List, Optional

TIPO = "RegistroCatalografico"
TIPO_ENRIQ = "EnriquecimientoRegistro"
# Campos cosechados (Dublin Core), en el orden en que se enseñan
CAMPOS_DC = [("titulo", "Título"), ("creadores", "Creadores"), ("colaboradores", "Colaboradores"),
             ("fechas", "Fechas"), ("tipos", "Tipos"), ("materias", "Materias"), ("descripcion", "Descripción"),
             ("idiomas", "Idiomas"), ("cobertura", "Cobertura"), ("formatos", "Formatos"),
             ("identificadores", "Identificadores"), ("fuentes", "Fuentes"), ("relaciones", "Relaciones"),
             ("editores", "Editores"), ("derechos", "Derechos"), ("conjuntos", "Colecciones")]
FECHA = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
SIGNATURA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
URI = re.compile(r"^https?://\S+$")


def valor(e: Optional[dict], k: str) -> Any:
    if not e:
        return None
    v = e.get(k)
    return v.get("value") if isinstance(v, dict) else v


def rid(urn: str) -> str:
    """La parte final de la URN de un registro (lo que va en las rutas)."""
    return urn.rsplit(":", 1)[-1]


def urn_registro(tenant: str, r: str) -> str:
    return f"urn:ngsi-ld:{TIPO}:{tenant}:{r}"


def urn_enriquecimiento(registro_urn: str) -> str:
    return registro_urn.replace(f":{TIPO}:", f":{TIPO_ENRIQ}:", 1)


def lista(v: Any) -> List[str]:
    """Los campos cosechados con varios valores vienen como texto «a | b» (así los guarda el conector)."""
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v).split("|") if x.strip()]


def conjuntos_de(registros: List[dict]) -> List[Dict[str, Any]]:
    """Las colecciones (conjuntos OAI-PMH, «setSpec») de los registros, con cuántos registros tiene cada una."""
    cuenta: Dict[str, int] = {}
    for r in registros:
        for c in set(lista(valor(r, "conjuntos"))):
            cuenta[c] = cuenta.get(c, 0) + 1
    return [{"conjunto": c, "registros": n} for c, n in sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))]


def filtrar(registros: List[dict], conjunto: Optional[str]) -> List[dict]:
    """Todos los registros o, si hay conjunto, solo los de esa colección."""
    if not conjunto:
        return registros
    return [r for r in registros if conjunto in lista(valor(r, "conjuntos"))]


# ---------------------------------------------------------------- enriquecimiento
def normalizar(p: Dict[str, Any]) -> Dict[str, Any]:
    """Valida lo que manda la consola. Devuelve solo los campos con contenido. ValueError si algo no vale."""
    out: Dict[str, Any] = {}
    materias = []
    for m in p.get("materias") or []:
        if isinstance(m, str):
            partes = [x.strip() for x in m.split("|", 1)]
            m = {"etiqueta": partes[0], **({"uri": partes[1]} if len(partes) > 1 and partes[1] else {})}
        etiqueta = str(m.get("etiqueta") or "").strip()
        uri = str(m.get("uri") or "").strip()
        if not etiqueta:
            continue
        if uri and not URI.match(uri):
            raise ValueError(f"materia «{etiqueta}»: la URI debe empezar por http:// o https://")
        materias.append({"etiqueta": etiqueta[:200], **({"uri": uri} if uri else {})})
    if materias:
        out["materias"] = materias
    lugares = [str(x).strip()[:200] for x in (p.get("lugares") or []) if str(x).strip()]
    if lugares:
        out["lugares"] = lugares
    for k in ("fechaDesde", "fechaHasta"):
        f = str(p.get(k) or "").strip()
        if f:
            if not FECHA.match(f):
                raise ValueError(f"{k}: AAAA, AAAA-MM o AAAA-MM-DD")
            out[k] = f
    # «1567» como fecha final llega hasta el 31-12-1567; como inicial, empieza el 01-01
    inicio = lambda f: (f + "-01-01")[:10] if len(f) == 4 else (f + "-01")[:10]  # noqa: E731
    fin = lambda f: f + "-12-31" if len(f) == 4 else (f + "-31")[:10]  # noqa: E731
    if out.get("fechaDesde") and out.get("fechaHasta") and fin(out["fechaHasta"]) < inicio(out["fechaDesde"]):
        raise ValueError("la fecha final es anterior a la inicial")
    nota = str(p.get("nota") or "").strip()
    if nota:
        out["nota"] = nota[:4000]
    legajo = str(p.get("legajo") or "").strip()
    if legajo:
        if not SIGNATURA.match(legajo):
            raise ValueError("legajo: la signatura solo admite letras, cifras, puntos, guiones y guiones bajos")
        out["legajo"] = legajo
    return out


def entidad_enriquecimiento(tenant: str, registro_urn: str, datos: Dict[str, Any], *, por: str,
                            cuando: str) -> Dict[str, Any]:
    """La entidad NGSI-LD. Las listas van como texto JSON: Scorpio compacta las listas de un elemento."""
    P = lambda v: {"type": "Property", "value": v}  # noqa: E731
    e = {"id": urn_enriquecimiento(registro_urn), "type": TIPO_ENRIQ,
         "refRegistro": {"type": "Relationship", "object": registro_urn},
         "editadoPor": P(por), "editadoEn": P(cuando)}
    for k, v in datos.items():
        e[k] = P(json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v)
    return e


def leer_enriquecimiento(e: Optional[dict]) -> Optional[Dict[str, Any]]:
    """De la entidad del catastro a un diccionario limpio (o None)."""
    if not e:
        return None
    out: Dict[str, Any] = {}
    for k in ("materias", "lugares"):
        v = valor(e, k)
        if v:
            try:
                out[k] = json.loads(v) if isinstance(v, str) else v
            except ValueError:
                out[k] = [v]
    for k in ("fechaDesde", "fechaHasta", "nota", "legajo", "editadoPor", "editadoEn"):
        if valor(e, k):
            out[k] = valor(e, k)
    return out


def ref_registro(e: dict) -> Optional[str]:
    r = e.get("refRegistro")
    return r.get("object") if isinstance(r, dict) else r


def mapa_enriquecimientos(entidades: List[dict]) -> Dict[str, Dict[str, Any]]:
    """URN del registro → su enriquecimiento."""
    return {ref_registro(e): leer_enriquecimiento(e) for e in entidades if ref_registro(e)}
