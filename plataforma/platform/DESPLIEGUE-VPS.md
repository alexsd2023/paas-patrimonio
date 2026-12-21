# Despliegue de la demo pública en un VPS (Contabo)

Perfil aparte: `docker-compose.publico.yml` se monta encima del compose normal. Turing y la red local no cambian.

```
Internet ──► 80/443  Caddy (HTTPS automático)
                      ├─ paas.‹dominio›       → APISIX → consola y API
                      └─ auth.paas.‹dominio›  → Keycloak (su /admin, bloqueado)
             el resto (Kafka, Scorpio, Postgres, Fuseki, MLflow, Jaeger…) sin puertos publicados
```

Ficheros del perfil, todos en `plataforma/platform/`:

| Fichero | Para qué |
|---|---|
| `docker-compose.publico.yml` | Añade Caddy, quita los puertos del resto y pone a Keycloak detrás del proxy |
| `caddy/Caddyfile` | Los dos dominios, HTTPS, cookie `Secure` y bloqueo de `/admin` de Keycloak |
| `.env.publico.example` | Plantilla del `.env` del VPS |
| `copia-publico.sh` | Copia diaria (Postgres, volúmenes y `.env`), conserva 7 días |

En los comandos, `‹dominio›` es tu dominio y `‹IP›` la IP del VPS.

---

## 0 · En el Mac: subir el código a GitHub

El VPS se instala con `git clone`. Todo lo que no esté en GitHub no llega.

```bash
cd ~/venvs/paas-patrimonio
git status --short            # revisa que no haya nada que no quieras subir
git add plataforma
git commit -m "Perfil público para el VPS y cambios pendientes"
git push
```

## 1 · Contratar el VPS en Contabo

- **Producto:** Cloud VPS con **16 GB de RAM o más**. La plataforma tiene unos 20 contenedores y varios son Java.
- **Región:** Unión Europea (Alemania).
- **Imagen:** **Ubuntu 24.04**.
- **Acceso:** pega tu **clave SSH pública** si el formulario lo permite. En el Mac: `cat ~/.ssh/id_ed25519.pub`, o créala antes con `ssh-keygen -t ed25519`. Si no lo permite, pon una contraseña de root larga.
- Sin extras: ni panel de control (Plesk/cPanel) ni almacenamiento adicional.

Contabo tarda desde unos minutos hasta algunas horas en activarlo. Te manda la **IP** por correo.

## 2 · DNS

En el proveedor de tu dominio, crea dos registros **A** que apunten a la IP del VPS:

| Nombre | Tipo | Valor |
|---|---|---|
| `paas` | A | ‹IP› |
| `auth.paas` | A | ‹IP› |

Comprueba desde el Mac que ya resuelven (puede tardar unos minutos): `dig +short paas.‹dominio›` y `dig +short auth.paas.‹dominio›` deben devolver la IP. **Sin esto, Caddy no consigue los certificados en el paso 7.**

## 3 · Primer acceso y seguridad básica

```bash
ssh root@‹IP›

apt update && apt -y full-upgrade
timedatectl set-timezone Europe/Madrid

# usuario de trabajo, con tu clave SSH
adduser --disabled-password --gecos "" paas
usermod -aG sudo paas
echo "paas ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/paas
mkdir -p /home/paas/.ssh && cp ~/.ssh/authorized_keys /home/paas/.ssh/
chown -R paas:paas /home/paas/.ssh && chmod 700 /home/paas/.ssh

# cortafuegos: solo SSH, HTTP y HTTPS
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443 && ufw --force enable

# 4 GB de swap: colchón para los picos de Java
fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# actualizaciones de seguridad automáticas
apt -y install unattended-upgrades fail2ban
```

**Antes de cerrar esta sesión**, abre otra terminal y comprueba que entras con `ssh paas@‹IP›`. Si funciona, desactiva el acceso por contraseña y el de root:

```bash
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/; s/^#\?PermitRootLogin .*/PermitRootLogin no/' /etc/ssh/sshd_config
systemctl restart ssh
```

Si Contabo no te dejó poner la clave SSH al contratar, cópiala desde el Mac antes de este paso: `ssh-copy-id root@‹IP›`.

## 4 · Docker

Desde aquí, todo como `paas` (`ssh paas@‹IP›`):

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker paas
exit        # sal y vuelve a entrar para que valga el grupo docker
```

```bash
ssh paas@‹IP›
docker run --rm hello-world
```

> **Ojo con ufw:** Docker abre en el cortafuegos todos los puertos que publica un contenedor, aunque ufw diga otra cosa. Por eso el perfil público quita todos los `ports:` salvo los de Caddy. No añadas `ports:` a ningún servicio en el VPS.

## 5 · Clonar el repositorio con una clave de solo lectura

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/github_paas -C "vps-paas"
cat ~/.ssh/github_paas.pub
```

