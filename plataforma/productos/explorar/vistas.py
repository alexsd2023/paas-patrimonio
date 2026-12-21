"""Las vistas del producto «Explorar el catálogo»."""

ESTILO = r"""
.barra-busca{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:4px 0 16px}
.barra-busca input[type=search]{flex:1;min-width:240px;font:inherit;padding:9px 12px;border:1px solid var(--line);border-radius:8px}
.barra-busca select{font:inherit;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg)}
.dato{color:var(--muted);font-size:13px}
.filas td a{color:inherit;text-decoration:none;font-weight:600}.filas td a:hover{text-decoration:underline}
.marca{font-size:11px;padding:2px 8px;border-radius:999px;background:#EFE6D6;color:#6B5226;white-space:nowrap}
.col{font-size:12px;padding:1px 8px;border-radius:999px;border:1px solid var(--line);margin:0 4px 2px 0;display:inline-block}
.paginas{display:flex;gap:8px;align-items:center;justify-content:flex-end;margin-top:12px}
.ficha{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(320px,1fr);gap:20px;align-items:start}
.ficha dl{display:grid;grid-template-columns:150px 1fr;gap:8px 14px;margin:0}
.ficha dt{color:var(--muted);font-size:13px}.ficha dd{margin:0}
.ficha h3{margin:0 0 4px}.sello{font-size:12px;color:var(--muted);margin-bottom:12px}
.enr{border-left:4px solid #8A6D3B}
.enr form{display:grid;gap:12px}.enr label{display:grid;gap:4px;font-size:14px}
.enr textarea,.enr input{box-sizing:border-box;width:100%;min-width:0;font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px}
.enr .dos{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:10px}
.enr .botones{display:flex;gap:10px}
.materia a{font-size:12px;margin-left:6px}
.lado{display:grid;gap:16px}
.actas li{margin-bottom:6px}
"""

LISTA = """<section aria-labelledby="t-r"><div class="cab"><h2 id="t-r">Registros</h2></div>
<p class="dato" id="resumen">Cargando…</p>
<div class="barra-busca">
<input type="search" id="q" placeholder="Buscar en título, creadores, fechas, materias, notas…">
<select id="coleccion"><option value="">Todas las colecciones</option></select>
<label class="dato"><input type="checkbox" id="enr"> Solo enriquecidos</label></div>
<div class="tabla" id="tabla"><p class="vacio">Cargando…</p></div>
<div class="paginas" id="paginas"></div></section>"""

SCRIPT_LISTA = r"""
const BASE = CFG.base;
const est = {q: '', coleccion: '', enr: false, pagina: 1};
try { Object.assign(est, JSON.parse(sessionStorage.getItem('explorar') || '{}')); } catch (e) {}
$('#q').value = est.q; $('#enr').checked = est.enr;
let cuenta = null;
async function cargar() {
  try { sessionStorage.setItem('explorar', JSON.stringify(est)); } catch (e) {}
  const p = new URLSearchParams({q: est.q, coleccion: est.coleccion, solo_enriquecidos: est.enr, pagina: est.pagina});
  let d;
  try { d = await api(BASE + '/api/fichas?' + p); } catch (e) { $('#tabla').innerHTML = `<p class="aviso">${esc(e.message)}</p>`; return; }
  const sel = $('#coleccion');
  if (sel.options.length === 1) {
    sel.innerHTML += d.colecciones.map(c => `<option value="${esc(c.conjunto)}">${esc(c.conjunto)} (${c.registros})</option>`).join('');
    sel.value = est.coleccion;
  }
  $('#resumen').textContent = d.enCatalogo
    ? `${d.enCatalogo} registros en el catálogo de tu institución · ${d.colecciones.length} colecciones` + (d.enCatalogo >= d.limite ? ` · se muestran los ${d.limite} primeros` : '')
    : 'Tu catálogo está vacío: impórtalo con un conector OAI-PMH (Catálogo › Conectores).';
  if (!d.filas.length) { $('#tabla').innerHTML = '<p class="vacio">Ningún registro con esos filtros.</p>'; $('#paginas').innerHTML = ''; return; }
  $('#tabla').innerHTML = `<table class="filas"><thead><tr><th>Título</th><th>Creadores</th><th>Fechas</th><th>Colecciones</th><th></th></tr></thead><tbody>${
    d.filas.map(f => `<tr><td><a href="${BASE}/ficha/${encodeURIComponent(f.id)}">${esc(f.titulo || '(sin título)')}</a></td>
      <td>${esc(f.creadores.join('; '))}</td><td>${esc(f.fechas.join('; '))}</td>
      <td>${f.colecciones.map(c => `<span class="col">${esc(c)}</span>`).join('')}</td>
      <td>${f.enriquecido ? '<span class="marca">enriquecido</span>' : ''}</td></tr>`).join('')}</tbody></table>`;
  $('#paginas').innerHTML = `<span class="dato">${d.total} registros · página ${d.pagina} de ${d.paginas}</span>
    <button class="btn sec" id="ant" ${d.pagina <= 1 ? 'disabled' : ''}>Anterior</button>
    <button class="btn sec" id="sig" ${d.pagina >= d.paginas ? 'disabled' : ''}>Siguiente</button>`;
  $('#ant').onclick = () => { est.pagina--; cargar(); };
  $('#sig').onclick = () => { est.pagina++; cargar(); };
}
let espera;
$('#q').oninput = () => { clearTimeout(espera); espera = setTimeout(() => { est.q = $('#q').value; est.pagina = 1; cargar(); }, 300); };
$('#coleccion').onchange = () => { est.coleccion = $('#coleccion').value; est.pagina = 1; cargar(); };
$('#enr').onchange = () => { est.enr = $('#enr').checked; est.pagina = 1; cargar(); };
cargar();
"""

