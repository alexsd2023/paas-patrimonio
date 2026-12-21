"""Data Space: identidades did:key, credenciales, políticas ODRL y la embajada (ofertas, contratos y lecturas)."""
import json
from datetime import date, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from sdk import did as D
from sdk import odrl
from sdk.contratos import validar
from sdk.identidad import Identidad, NoAutorizado
from services.embajada.app import TIPO_CREDENCIAL, Almacen, crear_app, filtrar
from services.procedencia.app import PAAS, tripletas
from tests.test_gemelo_patrimonial import Catastro

A, B = "archivo-villanueva", "universidad-flotas"


class Verif:
    P = {"ad-a": Identidad("admin-a", A, ["admin-institucion"]),
         "ar-a": Identidad("m.ortega", A, ["archivera"]),
         "pa-a": Identidad("paleografa-test", A, ["paleografa"]),
         "ad-b": Identidad("p.ruiz", B, ["admin-institucion"]),
         "ar-b": Identidad("l.mora", B, ["archivera"]),
         "paas": Identidad("operador", "paas", ["admin-paas"])}

    def verificar(self, t):
        if t not in self.P:
            raise NoAutorizado(401, "token no válido")
        return self.P[t]


class Pub:
    def __init__(self):
        self.ev = []

    def __call__(self, e):
        self.ev.append(validar(e))      # todo lo que sale cumple su contrato

    def de(self, tipo):
        return [e for e in self.ev if e["type"] == tipo]


class FiwareFalso:
    def __init__(self):
        self.politicas, self.emisores = {}, {}

    def poner_politica(self, pid, pol):
        self.politicas[pid] = pol

    def quitar_politica(self, pid):
        self.politicas.pop(pid, None)

    def registrar_emisor(self, did, tipos):
        self.emisores[did] = tipos


def h(tok):
    return {"Authorization": f"Bearer {tok}"}


def registro_cat(t, n, conjunto):
    return {"id": f"urn:ngsi-ld:RegistroCatalografico:{t}:r{n}", "type": "RegistroCatalografico",
            "titulo": {"type": "Property", "value": f"Escritura {n}"},
            "conjuntos": {"type": "Property", "value": conjunto}}


@pytest.fixture
def entorno():
    cat, pub, fw = Catastro(), Pub(), FiwareFalso()
    for n, cj in ((1, "notariales | 1560"), (2, "notariales"), (3, "cartas")):
        cat.crear(A, registro_cat(A, n, cj))
    externos = {}
    app = crear_app(registro=cat, verificador=Verif(), almacen=Almacen(), publicar=pub, fiware=fw,
                    api_publico="https://paas.test", verificar_externo=lambda tok: externos[tok])
    return TestClient(app), cat, pub, fw, externos, app


# ---------------------------------------------------------------- did:key y credenciales
def test_did_key_y_credenciales():
    emisor, titular = D.Identidad.nueva(), D.Identidad.nueva()
    assert emisor.did.startswith("did:key:zDn")                      # P-256 en base58btc
    assert D.clave_publica(emisor.did).public_numbers() == emisor.clave.public_key().public_numbers()
    assert D.b58decode(D.b58encode(b"\0\0abc")) == b"\0\0abc"
    assert D.Identidad.desde_pem(emisor.pem()).did == emisor.did
    vc = D.emitir_credencial(emisor, titular=titular.did, tipo=TIPO_CREDENCIAL, sujeto={"institucion": A})
    c = D.leer_credencial(vc, emisor=emisor.did)
    assert c["vc"]["type"] == ["VerifiableCredential", TIPO_CREDENCIAL]
    assert c["vc"]["credentialSubject"] == {"id": titular.did, "institucion": A} and c["sub"] == titular.did
    with pytest.raises(ValueError):
        D.leer_credencial(vc, emisor=titular.did)
    otro = D.emitir_credencial(D.Identidad.nueva(), titular=titular.did, tipo="X", sujeto={})
    falsa = vc.rsplit(".", 1)[0] + "." + otro.rsplit(".", 1)[1]      # firma de otro emisor
    with pytest.raises(jwt.InvalidSignatureError):
        D.leer_credencial(falsa)
    vp = D.presentacion(titular, [vc], audiencia="https://verificador")
    carga = jwt.decode(vp, D.clave_publica(titular.did), algorithms=["ES256"], audience="https://verificador")
    assert carga["vp"]["holder"] == titular.did and carga["vp"]["verifiableCredential"] == [vc]
    assert jwt.get_unverified_header(vp)["kid"].startswith(titular.did + "#")