En GitHub: **alexsd2023/paas-patrimonio → Settings → Deploy keys → Add deploy key**. Pega la clave y **no** marques «Allow write access».

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/github_paas
EOF
git clone git@github.com:alexsd2023/paas-patrimonio.git ~/paas-patrimonio
cd ~/paas-patrimonio/plataforma
```

## 6 · Configuración: `platform/.env`

```bash
cp platform/.env.publico.example platform/.env
chmod 600 platform/.env
nano platform/.env
```

Rellena todo lo marcado con `‹…›`:
- **Dominios:** `DOMINIO`, `AUTH_DOMINIO`, `KEYCLOAK_PUBLICO`, `API_PUBLICO` y el final de `MLFLOW_HOSTS`.
- **Correo:** `ACME_EMAIL`.
- **Secretos:** uno distinto para cada campo. Genera cada uno con `openssl rand -base64 32 | tr -d '/+=' | cut -c1-32`.
- **`CATALOGO_CLAVE`:** con el comando que aparece en el propio fichero.

**Guarda una copia del `.env` fuera del VPS**, en tu gestor de contraseñas. Sin `CATALOGO_CLAVE` no se pueden leer los secretos que guarden las instituciones.

Un atajo para no escribir el comando largo cada vez:

```bash
cat >> ~/.bashrc <<'EOF'
dc() { docker compose --env-file platform/.env -f platform/docker-compose.yml -f platform/docker-compose.publico.yml "$@"; }
EOF
source ~/.bashrc
```

## 7 · Arrancar

```bash
cd ~/paas-patrimonio/plataforma
dc config --quiet && echo "configuración OK"
dc up -d --build          # la primera vez tarda (construye las imágenes Python y baja las de Java)
dc ps                     # espera a que todo esté running / healthy (Keycloak y Scorpio, 1–3 min)
dc logs -f caddy          # deben salir «certificate obtained successfully» para los dos dominios
```

Si Caddy no consigue los certificados, el DNS aún no apunta a la IP (paso 2), o el 80/443 no están abiertos.

## 8 · Cambiar las contraseñas de los usuarios sembrados

El realm trae usuarios de prueba con contraseñas conocidas. En una demo abierta hay que cambiarlas:

```bash
cd ~/paas-patrimonio/plataforma
set -a; . platform/.env; set +a
KC="dc exec -T keycloak /opt/keycloak/bin/kcadm.sh"
$KC config credentials --server http://localhost:8080 --realm master --user admin --password "$KEYCLOAK_ADMIN_PASSWORD"
for u in admin.paas m.ortega paleografa-test p.otro; do
  p=$(openssl rand -base64 18 | tr -d '/+=')
  $KC set-password -r paas --username "$u" --new-password "$p" && echo "$u  $p"
done
```

Las contraseñas se muestran **solo esta vez**. Apúntalas en tu gestor.

## 9 · Comprobaciones

Desde el Mac:

```bash
# 1. La consola responde por HTTPS
curl -sI https://paas.‹dominio›/panel | head -1                  # HTTP/2 200 (o 302)
# 2. Keycloak publica su realm con el emisor correcto
curl -s https://auth.paas.‹dominio›/realms/paas | python3 -m json.tool | grep issuer   # https://auth.paas.‹dominio›/realms/paas
# 3. La administración de Keycloak, cerrada
curl -s -o /dev/null -w "%{http_code}\n" https://auth.paas.‹dominio›/admin/      # 403
# 4. Nada más expuesto: todos deben fallar
for p in 3030 5000 8180 9080 9090 9092 16686; do nc -z -w 3 ‹IP› $p && echo "ABIERTO $p" || echo "cerrado $p"; done
```

En el navegador:
1. `https://paas.‹dominio›/panel`: entra como `m.ortega` con su nueva contraseña.
2. Abre las consolas técnicas (Temporal, Kafka, Jaeger, MLflow, Fuseki) desde la consola.
3. Da de alta una institución de prueba en `/panel/alta`, activa el Legajo y entrega un legajo. Debe avanzar solo hasta la transcripción.
4. En **Recetas**, lanza «Edición anotada» con una institución que tenga su propia `SCRIPTORIUM_API_KEY`.

Si necesitas la consola de administración de Keycloak: pon tu IP en `ADMIN_IP` (por ejemplo `81.2.3.4/32`; la ves en `curl ifconfig.me`), ejecuta `dc up -d caddy` y entra en `https://auth.paas.‹dominio›/admin`. Al terminar, vuelve a poner `127.0.0.1/32` y repite `dc up -d caddy`.

