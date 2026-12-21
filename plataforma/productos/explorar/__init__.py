"""Producto «Explorar el catálogo»: recorrer los registros de la institución y enriquecerlos.

Las fichas y el enriquecimiento los sirve el servicio de catálogo (dueño de los registros), siempre con el token de
quien está en la consola. Aquí se completa la ficha con lo que ya sabe el núcleo: el legajo enlazado (catastro), las
ofertas del Data Space que lo incluyen (embajada) y su historial (notario). Si alguna pieza no responde, la ficha
se enseña igual y lo dice.
"""
from html import escape
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Request

from sdk import fichas as F
from sdk.registro import urn_activo

from . import vistas as V


def montar(nucleo, producto) -> APIRouter:
    r = APIRouter()

    def llamar(req: Request, servicio: str, metodo: str, ruta: str, cuerpo=None, params=None):
        nucleo.yo(req)
        try:
            resp = httpx.request(metodo, f"{nucleo.servicio(servicio)}{ruta}", json=cuerpo, params=params, timeout=20,
                                 headers={"Authorization": f"Bearer {nucleo.token(req)}"})
        except httpx.HTTPError as e:
            raise HTTPException(503, f"el servicio {servicio} no responde: {e}")
        try:
            datos = resp.json()
        except ValueError:
            datos = {"detail": resp.text[:300]}
        if resp.status_code >= 400:
            raise HTTPException(resp.status_code, datos.get("detail") if isinstance(datos, dict) else datos)
        return datos

    # ---------- vistas ----------
    @r.get("")
    def lista_v(req: Request):
        return nucleo.pagina(req, producto.id, "registros", V.LISTA, V.SCRIPT_LISTA, V.ESTILO)

    @r.get("/ficha/{rid}")
    def ficha_v(rid: str, req: Request):
        return nucleo.pagina(req, producto.id, "registros", V.FICHA.replace("{base}", escape(nucleo_base(req))),
                             V.SCRIPT_FICHA, V.ESTILO, datos={"rid": rid})

    def nucleo_base(req: Request) -> str:
        return f"/panel/productos/{producto.id}"

    # ---------- API de las vistas ----------
    @r.get("/api/fichas")
    def fichas(req: Request, q: str = "", coleccion: str = "", solo_enriquecidos: bool = False, pagina: int = 1):
        return llamar(req, "catalogo", "GET", "/fichas", params={"q": q, "coleccion": coleccion, "pagina": pagina,
                                                                 "solo_enriquecidos": str(solo_enriquecidos).lower()})

    @r.get("/api/fichas/{rid}")
    def ficha(rid: str, req: Request):
        quien = nucleo.yo(req)
        d = llamar(req, "catalogo", "GET", f"/fichas/{quote(rid, safe='')}")
        enr = d.get("enriquecimiento") or {}
        # el legajo enlazado (catastro de la institución)
        d["legajo"] = None
        if enr.get("legajo"):
            sig = enr["legajo"]
            a = nucleo.registro.leer(quien.tenant, urn_activo(quien.tenant, sig))
            man = F.valor(a, "manifiesto") or ""
            d["legajo"] = {"signatura": sig, "existe": bool(a), "ark": F.valor(a, "ark"),
                           "visor": f"{nucleo.api_publico}/iiif/visor/{quien.tenant}/{sig}" if a and man else None}
        # las ofertas del Data Space de la institución que incluyen este registro
        colecciones = next((c["valores"] for c in d["campos"] if c["campo"] == "conjuntos"), [])
        try:
            ofertas = llamar(req, "embajada", "GET", "/ofertas")
            d["ofertas"] = [{"id": o["id"], "titulo": o["titulo"], "estado": o["estado"],
                             "condicionesTexto": o.get("condicionesTexto", [])}
                            for o in ofertas if not o.get("conjunto") or o["conjunto"] in colecciones]
        except HTTPException as e:
            d["ofertas"] = [] if e.status_code == 403 else None   # 403: el rol no ve ofertas; no es un fallo
        # su historial en el notario
        try:
            d["actas"] = nucleo.actas(d["urn"])
        except Exception:  # noqa: BLE001  el notario no responde
            d["actas"] = None
        return d

    @r.put("/api/fichas/{rid}/enriquecimiento")
    async def enriquecer(rid: str, req: Request):
        return llamar(req, "catalogo", "PUT", f"/fichas/{quote(rid, safe='')}/enriquecimiento", await req.json())

    @r.delete("/api/fichas/{rid}/enriquecimiento")
    def quitar(rid: str, req: Request):
        return llamar(req, "catalogo", "DELETE", f"/fichas/{quote(rid, safe='')}/enriquecimiento")

    return r
