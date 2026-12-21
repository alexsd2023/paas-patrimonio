"""Fichas del catálogo de una institución: recorrer sus registros y enriquecerlos.

Lectura: cualquier persona de la institución. Enriquecer: archivera, paleógrafa o quien administra la institución.
Cada cambio del enriquecimiento emite «catalogo.enriquecimiento» y el notario levanta acta sobre el registro.
"""
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from sdk import fichas as F
from sdk.eventos import nuevo_evento
from sdk.identidad import Identidad

log = logging.getLogger("catalogo.fichas")
PUEDEN_ENRIQUECER = {"archivera", "paleografa", "admin-institucion"}
MAXIMO = 1000          # walking skeleton: se lee el catálogo entero y se filtra aquí


def crear_router(registro, publicar: Optional[Callable[[dict], None]], yo) -> APIRouter:
    r = APIRouter()

    def mio(quien: Identidad) -> str:
        if not quien.tenant:
            raise HTTPException(403, "tu usuario no pertenece a ninguna institución")
        return quien.tenant

    def enriquecimientos(t: str) -> Dict[str, Dict[str, Any]]:
        return F.mapa_enriquecimientos(registro.listar(t, F.TIPO_ENRIQ, limite=MAXIMO))

    @r.get("/fichas")
    def fichas(coleccion: str = "", q: str = "", solo_enriquecidos: bool = False, pagina: int = 1,
               por_pagina: int = 25, quien: Identidad = Depends(yo)):
        t = mio(quien)
        todos = registro.listar(t, F.TIPO, limite=MAXIMO)
        enr = enriquecimientos(t)
        filas = F.filtrar(todos, coleccion or None)
        if solo_enriquecidos:
            filas = [x for x in filas if x["id"] in enr]
        if q.strip():
            palabras = q.lower().split()
            def texto(x):
                e = enr.get(x["id"]) or {}
                partes = [str(F.valor(x, k) or "") for k, _ in F.CAMPOS_DC]
                partes += [m.get("etiqueta", "") for m in e.get("materias", [])] + e.get("lugares", []) + [e.get("nota", ""), e.get("legajo", "")]
                return " ".join(partes).lower()
            filas = [x for x in filas if all(p in texto(x) for p in palabras)]
        filas.sort(key=lambda x: str(F.valor(x, "titulo") or "").lower())
        por_pagina = min(max(por_pagina, 5), 100)
        paginas = max(1, -(-len(filas) // por_pagina))
        pagina = min(max(pagina, 1), paginas)
        trozo = filas[(pagina - 1) * por_pagina: pagina * por_pagina]
        return {"total": len(filas), "enCatalogo": len(todos), "pagina": pagina, "paginas": paginas,
                "colecciones": F.conjuntos_de(todos), "limite": MAXIMO,
                "filas": [{"id": F.rid(x["id"]), "urn": x["id"], "titulo": F.valor(x, "titulo"),
                           "creadores": F.lista(F.valor(x, "creadores")), "fechas": F.lista(F.valor(x, "fechas")),
                           "colecciones": F.lista(F.valor(x, "conjuntos")), "enriquecido": x["id"] in enr}
                          for x in trozo]}

    def leer_registro(t: str, rid: str) -> dict:
        e = registro.leer(t, F.urn_registro(t, rid))
        if not e or e.get("type") != F.TIPO:
            raise HTTPException(404, "no hay ningún registro con ese identificador en tu catálogo")
        return e

    @r.get("/fichas/{rid}")
    def ficha(rid: str, quien: Identidad = Depends(yo)):
        t = mio(quien)
        e = leer_registro(t, rid)
        return {"id": rid, "urn": e["id"],
                "campos": [{"campo": k, "etiqueta": et, "valores": F.lista(F.valor(e, k)) if k != "descripcion" else [F.valor(e, k)]}
                           for k, et in F.CAMPOS_DC if F.valor(e, k)],
                "origen": {"endpoint": F.valor(e, "origen"), "identificadorOai": F.valor(e, "identificadorOai"),
                           "cosechadoEn": F.valor(e, "cosechadoEn"), "modificadoEnOrigen": F.valor(e, "modificadoEnOrigen")},
                "enriquecimiento": F.leer_enriquecimiento(registro.leer(t, F.urn_enriquecimiento(e["id"]))),
                "puedeEnriquecer": bool(PUEDEN_ENRIQUECER & set(quien.roles))}

    def emitir(t: str, urn: str, data: dict) -> None:
        if not publicar:
            return
        try:
            publicar(nuevo_evento("catalogo.enriquecimiento", tenant=t, subject=urn,
                                  source=f"/tenants/{t}/servicios/catalogo", data=data))
        except Exception as ex:  # el notario no tumba la edición, pero queda en el registro del servicio
            log.error("no se pudo publicar catalogo.enriquecimiento: %s", ex)

    def exigir(quien: Identidad) -> None:
        if not PUEDEN_ENRIQUECER & set(quien.roles):
            raise HTTPException(403, "enriquecer el catálogo es para archivera, paleógrafa o quien administra la institución")

    @r.put("/fichas/{rid}/enriquecimiento")
    def enriquecer(rid: str, p: Dict[str, Any] = Body(...), quien: Identidad = Depends(yo)):
        t = mio(quien)
        exigir(quien)
        e = leer_registro(t, rid)
        try:
            datos = F.normalizar(p)
        except ValueError as ex:
            raise HTTPException(422, str(ex))
        urn_e = F.urn_enriquecimiento(e["id"])
        antes = F.leer_enriquecimiento(registro.leer(t, urn_e)) or {}
        if not datos:
            raise HTTPException(422, "no hay nada que guardar (para quitar el enriquecimiento, bórralo)")
        cuando = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if antes:
            registro.borrar(t, urn_e)      # se sustituye entera: un campo vaciado desaparece
        estado = registro.crear(t, F.entidad_enriquecimiento(t, e["id"], datos, por=quien.usuario, cuando=cuando))
        if estado >= 400:
            raise HTTPException(502, f"el catastro respondió {estado}")
        cambiados = sorted(k for k in set(datos) | (set(antes) - {"editadoPor", "editadoEn"}) if datos.get(k) != antes.get(k))
        emitir(t, e["id"], {"registro": e["id"], "accion": "guardado", "campos": cambiados or ["sin-cambios"],
                            "titulo": str(F.valor(e, "titulo") or "")[:200], "por": quien.usuario})
        return {**datos, "editadoPor": quien.usuario, "editadoEn": cuando, "cambiados": cambiados}

    @r.delete("/fichas/{rid}/enriquecimiento")
    def quitar(rid: str, quien: Identidad = Depends(yo)):
        t = mio(quien)
        exigir(quien)
        e = leer_registro(t, rid)
        urn_e = F.urn_enriquecimiento(e["id"])
        antes = F.leer_enriquecimiento(registro.leer(t, urn_e))
        if not antes:
            raise HTTPException(404, "este registro no tiene enriquecimiento")
        registro.borrar(t, urn_e)
        emitir(t, e["id"], {"registro": e["id"], "accion": "borrado",
                            "campos": sorted(set(antes) - {"editadoPor", "editadoEn"}),
                            "titulo": str(F.valor(e, "titulo") or "")[:200], "por": quien.usuario})
        return {"borrado": True}

    return r
