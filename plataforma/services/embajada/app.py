"""Embajada · el Data Space del PaaS: compartir registros entre instituciones sin ceder el control.

Una institución **ofrece** una colección de su catastro (por ahora, registros catalográficos) con una política
ODRL; otra la **acepta** y nace un **contrato**; desde entonces la lee **donde está** (consulta mediada: los
registros no se copian) y cada lectura queda en el notario.

Dos caminos de lectura, con el mismo contrato:
  interno     instituciones del PaaS, con su token de Keycloak          GET /ofertas/{id}/registros
  dataspace   participantes con credencial verificable (FIWARE): APISIX valida el token del VCVerifier, OPA
              aplica la política ODRL (cargada en el ODRL-PAP) y la petición llega aquí
                                                                         GET /externo/ofertas/{id}/registros

La embajada es también el **emisor** de credenciales de las instituciones del PaaS (did:key, InstitucionPatrimonial)
y su cartera custodiada: guarda la clave de cada institución y firma por ella las presentaciones.

    GET    /catalogo                        DCAT-AP (público): las ofertas publicadas
    GET    /ofertas                         las mías            POST /ofertas     DELETE /ofertas/{id}
    GET    /disponibles                     las de otras instituciones, publicadas
    POST   /ofertas/{id}/contratos          aceptar una oferta (mi institución)
    POST   /contratos/externos              contrato con un participante externo (su DID)
    GET    /contratos                       los míos, como proveedor y como consumidor
    DELETE /contratos/{id}                  retirarlo (cualquiera de las dos partes)
    GET    /ofertas/{id}/registros          leer, con contrato (interno)
    GET    /externo/ofertas/{id}/registros  leer, con contrato (por la puerta del Data Space)
    GET    /identidad                       el DID de mi institución y su credencial
    POST   /presentacion                    una presentación verificable de mi institución (cartera custodiada)
    POST   /confianza/emisores              registrar un emisor externo en la lista de confianza (admin-paas)
    GET    /salud
"""
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query

from sdk import did as D
from sdk import odrl
from sdk.eventos import nuevo_evento
from sdk.identidad import Identidad, NoAutorizado, token_de

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("embajada")

TIPO_CREDENCIAL = "InstitucionPatrimonial"
SERVICIO_DS = "paas-patrimonio"                  # id del servicio en el Credentials Config Service
PUEDEN_OFRECER = {"admin-institucion", "archivera"}
PUEDEN_ACEPTAR = PUEDEN_OFRECER | {"paleografa"}          # quien va a trabajar con los registros
CARTERA = {"admin-institucion", "archivera"}           # quien presenta la credencial de la institución
TIPOS_OFERTABLES = {"RegistroCatalografico"}     # lo que se puede ofrecer hoy (solo metadatos)
ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
CONTEXTO_CATALOGO = "/contexts/v1/catalogo.jsonld"


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def urn_oferta(tenant: str, oid: str) -> str:
    return f"urn:ngsi-ld:OfertaDataSpace:{tenant}:{oid}"


def urn_contrato(tenant: str, cid: str) -> str:
    return f"urn:ngsi-ld:ContratoDataSpace:{tenant}:{cid}"


def caducado(caduca: Optional[str], hoy: Optional[date] = None) -> bool:
    return bool(caduca) and (hoy or date.today()) > date.fromisoformat(caduca)


def filtrar(registros: List[dict], conjunto: Optional[str]) -> List[dict]:
    """Los registros de la colección: todos los del tipo o, si hay conjunto, solo los de ese conjunto OAI."""
    if not conjunto:
        return registros
    def en(r):
        v = r.get("conjuntos", {})
        v = v.get("value", "") if isinstance(v, dict) else v
        return conjunto in [x.strip() for x in str(v).split("|")]
    return [r for r in registros if en(r)]


def conjuntos_de(registros: List[dict]) -> List[Dict[str, Any]]:
    """Las colecciones (conjuntos OAI-PMH, «setSpec») que aparecen en los registros, con cuántos registros tiene cada una."""
    cuenta: Dict[str, int] = {}
    for r in registros:
        v = r.get("conjuntos", {})
        v = v.get("value", "") if isinstance(v, dict) else v
        for c in {x.strip() for x in str(v or "").split("|") if x.strip()}:
            cuenta[c] = cuenta.get(c, 0) + 1
    return [{"conjunto": c, "registros": n} for c, n in sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))]