## 10 · Copias de seguridad diarias

```bash
chmod +x ~/paas-patrimonio/plataforma/platform/copia-publico.sh
sudo mkdir -p /var/backups/paas && sudo chown paas /var/backups/paas
~/paas-patrimonio/plataforma/platform/copia-publico.sh      # prueba manual
( crontab -l 2>/dev/null; echo "30 4 * * * $HOME/paas-patrimonio/plataforma/platform/copia-publico.sh >> $HOME/copia.log 2>&1" ) | crontab -
```

Las copias se guardan en el mismo VPS. Para no perderlas si el VPS cae, bájalas de vez en cuando al Mac: `rsync -av paas@‹IP›:/var/backups/paas/ ~/copias-paas/`. Si tu plan de Contabo incluye **snapshots**, haz también uno desde su panel tras el paso 9.

## 11 · Actualizar

En el Mac, `git push` de los cambios. Después, en el VPS:

```bash
cd ~/paas-patrimonio/plataforma
git pull
dc up -d --build
dc ps
```

### Actualizar a una versión con el gemelo patrimonial (una sola vez)

Además de lo anterior, esa versión necesita:

```bash
cd ~/paas-patrimonio/plataforma
# 1. la clave interna del catálogo (sin ella, compose no arranca)
echo "CATALOGO_INTERNO_CLAVE=$(openssl rand -base64 32 | tr -d '/+=' | cut -c1-32)" >> platform/.env
# 2. los roles gestor, conservador y tecnico en el Keycloak en marcha (sin usuarios de prueba en la demo pública)
(cd platform && sh keycloak/roles-gemelo.sh)
# 3. construir y arrancar; APISIX se recrea para leer sus rutas nuevas
dc up -d --build
dc up -d --force-recreate apisix
dc run --rm suscripciones
```

Guarda también la clave nueva en tu gestor de contraseñas, con el resto del `.env`.

### Actualizar a una versión con el Data Space (una sola vez)

Esta versión añade la **embajada**, que se encarga de las ofertas y los contratos entre instituciones, y el producto **Compartir registros**. Usa `KEYCLOAK_PUBLICO` y `API_PUBLICO`, que ya están en `platform/.env`, así que no hay que añadir nada al `.env`. Caddy tampoco cambia: todo `DOMINIO` va ya a APISIX.

```bash
cd ~/paas-patrimonio/plataforma
git pull
dc config --quiet && echo "configuración OK"
dc up -d --build                        # construye la embajada y el panel con el producto nuevo
dc up -d --force-recreate kafka-init    # crea el buzón «dataspace»
dc up -d --force-recreate apisix        # rutas /api/v1/dataspace, /verificador y /ds, y el plugin opa de FIWARE
dc ps embajada                          # debe quedar «healthy»
dc logs --tail 30 embajada
```

**Comprobarlo en la consola.** La demo pública no tiene los usuarios de prueba, así que `scripts/dataspace_check.py` no sirve aquí. Hazlo con dos instituciones:

1. Con la primera, activa «Compartir registros» en el Marketplace y publica una oferta en «Mis ofertas».
2. La oferta sale en el catálogo público: `https://DOMINIO/api/v1/dataspace/catalogo`.
3. Con la segunda, activa también el producto y ve a «Disponibles». «Leer registros» no aparece hasta que firmas; tras «Aceptar condiciones y firmar», ya lee.
4. En «Contratos», retira el contrato: deja de poder leer.

#### Conector FIWARE (opcional)

El conector abre el Data Space a participantes de fuera del PaaS, con credenciales verificables, ODRL y OPA. Actívalo cuando lo hayas probado en el servidor de desarrollo con `python scripts/dataspace_check.py --fiware`.

```bash
cd ~/paas-patrimonio/plataforma
free -h                                 # añade varios contenedores Java: comprueba que hay memoria
cat >> platform/.env <<EOT
COMPOSE_PROFILES=dataspace
DS_DB_CLAVE=$(openssl rand -base64 24 | tr -d '/+=')
DS_TIL_URL=http://trusted-issuers-list:8080
DS_CCS_URL=http://credentials-config-service:8080
DS_PAP_URL=http://odrl-pap:8080
DS_VERIFICADOR_JWKS=http://vcverifier:3000/.well-known/jwks
EOT
dc up -d                                # descarga y arranca ds-db, TIL, CCS, verificador, ODRL-PAP y OPA
dc up -d --force-recreate embajada apisix
dc logs embajada | grep -i fiware       # debe registrar el emisor y el servicio paas-patrimonio
```