# ---------------------------------------------------------------- ODRL
def test_politicas_odrl():
    urn = "urn:ngsi-ld:OfertaDataSpace:a:notariales"
    p = odrl.politica_oferta(oferta_urn=urn, proveedor=A, condiciones=["cita", "no_comercial", "sin_ia"],
                             caduca="2027-12-31")
    perm = p["odrl:permission"][0]
    assert p["@type"] == "odrl:Offer" and perm["odrl:action"] == {"@id": "odrl:read"}
    assert perm["odrl:duty"] == [{"odrl:action": {"@id": "odrl:attribute"}}]
    assert perm["odrl:constraint"][0]["odrl:rightOperand"]["@value"] == "2027-12-31"
    assert {x["odrl:action"]["@id"] for x in p["odrl:prohibition"]} == {"odrl:commercialize", "paas:entrenarModelo"}
    assert "odrl:prohibition" not in odrl.politica_oferta(oferta_urn=urn, proveedor=A, condiciones=[])
    with pytest.raises(ValueError):
        odrl.politica_oferta(oferta_urn=urn, proveedor=A, condiciones=["inventada"])
    acc = odrl.politica_acceso(contrato_urn="urn:ngsi-ld:ContratoDataSpace:a:c-1", oferta_id="notariales",
                               proveedor=A, consumidor_did="did:key:zX")
    assert acc["odrl:permission"]["odrl:assignee"] == "did:key:zX"
    assert acc["odrl:permission"]["odrl:target"]["odrl:refinement"][0] == {
        "@type": "odrl:Constraint", "odrl:leftOperand": "http:path", "odrl:operator": "odrl:eq",
        "odrl:rightOperand": "/ds/ofertas/notariales/registros"}
    assert odrl.id_politica("urn:ngsi-ld:ContratoDataSpace:a:c-1") == "ContratoDataSpace-a-c-1"
    assert odrl.texto_condiciones(["cita", "x"]) == ["Citar la fuente"]


def test_colecciones_del_catalogo(entorno):
    c = entorno[0]
    assert c.get("/conjuntos", headers=h("pa-a")).status_code == 403
    assert c.get("/conjuntos", headers=h("ar-a")).json() == {
        "tipo": "RegistroCatalografico", "total": 3,
        "conjuntos": [{"conjunto": "notariales", "registros": 2}, {"conjunto": "1560", "registros": 1},
                      {"conjunto": "cartas", "registros": 1}]}
    assert c.get("/conjuntos", headers=h("ar-b")).json()["total"] == 0          # cada institución, su catálogo
    r = c.post("/ofertas", json={"id": "x", "titulo": "X", "conjunto": "no-existe"}, headers=h("ar-a"))
    assert r.status_code == 422 and "no-existe" in r.json()["detail"]


def test_filtrar_por_conjunto():
    rs = [registro_cat(A, 1, "notariales | 1560"), registro_cat(A, 2, "notariales"), registro_cat(A, 3, "cartas")]
    assert [r["id"][-2:] for r in filtrar(rs, "notariales")] == ["r1", "r2"]
    assert len(filtrar(rs, None)) == 3 and filtrar(rs, "nada") == []


