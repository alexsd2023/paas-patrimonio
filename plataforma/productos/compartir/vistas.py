"""Las vistas del producto «Compartir registros» (HTML y JS dentro de la consola)."""

ESTILO = r"""
.ofertas{display:grid;gap:14px}
.oferta{display:grid;gap:8px}
.oferta .cab{display:flex;justify-content:space-between;gap:12px;align-items:baseline;flex-wrap:wrap}
.conds{display:flex;flex-wrap:wrap;gap:6px}
.cond{font-size:12px;padding:2px 9px;border-radius:999px;background:var(--bg);border:1px solid var(--line)}
.dato{color:var(--muted);font-size:13px}
form.nueva{display:grid;gap:12px;max-width:620px}
form.nueva select{font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg)}
form.nueva fieldset{border:1px solid var(--line);border-radius:8px;padding:10px 14px;display:flex;flex-wrap:wrap;gap:8px 18px}
form.nueva fieldset label{display:flex;gap:6px;align-items:center}
.registros{margin-top:10px;max-height:320px;overflow:auto;font-size:13px}
.did{font:12px var(--mono);word-break:break-all;color:var(--muted)}
"""

SCRIPT = r"""
const BASE = CFG.base;
const PUEDE_OFRECER = CFG.roles.includes('archivera') || CFG.roles.includes('admin-institucion');
const conds = o => (o.condicionesTexto || []).map(t => `<span class="cond">${esc(t)}</span>`).join('') || '<span class="dato">Sin condiciones</span>';
const enviar = (url, metodo, cuerpo) => api(url, {method: metodo, headers: {'Content-Type': 'application/json'},
                                                  body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo)});
"""

OFERTAS = """<div class="dos-col" style="display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,420px);gap:20px;align-items:start">
<section aria-labelledby="t-of"><div class="cab"><h2 id="t-of">Mis ofertas</h2></div>
<p class="dato">Lo que tu institución comparte. Los registros no salen del catastro: quien firma un contrato los lee aquí.</p>
<div class="ofertas" id="lista"><p class="vacio">Cargando…</p></div></section>
<section class="tarjeta" id="panel-nueva"><h3 style="margin-top:0">Nueva oferta</h3>
<form class="nueva" id="nueva">
<label>Identificador <input name="id" required pattern="[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?" placeholder="notariales-1560"></label>
<label>Título <input name="titulo" required placeholder="Registros notariales 1560–1600"></label>
<label>Descripción <input name="descripcion"></label>
<label>Colección del catálogo <select name="conjunto" id="conjunto"><option value="">Cargando colecciones…</option></select></label>
<p class="dato" id="conjunto-nota" style="margin:-6px 0 0">Las colecciones son los conjuntos (OAI-PMH) con los que se importó el catálogo.</p>
<fieldset><legend>Condiciones</legend>
<label><input type="checkbox" name="c" value="cita" checked> Citar la fuente</label>
<label><input type="checkbox" name="c" value="no_comercial"> Sin uso comercial</label>
<label><input type="checkbox" name="c" value="sin_ia"> Sin entrenar modelos de IA</label>
<label><input type="checkbox" name="c" value="sin_copia"> Sin reproducir</label></fieldset>
<label>Caduca <input name="caduca" type="date"></label>
<button class="btn" type="submit">Publicar oferta</button></form></section></div>"""

