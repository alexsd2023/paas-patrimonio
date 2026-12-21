"""Explorar el catálogo: fichas, búsqueda, colecciones y la capa de enriquecimiento (que la cosecha no toca)."""
import json

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from sdk import fichas as F
from sdk.conectores import Contexto
from sdk.identidad import Identidad, NoAutorizado, token_de
from services.catalogo.fichas import crear_router
from services.procedencia.app import PAAS, tripletas
from tests.test_dataspace import Pub, Verif as VerifDS
from tests.test_gemelo_patrimonial import Catastro

A, B = "archivo-villanueva", "universidad-flotas"


class Verif(VerifDS):
    P = {**VerifDS.P, "lector-a": Identidad("visitante", A, ["lector"])}


def reg(t, h, titulo, conjuntos, **mas):
    P = lambda v: {"type": "Property", "value": v}  # noqa: E731
    return {"id": F.urn_registro(t, h), "type": F.TIPO, "titulo": P(titulo), "conjuntos": P(conjuntos),
            "identificadorOai": P(f"oai:villanueva:{h}"), "origen": P("https://atom.villanueva.example/oai"),
            "cosechadoEn": P("2026-12-20T10:00:00+00:00"), **{k: P(v) for k, v in mas.items()}}


@pytest.fixture
def entorno():
    cat, pub = Catastro(), Pub()
    cat.crear(A, reg(A, "r1", "Testamento de Diego de Villanueva", "notariales | 1560", creadores="Juan de Orduña, escribano",
                     fechas="1567"))
    cat.crear(A, reg(A, "r2", "Carta de dote de Isabel de Cárdenas", "notariales", fechas="1563"))
    cat.crear(A, reg(A, "r3", "Carta del corregidor al concejo", "cartas"))
    cat.crear(B, reg(B, "u1", "Libro de grados", "grados"))
    v = Verif()

    def yo(authorization: str = Header(None), x_access_token: str = Header(None)):
        try:
            return v.verificar(token_de(authorization, x_access_token))
        except NoAutorizado as e:
            raise HTTPException(e.codigo, e.motivo)
    app = FastAPI()
    app.include_router(crear_router(cat, pub, yo))
    return TestClient(app), cat, pub


def h(t):
    return {"Authorization": f"Bearer {t}"}


def test_recorrer_buscar_y_paginar(entorno):
    c, cat, pub = entorno
    assert c.get("/fichas").status_code == 401
    d = c.get("/fichas", headers=h("pa-a")).json()
    assert d["enCatalogo"] == 3 and d["total"] == 3
    assert [x["titulo"] for x in d["filas"]] == ["Carta de dote de Isabel de Cárdenas", "Carta del corregidor al concejo",
                                                 "Testamento de Diego de Villanueva"]          # por título
    assert d["colecciones"][0] == {"conjunto": "notariales", "registros": 2}
    assert d["filas"][2]["colecciones"] == ["notariales", "1560"] and d["filas"][2]["id"] == "r1"
    assert c.get("/fichas", params={"coleccion": "notariales"}, headers=h("pa-a")).json()["total"] == 2
    assert [x["id"] for x in c.get("/fichas", params={"q": "orduña 1567"}, headers=h("pa-a")).json()["filas"]] == ["r1"]
    p = c.get("/fichas", params={"por_pagina": 5, "pagina": 9}, headers=h("pa-a")).json()
    assert p["pagina"] == 1 and p["paginas"] == 1                                               # página fuera de rango
    assert c.get("/fichas", headers=h("ar-b")).json()["enCatalogo"] == 1                       # cada institución, lo suyo


