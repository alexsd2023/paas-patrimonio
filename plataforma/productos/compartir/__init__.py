"""Producto «Compartir registros»: la cara en la consola de la embajada (Data Space entre instituciones).

No guarda nada: cada llamada va a la embajada con el token de quien está en la consola, y es la embajada la que
comprueba roles, contratos y condiciones."""
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Request

from . import vistas as V


def montar(nucleo, producto) -> APIRouter:
    r = APIRouter()
    embajada = nucleo.servicio("embajada")

    def llamar(req: Request, metodo: str, ruta: str, cuerpo=None, params=None):
        nucleo.yo(req)                                   # sin sesión, 401 antes de salir
        try:
            resp = httpx.request(metodo, f"{embajada}{ruta}", json=cuerpo, params=params, timeout=20,
                                 headers={"Authorization": f"Bearer {nucleo.token(req)}"})
        except httpx.HTTPError as e:
            raise HTTPException(503, f"la embajada no responde: {e}")
        try:
            datos = resp.json()
        except ValueError:
            datos = {"detail": resp.text[:300]}
        if resp.status_code >= 400:
            raise HTTPException(resp.status_code, datos.get("detail") if isinstance(datos, dict) else datos)
        return datos

    # ---------- vistas ----------
    @r.get("")
    def ofertas_v(req: Request):
        return nucleo.pagina(req, producto.id, "ofertas", V.OFERTAS, V.SCRIPT + V.SCRIPT_OFERTAS, V.ESTILO)

    @r.get("/disponibles")
    def disponibles_v(req: Request):
        return nucleo.pagina(req, producto.id, "disponibles", V.DISPONIBLES, V.SCRIPT + V.SCRIPT_DISPONIBLES, V.ESTILO)

    @r.get("/contratos")
    def contratos_v(req: Request):
        return nucleo.pagina(req, producto.id, "contratos", V.CONTRATOS, V.SCRIPT + V.SCRIPT_CONTRATOS, V.ESTILO)

    # ---------- API de las vistas (todo a la embajada) ----------
    @r.get("/api/ofertas")
    def ofertas(req: Request):
        return llamar(req, "GET", "/ofertas")

    @r.get("/api/conjuntos")
    def conjuntos(req: Request):
        return llamar(req, "GET", "/conjuntos")

    @r.post("/api/ofertas")
    async def ofrecer(req: Request):
        return llamar(req, "POST", "/ofertas", await req.json())

    @r.delete("/api/ofertas/{oid}")
    def retirar_oferta(oid: str, req: Request):
        return llamar(req, "DELETE", f"/ofertas/{quote(oid, safe='')}")

    @r.get("/api/disponibles")
    def disponibles(req: Request):
        return llamar(req, "GET", "/disponibles")

    @r.post("/api/disponibles/{oid}/contrato")
    async def aceptar(oid: str, proveedor: str, req: Request):
        return llamar(req, "POST", f"/ofertas/{quote(oid, safe='')}/contratos", await req.json(),
                      params={"proveedor": proveedor})

    @r.get("/api/disponibles/{oid}/registros")
    def leer(oid: str, proveedor: str, req: Request, limite: int = 100, desde: int = 0):
        return llamar(req, "GET", f"/ofertas/{quote(oid, safe='')}/registros",
                      params={"proveedor": proveedor, "limite": limite, "desde": desde})

    @r.get("/api/contratos")
    def contratos(req: Request):
        return llamar(req, "GET", "/contratos")

    @r.delete("/api/contratos/{cid}")
    def retirar_contrato(cid: str, req: Request):
        return llamar(req, "DELETE", f"/contratos/{quote(cid, safe='')}")

    @r.get("/api/identidad")
    def identidad(req: Request):
        return llamar(req, "GET", "/identidad")

    return r