SCRIPT_OFERTAS = r"""
if (!PUEDE_OFRECER) $('#panel-nueva').hidden = true;
async function colecciones() {
  if (!PUEDE_OFRECER) return;
  const sel = $('#conjunto');
  try {
    const c = await api(BASE + '/api/conjuntos');
    sel.innerHTML = `<option value="">Todo el catálogo (${c.total} registros)</option>` +
      c.conjuntos.map(x => `<option value="${esc(x.conjunto)}">${esc(x.conjunto)} (${x.registros} ${x.registros === 1 ? 'registro' : 'registros'})</option>`).join('');
    if (!c.total) $('#conjunto-nota').textContent = 'Tu catálogo está vacío: impórtalo antes de ofrecerlo.';
    else if (!c.conjuntos.length) $('#conjunto-nota').textContent = 'Tus registros no tienen colecciones: se ofrecerá todo el catálogo.';
  } catch (e) { sel.innerHTML = '<option value="">Todo el catálogo</option>'; $('#conjunto-nota').textContent = e.message; }
}
colecciones();
async function cargar() {
  let os;
  try { os = await api(BASE + '/api/ofertas'); } catch (e) { $('#lista').innerHTML = `<p class="aviso">${esc(e.message)}</p>`; return; }
  if (!os.length) { $('#lista').innerHTML = '<p class="vacio">Tu institución aún no ofrece nada.</p>'; return; }
  $('#lista').innerHTML = os.map(o => `<article class="tarjeta oferta">
    <div class="cab"><h3 style="margin:0">${esc(o.titulo)}</h3><span class="pill ${o.estado === 'publicada' ? 'ok' : ''}">${esc(o.estado)}</span></div>
    <div class="dato"><span class="mono">${esc(o.id)}</span> · ${esc(o.registros)} registros${o.conjunto ? ' del conjunto «' + esc(o.conjunto) + '»' : ''}${o.caduca ? ' · caduca ' + esc(o.caduca) : ''} · ${esc(o.por)}</div>
    ${o.descripcion ? `<p style="margin:0">${esc(o.descripcion)}</p>` : ''}
    <div class="conds">${conds(o)}</div>
    ${o.estado === 'publicada' && PUEDE_OFRECER ? `<div><button class="btn sec" data-retirar="${esc(o.id)}">Retirar</button></div>` : ''}
  </article>`).join('');
  document.querySelectorAll('[data-retirar]').forEach(b => b.onclick = async () => {
    if (!confirm('¿Retirar la oferta? Sus contratos dejan de dar acceso.')) return;
    try { await enviar(BASE + '/api/ofertas/' + encodeURIComponent(b.dataset.retirar), 'DELETE'); aviso('Oferta retirada', true); cargar(); }
    catch (e) { aviso(e.message); }
  });
}
$('#nueva').onsubmit = async ev => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const cuerpo = {id: f.get('id'), titulo: f.get('titulo'), descripcion: f.get('descripcion') || '',
                  conjunto: f.get('conjunto') || null, condiciones: f.getAll('c'), caduca: f.get('caduca') || null};
  try { const o = await enviar(BASE + '/api/ofertas', 'POST', cuerpo); aviso(`Publicada: ${o.registros} registros`, true); ev.target.reset(); cargar(); colecciones(); }
  catch (e) { aviso(e.message); }
};
cargar();
"""

DISPONIBLES = """<section aria-labelledby="t-d"><div class="cab"><h2 id="t-d">Disponibles</h2></div>
<p class="dato">Lo que otras instituciones del PaaS ofrecen. Al aceptar, tu institución firma un contrato con sus condiciones.</p>
<div class="ofertas" id="lista"><p class="vacio">Cargando…</p></div></section>"""

SCRIPT_DISPONIBLES = r"""
async function cargar() {
  let os;
  try { os = await api(BASE + '/api/disponibles'); } catch (e) { $('#lista').innerHTML = `<p class="aviso">${esc(e.message)}</p>`; return; }
  if (!os.length) { $('#lista').innerHTML = '<p class="vacio">Ninguna otra institución ofrece registros todavía.</p>'; return; }
  $('#lista').innerHTML = os.map(o => `<article class="tarjeta oferta" data-o="${esc(o.id)}" data-p="${esc(o.proveedor)}">
    <div class="cab"><h3 style="margin:0">${esc(o.titulo)}</h3><span class="dato">${esc(o.proveedor)}</span></div>
    <div class="dato">${esc(o.registros)} registros${o.caduca ? ' · hasta ' + esc(o.caduca) : ''}</div>
    ${o.descripcion ? `<p style="margin:0">${esc(o.descripcion)}</p>` : ''}
    <div class="conds">${conds(o)}</div>
    <div>${o.contrato ? '<button class="btn" data-leer>Leer registros</button>'
                      : '<button class="btn sec" data-aceptar>Aceptar condiciones y firmar</button>'}</div>
    <div class="registros" hidden></div></article>`).join('');
  document.querySelectorAll('[data-aceptar]').forEach(b => b.onclick = async () => {
    const art = b.closest('article');
    if (!confirm('Tu institución se compromete a cumplir estas condiciones. ¿Firmar?')) return;
    try { await enviar(`${BASE}/api/disponibles/${encodeURIComponent(art.dataset.o)}/contrato?proveedor=${encodeURIComponent(art.dataset.p)}`, 'POST', {acepto: true});
          aviso('Contrato firmado', true); cargar(); }
    catch (e) { aviso(e.message); }
  });
  document.querySelectorAll('[data-leer]').forEach(b => b.onclick = async () => {
    const art = b.closest('article'), caja = art.querySelector('.registros');
    try {
      const d = await api(`${BASE}/api/disponibles/${encodeURIComponent(art.dataset.o)}/registros?proveedor=${encodeURIComponent(art.dataset.p)}`);
      const v = (r, k) => (r[k] && typeof r[k] === 'object' && 'value' in r[k]) ? r[k].value : (r[k] ?? '');
      caja.innerHTML = `<p class="dato">${d.total} registros · ${esc(d.condiciones.join(' · '))}</p><table><thead><tr><th>Registro</th><th>Título</th></tr></thead><tbody>${
        d.registros.map(r => `<tr><td class="mono">${esc(r.id.split(':').pop())}</td><td>${esc(v(r, 'titulo'))}</td></tr>`).join('')}</tbody></table>`;
      caja.hidden = false;
    } catch (e) { aviso(e.message); }
  });
}
cargar();
"""