def publico_registro(r: dict) -> dict:
    """Un registro como se entrega a otra institución: con su contexto (Dublin Core) y sin metadatos internos."""
    fuera = {"createdAt", "modifiedAt"}
    return {k: v for k, v in r.items() if k not in fuera}


# ---------------------------------------------------------------- almacén
class Almacen:
    """Ofertas, contratos e identidades. SQLite: el catastro guarda las fichas; esto, el índice entre instituciones."""

    def __init__(self, ruta: str = ":memory:"):
        self._c = sqlite3.connect(ruta, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._c:
            self._c.executescript("""
            create table if not exists identidades (tenant text primary key, did text, pem blob, creada text);
            create table if not exists ofertas (id text, tenant text, titulo text, descripcion text, tipo text,
                conjunto text, condiciones text, caduca text, estado text, creada text, por text,
                primary key (tenant, id));
            create table if not exists contratos (id text primary key, oferta text, proveedor text, consumidor text,
                consumidor_did text, via text, estado text, creado text, por text, caduca text, retirado_por text);
            """)

    def _uno(self, sql, *args):
        with self._lock:
            f = self._c.execute(sql, args).fetchone()
        return dict(f) if f else None

    def _todos(self, sql, *args):
        with self._lock:
            return [dict(f) for f in self._c.execute(sql, args).fetchall()]

    def _ej(self, sql, *args):
        with self._lock, self._c:
            self._c.execute(sql, args)

    # identidades (cartera custodiada de cada institución)
    def identidad(self, tenant: str) -> D.Identidad:
        f = self._uno("select pem from identidades where tenant=?", tenant)
        if f:
            return D.Identidad.desde_pem(f["pem"])
        nueva = D.Identidad.nueva()
        self._ej("insert or ignore into identidades values (?,?,?,?)", tenant, nueva.did, nueva.pem(), ahora_iso())
        return self.identidad(tenant)

    def tenant_de_did(self, did: str) -> Optional[str]:
        f = self._uno("select tenant from identidades where did=?", did)
        return f["tenant"] if f else None

    # ofertas
    def oferta(self, oid: str, tenant: Optional[str] = None) -> Optional[dict]:
        f = (self._uno("select * from ofertas where id=? and tenant=?", oid, tenant) if tenant
             else self._uno("select * from ofertas where id=? and estado='publicada'", oid))
        if f:
            f["condiciones"] = json.loads(f["condiciones"])
        return f

    def ofertas(self, *, tenant: Optional[str] = None, excepto: Optional[str] = None, publicadas: bool = False):
        sql, args = "select * from ofertas where 1=1", []
        if tenant:
            sql += " and tenant=?"; args.append(tenant)
        if excepto:
            sql += " and tenant<>?"; args.append(excepto)
        if publicadas:
            sql += " and estado='publicada'"
        filas = self._todos(sql + " order by creada desc", *args)
        for f in filas:
            f["condiciones"] = json.loads(f["condiciones"])
        return filas

    def guardar_oferta(self, o: dict) -> None:
        self._ej("insert into ofertas values (?,?,?,?,?,?,?,?,?,?,?)", o["id"], o["tenant"], o["titulo"],
                 o.get("descripcion", ""), o["tipo"], o.get("conjunto"), json.dumps(o["condiciones"]), o.get("caduca"),
                 "publicada", o["creada"], o["por"])

    def retirar_oferta(self, tenant: str, oid: str) -> None:
        self._ej("update ofertas set estado='retirada' where tenant=? and id=?", tenant, oid)

    # contratos
    def contrato(self, cid: str) -> Optional[dict]:
        return self._uno("select * from contratos where id=?", cid)

    def contratos(self, **filtro) -> List[dict]:
        sql, args = "select * from contratos where 1=1", []
        for k, v in filtro.items():
            sql += f" and {k}=?"; args.append(v)
        return self._todos(sql + " order by creado desc", *args)

    def contrato_vigente(self, *, oferta: str, proveedor: str, consumidor_did: str) -> Optional[dict]:
        f = self._uno("select * from contratos where oferta=? and proveedor=? and consumidor_did=? and estado='firmado'",
                      oferta, proveedor, consumidor_did)
        return None if (not f or caducado(f["caduca"])) else f

    def guardar_contrato(self, c: dict) -> None:
        self._ej("insert into contratos values (?,?,?,?,?,?,?,?,?,?,?)", c["id"], c["oferta"], c["proveedor"],
                 c["consumidor"], c["consumidor_did"], c["via"], "firmado", c["creado"], c["por"], c.get("caduca"), None)

    def retirar_contrato(self, cid: str, por: str) -> None:
        self._ej("update contratos set estado='retirado', retirado_por=? where id=?", por, cid)


# ---------------------------------------------------------------- FIWARE
class Fiware:
    """Las piezas del FIWARE Data Space Connector con las que habla la embajada (perfil «dataspace»).

    til   Trusted Issuers List: quién puede emitir qué credenciales (y lista de participantes, TIR)
    ccs   Credentials Config Service: qué credenciales pide el verificador para el servicio del PaaS
    pap   ODRL-PAP: las políticas de acceso, que OPA aplica en la puerta
    """

    def __init__(self, *, til: str, ccs: str, pap: str, timeout: float = 10.0):
        import httpx
        self.til, self.ccs, self.pap = til.rstrip("/"), ccs.rstrip("/"), pap.rstrip("/")
        self._h = httpx.Client(timeout=timeout)

    def registrar_emisor(self, did: str, tipos: List[str]) -> None:
        cuerpo = {"did": did, "credentials": [{"credentialsType": t} for t in tipos]}
        r = self._h.post(f"{self.til}/issuer", json=cuerpo)
        if r.status_code == 409:
            r = self._h.put(f"{self.til}/issuer/{did}", json=cuerpo)
        r.raise_for_status()

    def registrar_servicio(self, til_interno: str) -> None:
        cuerpo = {"id": SERVICIO_DS, "defaultOidcScope": "default", "oidcScopes": {"default": {"credentials": [
            {"type": TIPO_CREDENCIAL, "trustedParticipantsLists": [til_interno], "trustedIssuersLists": [til_interno]}]}}}
        r = self._h.put(f"{self.ccs}/service/{SERVICIO_DS}", json=cuerpo)
        if r.status_code == 404:
            r = self._h.post(f"{self.ccs}/service", json=cuerpo)
        r.raise_for_status()

    def poner_politica(self, pid: str, politica: dict) -> None:
        self._h.put(f"{self.pap}/policy/{pid}", json=politica).raise_for_status()

    def quitar_politica(self, pid: str) -> None:
        r = self._h.delete(f"{self.pap}/policy/{pid}")
        if r.status_code not in (200, 204, 404):
            r.raise_for_status()


# ---------------------------------------------------------------- aplicación
def crear_app(*, registro, verificador, almacen: Almacen, publicar: Callable[[dict], None],
              fiware: Optional[Fiware] = None, emisor: Optional[D.Identidad] = None,
              api_publico: str = "", verificar_externo: Optional[Callable[[str], dict]] = None) -> FastAPI:
    """verificar_externo: token del VCVerifier → claims (con su firma comprobada). Sin él, no hay camino externo."""
    emisor = emisor or D.Identidad.nueva()
    app = FastAPI(title="Embajada · Data Space del PaaS", version="0.1.0")
    contexto = f"{api_publico.rstrip('/')}{CONTEXTO_CATALOGO}"

    def yo(authorization: Optional[str] = Header(None), x_access_token: Optional[str] = Header(None)) -> Identidad:
        try:
            return verificador.verificar(token_de(authorization, x_access_token))
        except NoAutorizado as e:
            raise HTTPException(e.codigo, e.motivo)

    def exigir(quien: Identidad, roles, que: str) -> None:
        if not set(quien.roles) & set(roles):
            raise HTTPException(403, f"solo {' o '.join(sorted(roles))} pueden {que}")

    def emitir(tipo: str, tenant: str, subject: str, data: dict) -> None:
        try:
            publicar(nuevo_evento(tipo, tenant=tenant, subject=subject, source=f"/tenants/{tenant}/servicios/embajada",
                                  data=data))
        except Exception as e:  # el notario no debe tumbar la operación, pero se registra
            log.error("no se pudo publicar %s: %s", tipo, e)

    def con_fiware(accion: Callable[[], None], que: str) -> Optional[str]:
        if not fiware:
            return None
        try:
            accion()
            return None
        except Exception as e:
            log.error("FIWARE · %s: %s", que, e)
            return f"{que}: {e}"

    def credencial(tenant: str) -> Dict[str, str]:
        ident = almacen.identidad(tenant)
        vc = D.emitir_credencial(emisor, titular=ident.did, tipo=TIPO_CREDENCIAL,
                                 sujeto={"institucion": tenant, "plataforma": "paas-patrimonio"})
        return {"did": ident.did, "credencial": vc}

    def ficha_oferta(o: dict) -> dict:
        return {"id": o["id"], "urn": urn_oferta(o["tenant"], o["id"]), "proveedor": o["tenant"], "titulo": o["titulo"],
                "descripcion": o.get("descripcion", ""), "tipo": o["tipo"], "conjunto": o.get("conjunto"),
                "condiciones": o["condiciones"], "condicionesTexto": odrl.texto_condiciones(o["condiciones"]),
                "caduca": o.get("caduca"), "estado": o["estado"], "creada": o["creada"], "por": o["por"],
                "registros": len(filtrar(registro.listar(o["tenant"], o["tipo"], limite=1000), o.get("conjunto"))),
                "ruta": odrl.ruta_registros(o["id"]),
                "politica": odrl.politica_oferta(oferta_urn=urn_oferta(o["tenant"], o["id"]), proveedor=o["tenant"],
                                                 condiciones=o["condiciones"], caduca=o.get("caduca"))}

    def ficha_contrato(c: dict) -> dict:
        o = almacen.oferta(c["oferta"], c["proveedor"]) or {}
        return {**c, "urn": urn_contrato(c["proveedor"], c["id"]), "titulo": o.get("titulo"),
                "condiciones": o.get("condiciones", []), "condicionesTexto": odrl.texto_condiciones(o.get("condiciones", [])),
                "vigente": c["estado"] == "firmado" and not caducado(c.get("caduca")) and o.get("estado") == "publicada"}

    # ---------- salud y catálogo público
    @app.get("/salud")
    def salud():
        return {"ok": True, "emisor": emisor.did, "fiware": bool(fiware)}

    @app.get("/catalogo")
    def catalogo():
        """DCAT-AP: lo que el PaaS ofrece al Data Space. Público: dice qué hay y con qué condiciones, no los datos."""
        conjuntos = []
        for o in almacen.ofertas(publicadas=True):
            f = ficha_oferta(o)
            conjuntos.append({"@id": f["urn"], "@type": "dcat:Dataset", "dct:identifier": f["id"], "dct:title": f["titulo"],
                              "dct:description": f["descripcion"], "dct:publisher": f["proveedor"],
                              "dct:issued": f["creada"], "paas:numeroRegistros": f["registros"],
                              "odrl:hasPolicy": f["politica"],
                              "dcat:distribution": [{"@type": "dcat:Distribution", "dct:format": "application/ld+json",
                                                     "dcat:accessURL": f"{api_publico.rstrip('/')}{f['ruta']}",
                                                     "dct:conformsTo": contexto}]})
        return {"@context": {"dcat": "http://www.w3.org/ns/dcat#", "dct": "http://purl.org/dc/terms/",
                             "odrl": "http://www.w3.org/ns/odrl/2/", "paas": "https://paas-patrimonio.example/vocab/catalogo#"},
                "@type": "dcat:Catalog", "dct:title": "PaaS Patrimonio · Data Space", "dct:publisher": emisor.did,
                "dcat:dataset": conjuntos}

    # ---------- ofertas
    @app.get("/ofertas")
    def mis_ofertas(quien: Identidad = Depends(yo)):
        return [ficha_oferta(o) for o in almacen.ofertas(tenant=quien.tenant)]

    @app.get("/disponibles")
    def disponibles(quien: Identidad = Depends(yo)):
        mios = {c["oferta"] + "@" + c["proveedor"]: c for c in almacen.contratos(consumidor=quien.tenant, estado="firmado")}
        return [{**ficha_oferta(o), "contrato": (mios.get(o["id"] + "@" + o["tenant"]) or {}).get("id")}
                for o in almacen.ofertas(excepto=quien.tenant, publicadas=True)]

    @app.get("/conjuntos")
    def conjuntos(tipo: str = "RegistroCatalografico", quien: Identidad = Depends(yo)):
        """Las colecciones del catálogo de la institución, para elegir qué ofrecer."""
        exigir(quien, PUEDEN_OFRECER, "ver las colecciones del catálogo")
        if tipo not in TIPOS_OFERTABLES:
            raise HTTPException(422, f"por ahora solo se pueden ofrecer: {', '.join(sorted(TIPOS_OFERTABLES))}")
        regs = registro.listar(quien.tenant, tipo, limite=1000)
        return {"tipo": tipo, "total": len(regs), "conjuntos": conjuntos_de(regs)}

    @app.post("/ofertas", status_code=201)
    def ofrecer(p: Dict[str, Any] = Body(...), quien: Identidad = Depends(yo)):
        exigir(quien, PUEDEN_OFRECER, "ofrecer colecciones")
        oid = str(p.get("id") or "").strip().lower()
        titulo = str(p.get("titulo") or "").strip()
        tipo = str(p.get("tipo") or "RegistroCatalografico")
        if not ID.match(oid):
            raise HTTPException(422, "id: minúsculas, cifras y guiones (por ejemplo notariales-1560)")
        if not titulo:
            raise HTTPException(422, "falta el título")
        if tipo not in TIPOS_OFERTABLES:
            raise HTTPException(422, f"por ahora solo se pueden ofrecer: {', '.join(sorted(TIPOS_OFERTABLES))}")
        caduca = p.get("caduca") or None
        if caduca:
            try:
                if date.fromisoformat(caduca) < date.today():
                    raise HTTPException(422, "la fecha de caducidad ya ha pasado")
            except ValueError:
                raise HTTPException(422, "caduca: AAAA-MM-DD")
        condiciones = sorted(set(p.get("condiciones") or []))
        try:
            odrl.politica_oferta(oferta_urn="x", proveedor="x", condiciones=condiciones)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if almacen.oferta(oid, quien.tenant):
            raise HTTPException(409, f"ya existe la oferta {oid}")
        conjunto = str(p.get("conjunto") or "").strip() or None
        if conjunto and not filtrar(registro.listar(quien.tenant, tipo, limite=1000), conjunto):
            raise HTTPException(422, f"la colección «{conjunto}» no tiene registros en tu catálogo")
        o = {"id": oid, "tenant": quien.tenant, "titulo": titulo, "descripcion": str(p.get("descripcion") or ""),
             "tipo": tipo, "conjunto": conjunto, "condiciones": condiciones, "caduca": caduca,
             "creada": ahora_iso(), "por": quien.usuario, "estado": "publicada"}
        almacen.guardar_oferta(o)
        f = ficha_oferta(o)
        registro.crear(quien.tenant, {
            "id": f["urn"], "type": "OfertaDataSpace", "titulo": {"type": "Property", "value": titulo},
            "tipoRegistros": {"type": "Property", "value": tipo},
            "numeroRegistros": {"type": "Property", "value": f["registros"]},
            "condiciones": {"type": "Property", "value": condiciones or ["ninguna"]},
            "estado": {"type": "Property", "value": "publicada"},
            "politica": {"type": "Property", "value": json.dumps(f["politica"], ensure_ascii=False)},  # texto: JSON-LD dentro de JSON-LD se deformaría
            **({"conjunto": {"type": "Property", "value": o["conjunto"]}} if o["conjunto"] else {}),
            **({"caduca": {"type": "Property", "value": caduca}} if caduca else {})})
        emitir("dataspace.oferta", quien.tenant, f["urn"], {
            "oferta": oid, "estado": "publicada", "titulo": titulo, "tipo": tipo, "registros": f["registros"],
            "condiciones": condiciones, "por": quien.usuario, **({"conjunto": o["conjunto"]} if o["conjunto"] else {}),
            **({"caduca": caduca} if caduca else {})})
        return f

    @app.delete("/ofertas/{oid}")
    def retirar_oferta(oid: str, quien: Identidad = Depends(yo)):
        exigir(quien, PUEDEN_OFRECER, "retirar ofertas")
        o = almacen.oferta(oid, quien.tenant)
        if not o:
            raise HTTPException(404, f"no hay ninguna oferta {oid}")
        almacen.retirar_oferta(quien.tenant, oid)
        registro.anadir_atributos(quien.tenant, urn_oferta(quien.tenant, oid), {"estado": {"type": "Property", "value": "retirada"}})
        avisos = [a for c in almacen.contratos(oferta=oid, proveedor=quien.tenant, estado="firmado")
                  if (a := con_fiware(lambda c=c: fiware.quitar_politica(odrl.id_politica(urn_contrato(quien.tenant, c["id"]))),
                                      "quitar política"))]
        emitir("dataspace.oferta", quien.tenant, urn_oferta(quien.tenant, oid), {
            "oferta": oid, "estado": "retirada", "titulo": o["titulo"], "tipo": o["tipo"],
            "condiciones": o["condiciones"], "por": quien.usuario})
        return {"oferta": oid, "estado": "retirada", "avisos": avisos}

    # ---------- contratos
    def firmar(o: dict, *, consumidor: str, consumidor_did: str, via: str, por: str) -> dict:
        if almacen.contrato_vigente(oferta=o["id"], proveedor=o["tenant"], consumidor_did=consumidor_did):
            raise HTTPException(409, "ya hay un contrato vigente con esa institución para esta oferta")
        c = {"id": "c-" + uuid.uuid4().hex[:10], "oferta": o["id"], "proveedor": o["tenant"], "consumidor": consumidor,
             "consumidor_did": consumidor_did, "via": via, "creado": ahora_iso(), "por": por, "caduca": o.get("caduca")}
        almacen.guardar_contrato(c)
        urn = urn_contrato(o["tenant"], c["id"])
        registro.crear(o["tenant"], {
            "id": urn, "type": "ContratoDataSpace", "estado": {"type": "Property", "value": "firmado"},
            "refOferta": {"type": "Relationship", "object": urn_oferta(o["tenant"], o["id"])},
            "consumidor": {"type": "Property", "value": consumidor},
            "consumidorDid": {"type": "Property", "value": consumidor_did},
            "via": {"type": "Property", "value": via}})
        aviso = con_fiware(lambda: fiware.poner_politica(odrl.id_politica(urn), odrl.politica_acceso(
            contrato_urn=urn, oferta_id=o["id"], proveedor=o["tenant"], consumidor_did=consumidor_did)), "poner política")
        emitir("dataspace.contrato", o["tenant"], urn, {
            "contrato": c["id"], "oferta": o["id"], "estado": "firmado", "consumidor": consumidor,
            "consumidorDid": consumidor_did, "via": via, "condiciones": o["condiciones"], "por": por,
            **({"caduca": o["caduca"]} if o.get("caduca") else {})})
        return {**ficha_contrato({**c, "estado": "firmado"}), **({"aviso": aviso} if aviso else {})}

    @app.post("/ofertas/{oid}/contratos", status_code=201)
    def aceptar(oid: str, p: Dict[str, Any] = Body(default={}), proveedor: str = Query(...),
                quien: Identidad = Depends(yo)):
        exigir(quien, PUEDEN_ACEPTAR, "aceptar ofertas")
        if not p.get("acepto"):
            raise HTTPException(422, "hay que aceptar las condiciones de la oferta (acepto: true)")
        o = almacen.oferta(oid, proveedor)
        if not o or o["estado"] != "publicada":
            raise HTTPException(404, f"no hay ninguna oferta publicada {oid} de {proveedor}")
        if proveedor == quien.tenant:
            raise HTTPException(422, "es una oferta de tu propia institución")
        if caducado(o.get("caduca")):
            raise HTTPException(410, "la oferta ha caducado")
        return firmar(o, consumidor=quien.tenant, consumidor_did=almacen.identidad(quien.tenant).did,
                      via="interno", por=quien.usuario)

    @app.post("/contratos/externos", status_code=201)
    def contrato_externo(p: Dict[str, Any] = Body(...), quien: Identidad = Depends(yo)):
        exigir(quien, PUEDEN_OFRECER, "dar acceso a participantes externos")
        o = almacen.oferta(str(p.get("oferta") or ""), quien.tenant)
        did = str(p.get("did") or "")
        if not o or o["estado"] != "publicada":
            raise HTTPException(404, "no hay ninguna oferta publicada con ese id")
        if not did.startswith("did:"):
            raise HTTPException(422, "did: el identificador descentralizado del participante (did:key:…, did:web:…)")
        nombre = str(p.get("nombre") or did)[:120]
        return firmar(o, consumidor=nombre, consumidor_did=did, via="dataspace", por=quien.usuario)

    @app.get("/contratos")
    def mis_contratos(quien: Identidad = Depends(yo)):
        mi_did = almacen.identidad(quien.tenant).did
        return {"comoProveedor": [ficha_contrato(c) for c in almacen.contratos(proveedor=quien.tenant)],
                "comoConsumidor": [ficha_contrato(c) for c in almacen.contratos(consumidor_did=mi_did)]}

    @app.delete("/contratos/{cid}")
    def retirar_contrato(cid: str, quien: Identidad = Depends(yo)):
        c = almacen.contrato(cid)
        mi_did = almacen.identidad(quien.tenant).did
        if not c or quien.tenant not in (c["proveedor"],) and c["consumidor_did"] != mi_did:
            raise HTTPException(404, f"no hay ningún contrato {cid}")
        exigir(quien, PUEDEN_ACEPTAR, "retirar contratos")
        if c["estado"] != "firmado":
            raise HTTPException(409, "el contrato ya estaba retirado")
        almacen.retirar_contrato(cid, f"{quien.tenant}/{quien.usuario}")
        urn = urn_contrato(c["proveedor"], cid)
        registro.anadir_atributos(c["proveedor"], urn, {"estado": {"type": "Property", "value": "retirado"}})
        aviso = con_fiware(lambda: fiware.quitar_politica(odrl.id_politica(urn)), "quitar política")
        o = almacen.oferta(c["oferta"], c["proveedor"]) or {"condiciones": []}
        emitir("dataspace.contrato", c["proveedor"], urn, {
            "contrato": cid, "oferta": c["oferta"], "estado": "retirado", "consumidor": c["consumidor"],
            "consumidorDid": c["consumidor_did"], "via": c["via"], "condiciones": o["condiciones"],
            "por": f"{quien.tenant}/{quien.usuario}"})
        return {"contrato": cid, "estado": "retirado", **({"aviso": aviso} if aviso else {})}

    # ---------- lectura con contrato
    def leer(o: dict, c: dict, *, via: str, por: Optional[str], limite: int, desde: int) -> dict:
        todos = filtrar(registro.listar(o["tenant"], o["tipo"], limite=1000), o.get("conjunto"))
        pagina = [publico_registro(r) for r in todos[desde:desde + limite]]
        emitir("dataspace.acceso", o["tenant"], urn_contrato(o["tenant"], c["id"]), {
            "contrato": c["id"], "oferta": o["id"], "consumidor": c["consumidor"], "registros": len(pagina), "via": via,
            **({"por": por} if por else {})})
        return {"@context": contexto, "oferta": urn_oferta(o["tenant"], o["id"]), "proveedor": o["tenant"],
                "contrato": urn_contrato(o["tenant"], c["id"]), "condiciones": odrl.texto_condiciones(o["condiciones"]),
                "total": len(todos), "desde": desde, "registros": pagina}

    @app.get("/ofertas/{oid}/registros")
    def registros(oid: str, proveedor: str = Query(...), limite: int = Query(50, ge=1, le=200),
                  desde: int = Query(0, ge=0), quien: Identidad = Depends(yo)):
        o = almacen.oferta(oid, proveedor)
        if not o or o["estado"] != "publicada":
            raise HTTPException(404, f"no hay ninguna oferta publicada {oid} de {proveedor}")
        c = almacen.contrato_vigente(oferta=oid, proveedor=proveedor, consumidor_did=almacen.identidad(quien.tenant).did)
        if not c:
            raise HTTPException(403, "tu institución no tiene un contrato vigente para esta oferta")
        return leer(o, c, via="interno", por=quien.usuario, limite=limite, desde=desde)

    @app.get("/externo/ofertas/{oid}/registros")
    def registros_externos(oid: str, limite: int = Query(50, ge=1, le=200), desde: int = Query(0, ge=0),
                           authorization: Optional[str] = Header(None)):
        """Detrás de APISIX (token del VCVerifier + OPA). Se comprueba otra vez: el contrato manda aquí también."""
        if not verificar_externo:
            raise HTTPException(503, "el camino del Data Space no está activado")
        try:
            claims = verificar_externo(token_de(authorization))
        except Exception as e:
            raise HTTPException(401, f"token del Data Space no válido: {e}")
        vc = claims.get("verifiableCredential") or (claims.get("vc") or {})
        vc = vc[0] if isinstance(vc, list) and vc else vc
        titular = ((vc or {}).get("credentialSubject") or {}).get("id") or claims.get("sub")
        o = almacen.oferta(oid)
        if not o:
            raise HTTPException(404, f"no hay ninguna oferta publicada {oid}")
        c = almacen.contrato_vigente(oferta=oid, proveedor=o["tenant"], consumidor_did=str(titular))
        if not c:
            raise HTTPException(403, "ese participante no tiene un contrato vigente para esta oferta")
        return leer(o, c, via="dataspace", por=None, limite=limite, desde=desde)

    # ---------- identidad, cartera y confianza
    @app.get("/identidad")
    def mi_identidad(quien: Identidad = Depends(yo)):
        exigir(quien, CARTERA, "ver la credencial de la institución")
        return {**credencial(quien.tenant), "emisor": emisor.did, "tipo": TIPO_CREDENCIAL}

    @app.post("/presentacion")
    def presentar(p: Dict[str, Any] = Body(default={}), quien: Identidad = Depends(yo)):
        """La cartera custodiada firma, por la institución, una presentación de su credencial (para el verificador)."""
        exigir(quien, CARTERA, "presentar la credencial de la institución")
        c = credencial(quien.tenant)
        vp = D.presentacion(almacen.identidad(quien.tenant), [c["credencial"]], audiencia=p.get("audiencia"))
        return {"did": c["did"], "vp_token": vp}

    @app.post("/confianza/emisores", status_code=201)
    def confiar(p: Dict[str, Any] = Body(...), quien: Identidad = Depends(yo)):
        exigir(quien, {"admin-paas"}, "decidir en qué emisores confía el PaaS")
        did = str(p.get("did") or "")
        tipos = [str(t) for t in (p.get("tipos") or [TIPO_CREDENCIAL])]
        if not did.startswith("did:"):
            raise HTTPException(422, "did: el identificador del emisor")
        if not fiware:
            raise HTTPException(503, "el Data Space (perfil dataspace) no está en marcha")
        aviso = con_fiware(lambda: fiware.registrar_emisor(did, tipos), "registrar emisor")
        if aviso:
            raise HTTPException(502, aviso)
        return {"did": did, "tipos": tipos}

    app.state.emisor = emisor
    return app


def preparar_fiware(fiware: Fiware, emisor: D.Identidad, til_interno: str, intentos: int = 60) -> None:
    """Al arrancar: el PaaS como emisor de confianza (TIL) y su servicio en el CCS. Reintenta mientras arrancan."""
    for n in range(intentos):
        try:
            fiware.registrar_emisor(emisor.did, [TIPO_CREDENCIAL])
            fiware.registrar_servicio(til_interno)
            log.info("Data Space listo: emisor %s registrado en la lista de confianza y servicio %s en el CCS",
                     emisor.did, SERVICIO_DS)
            return
        except Exception as e:
            log.warning("FIWARE aún no responde (%d/%d): %s", n + 1, intentos, e)
            time.sleep(5)


def _emisor_persistente(ruta: str) -> D.Identidad:
    if os.path.exists(ruta):
        with open(ruta, "rb") as f:
            return D.Identidad.desde_pem(f.read())
    e = D.Identidad.nueva()
    os.makedirs(os.path.dirname(ruta) or ".", exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(e.pem())
    os.chmod(ruta, 0o600)
    return e


def _verificador_externo(jwks: str):
    import jwt
    cliente = jwt.PyJWKClient(jwks, cache_keys=True)

    def verificar(token: str) -> dict:
        clave = cliente.get_signing_key_from_jwt(token).key
        return jwt.decode(token, clave, algorithms=["RS256", "ES256", "PS256"], options={"verify_aud": False})
    return verificar


def _crear_desde_entorno() -> FastAPI:
    from sdk.identidad import Verificador
    from sdk.registro import Registro
    datos = os.environ.get("EMBAJADA_DATOS", "/data")
    emisor = _emisor_persistente(os.path.join(datos, "emisor.pem"))
    publicar: Callable[[dict], None] = lambda ev: log.info("evento (sin Kafka): %s", ev["type"])  # noqa: E731
    if os.environ.get("KAFKA_BOOTSTRAP"):
        from sdk.eventos import Publicador
        publicar = Publicador(os.environ["KAFKA_BOOTSTRAP"], "embajada").publicar
    fiware = None
    if os.environ.get("DS_TIL_URL"):
        fiware = Fiware(til=os.environ["DS_TIL_URL"], ccs=os.environ["DS_CCS_URL"], pap=os.environ["DS_PAP_URL"])
        threading.Thread(target=preparar_fiware, args=(fiware, emisor, os.environ["DS_TIL_URL"]), daemon=True).start()
    jwks = os.environ.get("DS_VERIFICADOR_JWKS")
    return crear_app(registro=Registro(os.environ.get("SCORPIO_URL", "http://scorpio:9090")),
                     verificador=Verificador(os.environ["KEYCLOAK_JWKS"], os.environ["KEYCLOAK_ISSUER"]),
                     almacen=Almacen(os.path.join(datos, "embajada.db")), publicar=publicar, fiware=fiware,
                     emisor=emisor, api_publico=os.environ.get("API_PUBLICO", ""),
                     verificar_externo=_verificador_externo(jwks) if jwks else None)


if os.environ.get("KEYCLOAK_JWKS"):
    app = _crear_desde_entorno()