# ---------------------------------------------------------------- la embajada, de punta a punta
def test_ofrecer_aceptar_leer_y_retirar(entorno):
    c, cat, pub, fw, externos, app = entorno
    oferta = {"id": "notariales-1560", "titulo": "Registros notariales 1560–1600", "descripcion": "Escrituras",
              "conjunto": "notariales", "condiciones": ["sin_ia", "cita", "no_comercial"],
              "caduca": (date.today() + timedelta(days=365)).isoformat()}
    # ofrecer: solo admin-institucion o archivera; validaciones
    assert c.post("/ofertas", json=oferta, headers=h("pa-a")).status_code == 403
    assert c.post("/ofertas", json=oferta).status_code == 401
    assert c.post("/ofertas", json={**oferta, "id": "Con Espacios"}, headers=h("ar-a")).status_code == 422
    assert c.post("/ofertas", json={**oferta, "tipo": "ActivoPatrimonial"}, headers=h("ar-a")).status_code == 422
    assert c.post("/ofertas", json={**oferta, "condiciones": ["inventada"]}, headers=h("ar-a")).status_code == 422
    assert c.post("/ofertas", json={**oferta, "caduca": "2020-01-01"}, headers=h("ar-a")).status_code == 422
    r = c.post("/ofertas", json=oferta, headers=h("ar-a"))
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["registros"] == 2 and f["condiciones"] == ["cita", "no_comercial", "sin_ia"]
    assert f["condicionesTexto"][0] == "Citar la fuente" and f["ruta"] == "/ds/ofertas/notariales-1560/registros"
    assert c.post("/ofertas", json=oferta, headers=h("ad-a")).status_code == 409
    ficha = cat.leer(A, f["urn"])
    assert ficha["type"] == "OfertaDataSpace" and ficha["numeroRegistros"]["value"] == 2
    assert json.loads(ficha["politica"]["value"])["@type"] == "odrl:Offer"
    assert pub.de("dataspace.oferta")[0]["data"]["estado"] == "publicada"

    # catálogo DCAT público
    dcat = c.get("/catalogo").json()
    ds = dcat["dcat:dataset"][0]
    assert dcat["@type"] == "dcat:Catalog" and ds["dct:title"] == oferta["titulo"] and ds["paas:numeroRegistros"] == 2
    assert ds["dcat:distribution"][0]["dcat:accessURL"] == "https://paas.test/ds/ofertas/notariales-1560/registros"
    assert ds["dcat:distribution"][0]["dct:conformsTo"] == "https://paas.test/contexts/v1/catalogo.jsonld"
    assert len(ds["odrl:hasPolicy"]["odrl:prohibition"]) == 2

    # otra institución la ve; la propia no aparece entre las disponibles
    assert c.get("/disponibles", headers=h("ad-a")).json() == []
    disp = c.get("/disponibles", headers=h("ar-b")).json()
    assert [d["id"] for d in disp] == ["notariales-1560"] and disp[0]["contrato"] is None

    # sin contrato no se lee; aceptar exige aceptar las condiciones
    q = {"proveedor": A}
    assert c.get("/ofertas/notariales-1560/registros", params=q, headers=h("ar-b")).status_code == 403
    assert c.post("/ofertas/notariales-1560/contratos", params=q, json={}, headers=h("ar-b")).status_code == 422
    assert c.post("/ofertas/notariales-1560/contratos", params=q, json={"acepto": True},
                  headers=h("ar-a")).status_code == 422        # no a la propia institución
    assert c.post("/ofertas/nada/contratos", params=q, json={"acepto": True}, headers=h("ar-b")).status_code == 404
    r = c.post("/ofertas/notariales-1560/contratos", params=q, json={"acepto": True}, headers=h("ar-b"))
    assert r.status_code == 201, r.text
    con = r.json()
    assert con["consumidor"] == B and con["via"] == "interno" and con["vigente"] is True
    did_b = c.get("/identidad", headers=h("ad-b")).json()["did"]
    assert con["consumidor_did"] == did_b
    pol = fw.politicas[odrl.id_politica(con["urn"])]
    assert pol["odrl:permission"]["odrl:assignee"] == did_b
    assert c.post("/ofertas/notariales-1560/contratos", params=q, json={"acepto": True},
                  headers=h("ad-b")).status_code == 409
    assert cat.leer(A, con["urn"])["consumidor"]["value"] == B
    ev = pub.de("dataspace.contrato")[0]
    assert ev["tenant"] == A and ev["data"]["estado"] == "firmado" and ev["data"]["por"] == "l.mora"
    assert c.get("/disponibles", headers=h("ar-b")).json()[0]["contrato"] == con["id"]

    # leer: donde están, con su contexto y sin metadatos internos; queda el acceso en el notario
    lect = c.get("/ofertas/notariales-1560/registros", params={**q, "limite": 1}, headers=h("ar-b")).json()
    assert lect["@context"] == "https://paas.test/contexts/v1/catalogo.jsonld" and lect["total"] == 2
    assert len(lect["registros"]) == 1 and lect["condiciones"] == ["Citar la fuente", "Sin uso comercial",
                                                                    "Sin entrenar modelos de IA"]
    acc = pub.de("dataspace.acceso")[0]["data"]
    assert acc == {"contrato": con["id"], "oferta": "notariales-1560", "consumidor": B, "registros": 1,
                   "via": "interno", "por": "l.mora"}

    # cada parte ve el contrato desde su lado
    assert [x["id"] for x in c.get("/contratos", headers=h("ad-a")).json()["comoProveedor"]] == [con["id"]]
    assert [x["id"] for x in c.get("/contratos", headers=h("ad-b")).json()["comoConsumidor"]] == [con["id"]]
    assert c.get("/contratos", headers=h("ad-b")).json()["comoProveedor"] == []

    # camino del Data Space (FIWARE): el token del verificador trae la credencial; el contrato decide aquí también
    externos["vale"] = {"verifiableCredential": [{"credentialSubject": {"id": did_b}}]}
    externos["otro"] = {"verifiableCredential": {"credentialSubject": {"id": "did:key:zNadie"}}}
    assert c.get("/externo/ofertas/notariales-1560/registros").status_code == 401
    assert c.get("/externo/ofertas/notariales-1560/registros", headers=h("otro")).status_code == 403
    r = c.get("/externo/ofertas/notariales-1560/registros", headers=h("vale"))
    assert r.status_code == 200 and r.json()["total"] == 2
    assert pub.de("dataspace.acceso")[-1]["data"]["via"] == "dataspace"

    # contrato con un participante externo (su DID)
    assert c.post("/contratos/externos", json={"oferta": "notariales-1560", "did": "no-es-did"},
                  headers=h("ad-a")).status_code == 422
    ext = c.post("/contratos/externos", json={"oferta": "notariales-1560", "did": "did:web:uni.example",
                                              "nombre": "Universidad externa"}, headers=h("ad-a")).json()
    assert ext["via"] == "dataspace" and ext["consumidor"] == "Universidad externa"
    externos["web"] = {"sub": "did:web:uni.example"}
    assert c.get("/externo/ofertas/notariales-1560/registros", headers=h("web")).status_code == 200

    # retirar el contrato (el consumidor también puede): deja de leerse y se quita la política
    assert c.delete(f"/contratos/{con['id']}", headers=h("ad-a")).status_code == 200
    assert odrl.id_politica(con["urn"]) not in fw.politicas
    assert c.get("/ofertas/notariales-1560/registros", params=q, headers=h("ar-b")).status_code == 403
    assert c.delete(f"/contratos/{con['id']}", headers=h("ad-b")).status_code == 409
    ret = pub.de("dataspace.contrato")[-1]["data"]
    assert ret["estado"] == "retirado" and ret["por"] == "archivo-villanueva/admin-a"
    assert cat.leer(A, con["urn"])["estado"]["value"] == "retirado"

    # retirar la oferta: sale del catálogo y se quitan las políticas de sus contratos
    assert c.delete("/ofertas/notariales-1560", headers=h("ar-b")).status_code == 404   # no es suya
    assert c.delete("/ofertas/notariales-1560", headers=h("ad-a")).json()["estado"] == "retirada"
    assert c.get("/catalogo").json()["dcat:dataset"] == [] and c.get("/disponibles", headers=h("ar-b")).json() == []
    assert fw.politicas == {}
    assert c.get("/externo/ofertas/notariales-1560/registros", headers=h("web")).status_code == 404
    assert cat.leer(A, f["urn"])["estado"]["value"] == "retirada"