CONTRATOS = """<section aria-labelledby="t-c"><div class="cab"><h2 id="t-c">Contratos</h2></div>
<div class="tarjeta" style="margin-bottom:16px"><h3 style="margin-top:0">Identidad de tu institución en el Data Space</h3>
<p class="dato">El DID con el que firma tu institución y su credencial «InstitucionPatrimonial», emitida por la plataforma.</p>
<div class="did" id="did">Solo quien administra la institución o la archivera la ven.</div></div>
<h3>Como proveedora</h3><div class="tabla" id="prov"><p class="vacio">Cargando…</p></div>
<h3>Como consumidora</h3><div class="tabla" id="cons"><p class="vacio">Cargando…</p></div></section>"""

SCRIPT_CONTRATOS = r"""
const tabla = (cs, lado) => !cs.length ? '<p class="vacio">Ninguno.</p>' : `<table><thead><tr><th>Contrato</th><th>Oferta</th><th>${lado === 'prov' ? 'Consumidora' : 'Proveedora'}</th><th>Vía</th><th>Estado</th><th></th></tr></thead><tbody>${
  cs.map(c => `<tr><td class="mono">${esc(c.id)}</td><td>${esc(c.titulo || c.oferta)}</td><td>${esc(lado === 'prov' ? c.consumidor : c.proveedor)}<div class="did">${esc(lado === 'prov' ? c.consumidor_did : '')}</div></td>
    <td>${esc(c.via)}</td><td><span class="pill ${c.vigente ? 'ok' : ''}">${c.vigente ? 'vigente' : esc(c.estado)}</span></td>
    <td>${c.estado === 'firmado' ? `<button class="btn sec" data-retirar="${esc(c.id)}">Retirar</button>` : ''}</td></tr>`).join('')}</tbody></table>`;
async function cargar() {
  try {
    const d = await api(BASE + '/api/contratos');
    $('#prov').innerHTML = tabla(d.comoProveedor, 'prov'); $('#cons').innerHTML = tabla(d.comoConsumidor, 'cons');
  } catch (e) { $('#prov').innerHTML = `<p class="aviso">${esc(e.message)}</p>`; $('#cons').innerHTML = ''; return; }
  document.querySelectorAll('[data-retirar]').forEach(b => b.onclick = async () => {
    if (!confirm('¿Retirar el contrato? Deja de dar acceso a los registros.')) return;
    try { await enviar(BASE + '/api/contratos/' + encodeURIComponent(b.dataset.retirar), 'DELETE'); aviso('Contrato retirado', true); cargar(); }
    catch (e) { aviso(e.message); }
  });
}
if (PUEDE_OFRECER) api(BASE + '/api/identidad').then(i => { $('#did').innerHTML = `<strong>DID</strong> ${esc(i.did)}<br><strong>Emisor</strong> ${esc(i.emisor)}`; }).catch(() => {});
cargar();
"""