def test_ficha_y_enriquecimiento(entorno):
    c, cat, pub = entorno
    f = c.get("/fichas/r1", headers=h("lector-a")).json()
    assert f["campos"][0] == {"campo": "titulo", "etiqueta": "Título", "valores": ["Testamento de Diego de Villanueva"]}
    assert {"campo": "conjuntos", "etiqueta": "Colecciones", "valores": ["notariales", "1560"]} in f["campos"]
    assert f["origen"]["identificadorOai"] == "oai:villanueva:r1" and f["enriquecimiento"] is None
    assert f["puedeEnriquecer"] is False
    assert c.get("/fichas/u1", headers=h("ar-a")).status_code == 404                            # no es suyo
    cuerpo = {"materias": ["Testamentos | http://vocab.getty.edu/aat/300027759", "Comercio"], "fechaDesde": "1567-03",
              "fechaHasta": "1567", "lugares": ["Villanueva", ""], "legajo": "AV-PN-1567-033", "nota": " Revisado "}
    assert c.put("/fichas/r1/enriquecimiento", json=cuerpo, headers=h("lector-a")).status_code == 403
    for malo, campo in (({"fechaDesde": "marzo"}, "fechaDesde"), ({"materias": ["X | ftp://x"]}, "URI"),
                        ({"legajo": "con espacios"}, "legajo"), ({"fechaDesde": "1570", "fechaHasta": "1560"}, "anterior"),
                        ({}, "nada que guardar")):
        r = c.put("/fichas/r1/enriquecimiento", json=malo, headers=h("ar-a"))
        assert r.status_code == 422 and campo in r.json()["detail"], malo
    r = c.put("/fichas/r1/enriquecimiento", json=cuerpo, headers=h("pa-a"))
    assert r.status_code == 200, r.text
    assert r.json()["cambiados"] == ["fechaDesde", "fechaHasta", "legajo", "lugares", "materias", "nota"]
    e = cat.leer(A, "urn:ngsi-ld:EnriquecimientoRegistro:archivo-villanueva:r1")
    assert e["refRegistro"]["object"] == F.urn_registro(A, "r1") and json.loads(e["materias"]["value"])[0]["uri"]
    f = c.get("/fichas/r1", headers=h("ar-a")).json()["enriquecimiento"]
    assert f["materias"] == [{"etiqueta": "Testamentos", "uri": "http://vocab.getty.edu/aat/300027759"},
                             {"etiqueta": "Comercio"}]
    assert f["lugares"] == ["Villanueva"] and f["nota"] == "Revisado" and f["editadoPor"] == "paleografa-test"
    ev = pub.de("catalogo.enriquecimiento")[0]
    assert ev["subject"] == F.urn_registro(A, "r1") and ev["data"]["accion"] == "guardado" and ev["tenant"] == A
    # editar: se sustituye entero (un campo vaciado desaparece) y solo constan los campos que cambian
    r = c.put("/fichas/r1/enriquecimiento", json={**cuerpo, "nota": ""}, headers=h("ar-a")).json()
    assert r["cambiados"] == ["nota"] and "nota" not in c.get("/fichas/r1", headers=h("ar-a")).json()["enriquecimiento"]
    # se busca también por lo enriquecido, y se puede filtrar
    assert [x["id"] for x in c.get("/fichas", params={"q": "testamentos villanueva"}, headers=h("ar-a")).json()["filas"]] == ["r1"]
    d = c.get("/fichas", params={"solo_enriquecidos": "true"}, headers=h("ar-a")).json()
    assert [x["id"] for x in d["filas"]] == ["r1"] and d["filas"][0]["enriquecido"]
    # quitar
    assert c.delete("/fichas/r2/enriquecimiento", headers=h("ar-a")).status_code == 404
    assert c.delete("/fichas/r1/enriquecimiento", headers=h("ar-a")).json() == {"borrado": True}
    assert c.get("/fichas/r1", headers=h("ar-a")).json()["enriquecimiento"] is None
    assert [x["data"]["accion"] for x in pub.de("catalogo.enriquecimiento")] == ["guardado", "guardado", "borrado"]


def test_la_cosecha_no_toca_el_enriquecimiento(entorno):
    c, cat, pub = entorno
    c.put("/fichas/r2/enriquecimiento", json={"materias": ["Dotes"], "nota": "Firma autógrafa"}, headers=h("ar-a"))
    ctx = Contexto(tenant=A, registro=cat, http=None)
    # la siguiente cosecha trae el registro con otro título
    assert ctx.inscribir(reg(A, "r2", "Carta de dote (corregida en origen)", "notariales")) == "actualizada"
    f = c.get("/fichas/r2", headers=h("ar-a")).json()
    assert f["campos"][0]["valores"] == ["Carta de dote (corregida en origen)"]
    assert f["enriquecimiento"]["materias"] == [{"etiqueta": "Dotes"}] and f["enriquecimiento"]["nota"] == "Firma autógrafa"