FICHA = """<p><a href="{base}" class="dato">← Volver a los registros</a></p>
<div class="ficha">
<section class="tarjeta"><h3 id="titulo">Cargando…</h3>
<p class="sello">Del catálogo de origen · se actualiza en cada cosecha · aquí no se edita</p>
<dl id="campos"></dl><h4 style="margin:18px 0 6px">Origen</h4><dl id="origen"></dl></section>
<div class="lado">
<section class="tarjeta enr"><h3>Enriquecimiento</h3>
<p class="sello" id="enr-sello">Añadido en el PaaS · la cosecha no lo toca · cada cambio queda en el notario</p>
<form id="form">
<label>Materias normalizadas <span class="dato">una por línea · «etiqueta» o «etiqueta | URI del vocabulario»</span>
<textarea name="materias" rows="3" placeholder="Protocolos notariales | http://vocab.getty.edu/aat/300027567"></textarea></label>
<div class="dos"><label>Fecha desde <input name="fechaDesde" placeholder="1561 o 1561-03-14"></label>
<label>Fecha hasta <input name="fechaHasta" placeholder="1561"></label></div>
<label>Lugares <span class="dato">uno por línea</span><textarea name="lugares" rows="2"></textarea></label>
<label>Legajo <span class="dato">signatura del legajo digitalizado</span><input name="legajo" placeholder="AV-PN-1561-014"></label>
<label>Nota <textarea name="nota" rows="3"></textarea></label>
<div class="botones"><button class="btn" type="submit">Guardar enriquecimiento</button>
<button class="btn sec" type="button" id="borrar" hidden>Quitar enriquecimiento</button></div></form></section>
<section class="tarjeta" id="legajo-caja" hidden><h3>Legajo e imágenes</h3><div id="legajo"></div></section>
<section class="tarjeta"><h3>En el Data Space</h3><div id="ofertas" class="dato">Cargando…</div></section>
<section class="tarjeta"><h3>Historial</h3><ul class="actas" id="actas"><li class="dato">Cargando…</li></ul></section>
</div></div>"""