def test_identidad_presentacion_y_confianza(entorno):
    c, cat, pub, fw, externos, app = entorno
    assert c.get("/identidad", headers=h("pa-a")).status_code == 403
    idt = c.get("/identidad", headers=h("ad-a")).json()
    assert idt["emisor"] == app.state.emisor.did and idt["tipo"] == TIPO_CREDENCIAL
    vc = D.leer_credencial(idt["credencial"], emisor=app.state.emisor.did)
    assert vc["vc"]["credentialSubject"] == {"id": idt["did"], "institucion": A, "plataforma": "paas-patrimonio"}
    assert c.get("/identidad", headers=h("ad-a")).json()["did"] == idt["did"]      # el DID es estable
    vp = c.post("/presentacion", json={"audiencia": "https://v"}, headers=h("ad-a")).json()
    carga = jwt.decode(vp["vp_token"], D.clave_publica(idt["did"]), algorithms=["ES256"], audience="https://v")
    assert carga["vp"]["holder"] == idt["did"]
    # confianza: solo el equipo del PaaS decide en qué emisores externos se confía
    assert c.post("/confianza/emisores", json={"did": "did:web:x"}, headers=h("ad-a")).status_code == 403
    assert c.post("/confianza/emisores", json={"did": "x"}, headers=h("paas")).status_code == 422
    assert c.post("/confianza/emisores", json={"did": "did:web:x"}, headers=h("paas")).status_code == 201
    assert fw.emisores == {"did:web:x": [TIPO_CREDENCIAL]}