def test_el_data_space_entrega_el_enriquecimiento(entorno):
    from services.embajada.app import Almacen, crear_app
    c, cat, pub = entorno
    c.put("/fichas/r1/enriquecimiento", json={"materias": ["Testamentos"], "fechaDesde": "1567"}, headers=h("ar-a"))
    emb = TestClient(crear_app(registro=cat, verificador=Verif(), almacen=Almacen(), publicar=Pub()))
    emb.post("/ofertas", json={"id": "notariales", "titulo": "Notariales", "conjunto": "notariales"}, headers=h("ar-a"))
    emb.post("/ofertas/notariales/contratos", params={"proveedor": A}, json={"acepto": True}, headers=h("ar-b"))
    rs = emb.get("/ofertas/notariales/registros", params={"proveedor": A}, headers=h("ar-b")).json()["registros"]
    r1 = next(x for x in rs if x["id"].endswith(":r1"))
    assert r1["enriquecimiento"]["materias"] == [{"etiqueta": "Testamentos"}] and r1["enriquecimiento"]["fechaDesde"] == "1567"
    assert "editadoPor" not in r1["enriquecimiento"]           # quién editó no sale de la institución
    assert "enriquecimiento" not in next(x for x in rs if x["id"].endswith(":r2"))


def test_acta_del_notario():
    ev = json.load(open("contracts/ejemplos/catalogo.enriquecimiento.json"))
    g = tripletas(ev)
    assert {str(o) for o in g.objects(None, PAAS.tipoActa)} == {"enriquecimiento-guardado"}
    assert ev["subject"] in {str(o) for o in g.objects(None, PAAS.sobre)}
    det = " ".join(str(o) for o in g.objects(None, PAAS.detalle))
    assert "fecha inicial, fecha final, materias" in det and "m.ortega" in det


def test_el_producto_en_la_consola(monkeypatch, entorno):
    import productos.explorar as producto
    from services.panel.app import COOKIE, crear_app as consola
    from services.embajada.app import Almacen, crear_app as embajada
    c, cat, pub = entorno
    emb = TestClient(embajada(registro=cat, verificador=Verif(), almacen=Almacen(), publicar=Pub()))
    emb.post("/ofertas", json={"id": "notariales", "titulo": "Notariales", "conjunto": "notariales", "condiciones": ["cita"]},
             headers=h("ar-a"))
    emb.post("/ofertas", json={"id": "cartas", "titulo": "Cartas", "conjunto": "cartas"}, headers=h("ar-a"))
    cat.crear(A, {"id": "urn:ngsi-ld:ActivoPatrimonial:archivo-villanueva:AV-PN-1567-033", "type": "ActivoPatrimonial",
                  "ark": {"type": "Property", "value": "ark:/99999/archivo-villanueva-AV-PN-1567-033"},
                  "manifiesto": {"type": "Property", "value": "http://srv:9080/iiif/3/x/manifest"}})

    def peticion(metodo, url, json=None, params=None, timeout=None, headers=None):
        for base, cli in (("http://catalogo", c), ("http://embajada", emb)):
            if url.startswith(base):
                return cli.request(metodo, url[len(base):], json=json, params=params, headers=headers)
        raise AssertionError(url)
    monkeypatch.setattr(producto.httpx, "request", peticion)
    app = consola(registro=cat, verificador=Verif(), expedientes=None, keycloak_interno="http://kc",
                  procedencia="http://127.0.0.1:9", api_publico="http://srv:9080", enlaces={},
                  servicios={"catalogo": "http://catalogo", "embajada": "http://embajada",
                             "instituciones": "http://127.0.0.1:9"})
    k = TestClient(app)
    k.cookies.set(COOKIE, "ar-a")
    B_ = "/panel/productos/explorar"
    assert k.get(B_).status_code == 200 and k.get(f"{B_}/ficha/r1").status_code == 200
    assert k.get(f"{B_}/api/fichas", params={"coleccion": "cartas"}).json()["total"] == 1
    assert k.put(f"{B_}/api/fichas/r1/enriquecimiento", json={"legajo": "AV-PN-1567-033", "materias": ["Testamentos"]}).status_code == 200
    f = k.get(f"{B_}/api/fichas/r1").json()
    assert f["legajo"] == {"signatura": "AV-PN-1567-033", "existe": True, "ark": "ark:/99999/archivo-villanueva-AV-PN-1567-033",
                           "visor": "http://srv:9080/iiif/visor/archivo-villanueva/AV-PN-1567-033"}
    assert [o["id"] for o in f["ofertas"]] == ["notariales"]          # está en «notariales», no en «cartas»
    assert f["actas"] is None                                         # el notario no responde: la ficha sale igual
    assert k.put(f"{B_}/api/fichas/r1/enriquecimiento", json={"fechaDesde": "x"}).status_code == 422
    assert k.delete(f"{B_}/api/fichas/r1/enriquecimiento").json() == {"borrado": True}