- Con el conector activo, `/verificador/*` queda abierto en Internet, como pide el protocolo para que entren participantes de fuera.
- Guarda `DS_DB_CLAVE` en tu gestor de contraseñas, con el resto del `.env`.
- Para apagarlo, quita esas líneas del `.env` y ejecuta `dc --profile dataspace stop` y `dc up -d --force-recreate embajada`.
- Si algo falla: `dc logs --tail 50 embajada apisix vcverifier opa odrl-pap`.

---

### Actualizar a una versión con «Explorar el catálogo» (una sola vez)

El producto nuevo «Explorar el catálogo» deja recorrer los registros de cada institución y enriquecerlos (materias, fechas, lugares, notas y enlace al legajo). Lo sirve el servicio de catálogo y los cambios van al notario por un buzón nuevo, `catalogo`.

```bash
cd ~/paas-patrimonio/plataforma
git pull
dc up -d --build catalogo panel procedencia embajada
dc up -d --force-recreate kafka-init    # crea el buzón «catalogo»
```

Después, en la consola: Marketplace › «Explorar el catálogo» › Activar. Abre un registro, añade una materia y guarda: en «Historial» debe aparecer el acta «Enriquecimiento guardado».

---

## Lo que esta demo no cubre todavía

- **Límite de altas.** El alta está abierta sin límite por hora. Si aparecen altas de bots, pon `REGISTRO=cerrado` y ejecuta `dc up -d instituciones`.
- **Usuarios de prueba en la pantalla de entrada.** La consola sigue mostrando los nombres de los usuarios de prueba, aunque sus contraseñas ya no son las de ejemplo. Quitarlos requiere un pequeño cambio de código.
- **Consolas técnicas compartidas.** Enseñan los datos de todas las instituciones. Conviene un aviso de «no subas datos reales» y un reinicio periódico de la demo.
- **Componentes en modo desarrollo.** Keycloak (H2) y Temporal funcionan en modo desarrollo, Kafka tiene un solo nodo y las imágenes no tienen versión fija. No hay monitorización ni alertas. Todo eso es la fase siguiente si la demo pasa a ser un servicio.

## 12 · Visitas: IP, hora, tiempo dentro y ubicación

Caddy guarda un registro de accesos en `/var/log/caddy/accesos.log` (JSON, con rotación; como máximo 30 días, porque contiene IP de visitantes).

```bash
platform/visitas.sh                 # últimos 7 días
platform/visitas.sh 30 MX           # 30 días, solo México (ES, US…)
platform/visitas.sh 30 csv > ~/visitas.csv     # para Excel
```

Una línea por visita (peticiones de una IP sin pausas de más de 30 minutos): hora de llegada, IP, tiempo dentro (de la primera a la última petición), sitio (`paas`, `auth`, `neo4j`) y ciudad, región y país según la base gratuita de DB-IP (CC BY 4.0), que el script baja sola una vez al mes. La ubicación es aproximada. Las conexiones directas a Neo4j por el 7687 no pasan por Caddy y no aparecen.

## 13 · Neo4j

Neo4j Community va en el perfil público: la plataforma llega a él por `bolt://neo4j:7687` y sus puertos solo se abren en `127.0.0.1` del VPS (no en internet).

1. En `platform/.env`, añade `NEO4J_PASSWORD` (8 caracteres o más) y, si quieres, `NEO4J_HEAP` y `NEO4J_PAGECACHE`.
2. Arráncalo: `dc up -d neo4j` y espera a `dc ps neo4j` → `healthy`.
3. Desde internet: crea en el DNS el registro A `neo4j.paas` → ‹IP›, pon `NEO4J_DOMINIO=neo4j.paas.‹dominio›` en `platform/.env` y recrea Caddy (`dc up -d --force-recreate caddy`). Abre `https://neo4j.paas.‹dominio›` y conecta con `bolt+s://neo4j.paas.‹dominio›:443`, usuario `neo4j`. Sin exponerlo, también vale un túnel: `ssh -L 7474:localhost:7474 -L 7687:localhost:7687 paas@‹IP›` y `http://localhost:7474`.
4. La copia diaria lo incluye: lo para unos segundos y guarda `neo4j.dump`. Para restaurarlo:
   ```bash
   dc stop neo4j
   docker run --rm -v paas_neo4j-data:/data -v /var/backups/paas/‹fecha›:/backups neo4j:2026-community \
     neo4j-admin database load neo4j --from-path=/backups --overwrite-destination=true
   dc start neo4j
   ```