def test_sin_fiware_funciona_el_camino_interno():
    cat, pub = Catastro(), Pub()
    cat.crear(A, registro_cat(A, 1, "x"))
    c = TestClient(crear_app(registro=cat, verificador=Verif(), almacen=Almacen(), publicar=pub))
    assert c.get("/salud").json()["fiware"] is False
    c.post("/ofertas", json={"id": "todo", "titulo": "Todo"}, headers=h("ad-a"))
    con = c.post("/ofertas/todo/contratos", params={"proveedor": A}, json={"acepto": True}, headers=h("ad-b")).json()
    assert "aviso" not in con
    assert c.get("/ofertas/todo/registros", params={"proveedor": A}, headers=h("ad-b")).json()["total"] == 1
    assert c.get("/externo/ofertas/todo/registros", headers=h("x")).status_code == 503
    assert c.post("/confianza/emisores", json={"did": "did:web:x"}, headers=h("paas")).status_code == 503


def test_actas_del_notario():
    for tipo, acta in (("dataspace.oferta", "oferta-publicada"), ("dataspace.contrato", "contrato-firmado"),
                       ("dataspace.acceso", "acceso")):
        ev = json.load(open(f"contracts/ejemplos/{tipo}.json"))
        g = tripletas(ev)
        assert acta in {str(o) for o in g.objects(None, PAAS.tipoActa)}
        sobre = {str(o) for o in g.objects(None, PAAS.sobre)}
        assert "urn:ngsi-ld:OfertaDataSpace:archivo-villanueva:notariales-1560" in sobre
        detalle = " ".join(str(o) for o in g.objects(None, PAAS.detalle))
        assert ("universidad-flotas" in detalle) or ("2300 registros" in detalle)


# ---------------------------------------------------------------- el producto en la consola
def test_el_producto_compartir_en_la_consola(monkeypatch, entorno):
    import productos.compartir as producto
    from services.panel.app import COOKIE, crear_app as consola
    emb = entorno[0]

    def peticion(metodo, url, json=None, params=None, timeout=None, headers=None):
        assert url.startswith("http://embajada/")
        return emb.request(metodo, url[len("http://embajada"):], json=json, params=params, headers=headers)
    monkeypatch.setattr(producto.httpx, "request", peticion)
    app = consola(registro=entorno[1], verificador=Verif(), expedientes=None, keycloak_interno="http://kc",
                  procedencia="http://127.0.0.1:9", api_publico="http://srv:9080", enlaces={},
                  servicios={"embajada": "http://embajada", "catalogo": "http://127.0.0.1:9",
                             "instituciones": "http://127.0.0.1:9"})

    def como(tok):
        c = TestClient(app)
        c.cookies.set(COOKIE, tok)
        return c
    a, b, p = como("ar-a"), como("ar-b"), como("pa-a")
    B = "/panel/productos/compartir"
    for vista in ("", "/disponibles", "/contratos"):
        assert a.get(B + vista).status_code == 200, vista
    assert p.post(f"{B}/api/ofertas", json={"id": "x", "titulo": "X"}).status_code == 403   # el error de la embajada
    assert [x["conjunto"] for x in a.get(f"{B}/api/conjuntos").json()["conjuntos"]] == ["notariales", "1560", "cartas"]
    assert a.post(f"{B}/api/ofertas", json={"id": "cartas", "titulo": "Cartas", "conjunto": "cartas",
                                            "condiciones": ["cita"]}).json()["registros"] == 1
    assert [o["id"] for o in a.get(f"{B}/api/ofertas").json()] == ["cartas"]
    assert [o["id"] for o in b.get(f"{B}/api/disponibles").json()] == ["cartas"]
    assert b.get(f"{B}/api/disponibles/cartas/registros", params={"proveedor": A}).status_code == 403
    con = b.post(f"{B}/api/disponibles/cartas/contrato", params={"proveedor": A}, json={"acepto": True}).json()
    d = b.get(f"{B}/api/disponibles/cartas/registros", params={"proveedor": A}).json()
    assert d["total"] == 1 and d["registros"][0]["id"].endswith(":r3")
    assert [c["id"] for c in a.get(f"{B}/api/contratos").json()["comoProveedor"]] == [con["id"]]
    assert b.get(f"{B}/api/identidad").json()["did"].startswith("did:key:")
    assert b.delete(f"{B}/api/contratos/{con['id']}").json()["estado"] == "retirado"
    assert a.delete(f"{B}/api/ofertas/cartas").json()["estado"] == "retirada"
