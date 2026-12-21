"""Comprueba el Data Space de punta a punta: compartir registros entre instituciones, dentro y fuera del PaaS.

    python scripts/dataspace_check.py            # camino interno (siempre)
    python scripts/dataspace_check.py --fiware   # además, el camino FIWARE (perfil dataspace levantado)

Camino interno (la embajada, con los tokens de Keycloak):
1. m.ortega (archivo-villanueva) publica una oferta de su catálogo con condiciones; sale en el catálogo DCAT público.
2. p.otro (otro-archivo) no puede leerla sin contrato (403); acepta las condiciones, firma y la lee.
3. Al retirar el contrato, deja de poder leerla.

Camino FIWARE (participante de fuera del PaaS, con su credencial verificable):
4. El script hace de participante externo: crea su did:key y un emisor de credenciales propio.
   admin.paas registra ese emisor en la lista de confianza (TIL); m.ortega firma un contrato con el DID externo
   (la embajada pone su política ODRL en el PAP → OPA).
5. El participante presenta su credencial al verificador (VCVerifier) y recibe un token; con él lee la oferta por
   /ds/ofertas/<id>/registros: APISIX valida el token y pregunta a OPA.
6. Otro participante con credencial válida pero sin contrato recibe 403.

Cada ejecución crea su oferta «comprobacion-xxxxxx» y la retira al final.
"""
import json
import secrets
import sys
import time
import urllib.parse
import urllib.request

from _comun import env, http, token

API = env("API_URL")
FIWARE = "--fiware" in sys.argv
OID = f"comprobacion-{secrets.token_hex(3)}"
D = f"{API}/api/v1/dataspace"


def falla(msg, pista=""):
    sys.exit(f"✗ {msg}" + (f"\n  Pista: {pista}" if pista else ""))


def ok(cond, msg, detalle=None, pista=""):
    if not cond:
        falla(f"{msg}: {detalle}" if detalle is not None else msg, pista)
    print(f"✓ {msg}")


prov, cons = token("m.ortega"), token("p.otro")

# 1 · oferta
est, r = http(f"{D}/ofertas", {"id": OID, "titulo": f"Comprobación {OID}", "condiciones": ["cita", "sin_ia"]}, prov)
if est == 404:
    falla("la puerta no conoce /api/v1/dataspace", "¿recargaste APISIX y levantaste la embajada? docker compose up -d embajada")
ok(est == 201, f"m.ortega publica la oferta {OID} ({(r or {}).get('registros')} registros)", (est, r))
est, cat = http(f"{D}/catalogo")
ok(est == 200 and any(d["dct:identifier"] == OID for d in cat["dcat:dataset"]), "la oferta sale en el catálogo DCAT público",
   (est, str(cat)[:200]))

# 2 · contrato interno
q = urllib.parse.urlencode({"proveedor": "archivo-villanueva"})
est, r = http(f"{D}/ofertas/{OID}/registros?{q}", token=cons)
ok(est == 403, "sin contrato, otro-archivo no lee los registros (403)", (est, r))
est, con = http(f"{D}/ofertas/{OID}/contratos?{q}", {"acepto": True}, cons)
ok(est == 201 and con.get("vigente"), f"p.otro acepta las condiciones y firma el contrato {con.get('id')}", (est, con))
est, r = http(f"{D}/ofertas/{OID}/registros?{q}", token=cons)
ok(est == 200 and "registros" in r, f"otro-archivo lee la oferta: {r.get('total')} registros, {r.get('condiciones')}",
   (est, r))
est, r = http(f"{D}/contratos/{con['id']}", token=prov, metodo="DELETE")
ok(est == 200, "m.ortega retira el contrato", (est, r))
est, r = http(f"{D}/ofertas/{OID}/registros?{q}", token=cons)
ok(est == 403, "con el contrato retirado, deja de leerla (403)", (est, r))


def retirar_y_salir(codigo=0):
    http(f"{D}/ofertas/{OID}", token=prov, metodo="DELETE")
    print(f"✓ Oferta {OID} retirada")
    sys.exit(codigo)


if not FIWARE:
    print("· Camino FIWARE no comprobado (añade --fiware con el perfil dataspace levantado)")
    retirar_y_salir()

# 4 · participante externo
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from sdk import did as D_  # noqa: E402

est, salud = http(f"{API}/verificador/health")
ok(est == 200, "el verificador responde por la puerta", (est, salud), "docker compose --profile dataspace ps vcverifier")
emisor, externo, intruso = D_.Identidad.nueva(), D_.Identidad.nueva(), D_.Identidad.nueva()
est, r = http(f"{D}/confianza/emisores", {"did": emisor.did}, token("admin.paas"))
ok(est == 201, "admin.paas registra el emisor del participante en la lista de confianza (TIL)", (est, r))
est, ext = http(f"{D}/contratos/externos", {"oferta": OID, "did": externo.did, "nombre": "Participante de prueba"}, prov)
ok(est == 201, f"m.ortega firma un contrato con el DID externo ({ext.get('id')})", (est, ext))
if ext.get("aviso"):
    print(f"  ! {ext['aviso']}")

est, conf = http(f"{API}/verificador/services/paas-patrimonio/.well-known/openid-configuration")
ok(est == 200 and conf.get("token_endpoint"), "el servicio paas-patrimonio está en el verificador (CCS)", (est, conf),
   "la embajada lo registra al arrancar: docker compose logs embajada | grep -i fiware")
token_url = f"{API}/verificador" + urllib.parse.urlparse(conf["token_endpoint"]).path


def token_ds(titular):
    vc = D_.emitir_credencial(emisor, titular=titular.did, tipo="InstitucionPatrimonial",
                              sujeto={"institucion": "participante-externo"})
    vp = D_.presentacion(titular, [vc], audiencia=token_url)
    cuerpo = urllib.parse.urlencode({"grant_type": "vp_token", "vp_token": vp, "scope": "default"}).encode()
    req = urllib.request.Request(token_url, data=cuerpo, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())["access_token"]
    except urllib.error.HTTPError as e:
        falla(f"el verificador no da token: {e.code} {e.read().decode()[:300]}",
              "mira docker compose logs vcverifier (¿emisor en la TIL? ¿tipo de credencial en el CCS?)")


# 5 · lectura por el Data Space (OPA puede tardar unos segundos en cargar la política)
tok = token_ds(externo)
print("✓ el participante presenta su credencial y el verificador le da un token")
for _ in range(10):
    est, r = http(f"{API}/ds/ofertas/{OID}/registros", token=tok)
    if est == 200:
        break
    time.sleep(2)
ok(est == 200, f"lee la oferta por /ds (APISIX + OPA + contrato): {r.get('total') if isinstance(r, dict) else r}", (est, r),
   "docker compose logs apisix opa odrl-pap")

# 6 · sin contrato
est, r = http(f"{API}/ds/ofertas/{OID}/registros", token=token_ds(intruso))
ok(est == 403, "otro participante con credencial válida pero sin contrato: 403", (est, r))
retirar_y_salir()