SCRIPT_FICHA = r"""
const BASE = CFG.base, RID = CFG.rid;
const NOMBRES = {materias: 'materias', lugares: 'lugares', fechaDesde: 'fecha desde', fechaHasta: 'fecha hasta', legajo: 'legajo', nota: 'nota'};
const lineas = t => t.split('\n').map(x => x.trim()).filter(Boolean);
function pintarEnr(e, puede) {
  const f = $('#form');
  f.materias.value = (e?.materias || []).map(m => m.uri ? `${m.etiqueta} | ${m.uri}` : m.etiqueta).join('\n');
  f.lugares.value = (e?.lugares || []).join('\n');
  for (const k of ['fechaDesde', 'fechaHasta', 'legajo', 'nota']) f[k].value = e?.[k] || '';
  $('#borrar').hidden = !e || !puede;
  $('#enr-sello').textContent = e ? `Editado por ${e.editadoPor} el ${fecha(e.editadoEn)} · la cosecha no lo toca · cada cambio queda en el notario`
                                  : 'Añadido en el PaaS · la cosecha no lo toca · cada cambio queda en el notario';
  if (!puede) { [...f.elements].forEach(x => x.disabled = true); f.querySelector('.botones').hidden = true;
                $('#enr-sello').textContent += ' · solo lectura para tu rol'; }
}
async function cargar() {
  let d;
  try { d = await api(`${BASE}/api/fichas/${encodeURIComponent(RID)}`); }
  catch (e) { $('#titulo').textContent = 'No se pudo abrir'; $('#campos').innerHTML = `<p class="aviso">${esc(e.message)}</p>`; return; }
  const t = d.campos.find(c => c.campo === 'titulo');
  $('#titulo').textContent = t ? t.valores[0] : '(sin título)';
  $('#campos').innerHTML = d.campos.filter(c => c.campo !== 'titulo').map(c =>
    `<dt>${esc(c.etiqueta)}</dt><dd>${c.valores.map(esc).join('<br>')}</dd>`).join('') || '<dd class="dato">Sin más campos</dd>';
  const o = d.origen;
  $('#origen').innerHTML = [['Repositorio', o.endpoint], ['Identificador OAI', o.identificadorOai],
    ['Cosechado', o.cosechadoEn && fecha(o.cosechadoEn)], ['Modificado en origen', o.modificadoEnOrigen]]
    .filter(x => x[1]).map(x => `<dt>${x[0]}</dt><dd class="mono" style="word-break:break-all">${esc(x[1])}</dd>`).join('');
  pintarEnr(d.enriquecimiento, d.puedeEnriquecer);
  if (d.legajo) {
    $('#legajo-caja').hidden = false;
    const l = d.legajo;
    $('#legajo').innerHTML = l.existe
      ? `<p><strong class="mono">${esc(l.signatura)}</strong>${l.ark ? ` · <span class="mono">${esc(l.ark)}</span>` : ''}</p>
         ${l.visor ? `<p><a class="btn sec" href="${esc(l.visor)}" target="_blank" rel="noopener">Ver en el visor IIIF</a></p>` : '<p class="dato">Sin imágenes todavía.</p>'}`
      : `<p class="dato">No hay ningún legajo <span class="mono">${esc(l.signatura)}</span> en tu institución.</p>`;
  } else $('#legajo-caja').hidden = true;
  $('#ofertas').innerHTML = d.ofertas === null ? 'La embajada no responde.'
    : d.ofertas.length ? d.ofertas.map(x => `<p style="margin:0 0 6px">«${esc(x.titulo)}» <span class="dato">· ${esc(x.estado)} · ${esc((x.condicionesTexto || []).join(', '))}</span></p>`).join('')
    : 'No está en ninguna oferta de tu institución.';
  $('#actas').innerHTML = d.actas === null ? '<li class="dato">El notario no responde.</li>'
    : d.actas.length ? d.actas.map(a => `<li><span class="dato">${fecha(a.tiempo)}</span> · ${esc(a.detalle || a.tipo)}</li>`).join('')
    : '<li class="dato">Sin actas todavía.</li>';
}
$('#form').onsubmit = async ev => {
  ev.preventDefault();
  const f = ev.target;
  const cuerpo = {materias: lineas(f.materias.value), lugares: lineas(f.lugares.value), fechaDesde: f.fechaDesde.value,
                  fechaHasta: f.fechaHasta.value, legajo: f.legajo.value, nota: f.nota.value};
  try {
    const r = await api(`${BASE}/api/fichas/${encodeURIComponent(RID)}/enriquecimiento`,
                        {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(cuerpo)});
    aviso(r.cambiados.length ? 'Guardado: ' + r.cambiados.map(c => NOMBRES[c] || c).join(', ') : 'Guardado (sin cambios)', true); cargar();
  } catch (e) { aviso(e.message); }
};
$('#borrar').onclick = async () => {
  if (!confirm('¿Quitar todo el enriquecimiento de este registro? Lo cosechado no cambia.')) return;
  try { await api(`${BASE}/api/fichas/${encodeURIComponent(RID)}/enriquecimiento`, {method: 'DELETE'}); aviso('Enriquecimiento quitado', true); cargar(); }
  catch (e) { aviso(e.message); }
};
cargar();
"""
