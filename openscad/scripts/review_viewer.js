{
let PARTS = [], REV = "";
const $ = id => document.getElementById(id);
const stage = $('stage'), hint = $('hint'), statusEl = $('status');
let marks = [], col = null, assets = null;

if (!window.THREE) hint.textContent = 'The 3D library could not load. Check your connection and reopen the page.';
else load().catch(e => { hint.textContent = 'Could not load the model: ' + (e && e.message || e); });

// ---------- loading: meshopt parts, cached on this device by content hash ----------
let MD = null;
const cache = (() => { let dbp = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => { try { const r = indexedDB.open('markup-parts', 1); r.onupgradeneeded = () => r.result.createObjectStore('b'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); } catch (e){ rej(e); } }));
  return { get: async k => { try { const d = await open(); return await new Promise(res => { const q = d.transaction('b').objectStore('b').get(k); q.onsuccess = () => res(q.result || null); q.onerror = () => res(null); }); } catch (e){ return null; } },
           put: async (k, v) => { try { const d = await open(); d.transaction('b', 'readwrite').objectStore('b').put(v, k); } catch (e){} },
           del: async k => { try { const d = await open(); d.transaction('b', 'readwrite').objectStore('b').delete(k); } catch (e){} } }; })();
let EMB = null;   // a pack inside the page (single-file viewer) instead of files beside it
try { const e = document.getElementById('pack'); if (e && e.textContent.trim()) EMB = JSON.parse(e.textContent); } catch (e){ EMB = null; }
async function getText(f){ if (EMB){ if (f === 'manifest.json') return JSON.stringify(EMB.manifest); if (f in EMB.files) return EMB.files[f]; if (f === 'meshopt_decoder.mjs' && EMB.decoder) return EMB.decoder; throw new Error(f + ' is not in this page'); }
  const r = await fetch(f); if (!r.ok) throw new Error(f + ' (' + r.status + ')'); return r.text(); }
async function fetchPart(p, skipCache){
  const hit = skipCache ? null : await cache.get(p.hash); if (hit) return {buf: hit, cached: true};
  const j = JSON.parse(await getText(p.file)); const s = atob(j.gz); const raw = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) raw[i] = s.charCodeAt(i);
  if (!window.DecompressionStream) throw new Error('this browser cannot unpack the model files - update it and try again');
  const buf = await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  return {buf, cached: false}; }
async function loadPart(p){   // download (or take from this device), decode, then cache; one retry; cached copies that fail are dropped
  for (let attempt = 0; attempt < 2; attempt++){
    let r = null;
    try { r = await fetchPart(p, attempt > 0); const g = decode(p, r.buf); if (!r.cached) cache.put(p.hash, r.buf); return {g, cached: r.cached}; }
    catch (e){ if (r && r.cached) cache.del(p.hash); if (attempt) throw e; } } }
// round faces smooth, real corners sharp: a vertex is split only where the faces round it turn by more than 32 degrees. Triangle
// order is kept, so picking, snapping and STL downloads see the same shape. Normals are stored in one byte per axis.
function shadeNormals(g){ const pos = g.attributes.position.array, ix = g.index.array, nt = ix.length/3, nv = pos.length/3, COS = Math.cos(32*Math.PI/180);
  const fn = new Float32Array(nt*3), fa = new Float32Array(nt);
  for (let t = 0; t < nt; t++){ const a = ix[3*t]*3, b = ix[3*t+1]*3, c = ix[3*t+2]*3, ux = pos[b]-pos[a], uy = pos[b+1]-pos[a+1], uz = pos[b+2]-pos[a+2], vx = pos[c]-pos[a], vy = pos[c+1]-pos[a+1], vz = pos[c+2]-pos[a+2];
    const x = uy*vz-uz*vy, y = uz*vx-ux*vz, z = ux*vy-uy*vx, l = Math.hypot(x, y, z); fa[t] = l; if (l){ fn[3*t] = x/l; fn[3*t+1] = y/l; fn[3*t+2] = z/l; } }
  const start = new Uint32Array(nv+1); for (let i = 0; i < ix.length; i++) start[ix[i]+1]++; for (let i = 0; i < nv; i++) start[i+1] += start[i];
  const at = start.slice(0, nv), inc = new Uint32Array(ix.length); for (let i = 0; i < ix.length; i++) inc[at[ix[i]]++] = i;
  const src = [], N = [], out = new Uint32Array(ix.length);
  for (let v = 0; v < nv; v++){ const cl = [], order = Array.from(inc.subarray(start[v], start[v+1])).sort((p, q) => fa[q/3|0] - fa[p/3|0]);   // biggest face first: it sets the direction
    for (const c of order){ const t = (c/3|0)*3; let k = cl.find(q => q.x*fn[t] + q.y*fn[t+1] + q.z*fn[t+2] > COS);
      if (!k){ k = {x: fn[t], y: fn[t+1], z: fn[t+2], sx: 0, sy: 0, sz: 0, i: src.length + cl.length}; cl.push(k); }
      const w = fa[t/3]; k.sx += fn[t]*w; k.sy += fn[t+1]*w; k.sz += fn[t+2]*w; out[c] = k.i; }
    for (const k of cl){ src.push(v); const l = Math.hypot(k.sx, k.sy, k.sz) || 1; N.push(k.sx/l*127, k.sy/l*127, k.sz/l*127, 0); } }
  const P = new Float32Array(src.length*3); src.forEach((v, i) => { P[3*i] = pos[3*v]; P[3*i+1] = pos[3*v+1]; P[3*i+2] = pos[3*v+2]; });
  g.setAttribute('position', new THREE.BufferAttribute(P, 3)); g.setIndex(new THREE.BufferAttribute(src.length < 65536 ? new Uint16Array(out) : out, 1));
  g.setAttribute('normal', new THREE.InterleavedBufferAttribute(new THREE.InterleavedBuffer(new Int8Array(N.map(Math.round)), 4), 3, 0, true)); }
function decode(p, buf){
  let Vq, I;
  if (!(p.nv > 0 && p.ni > 0 && p.ni % 3 === 0 && Array.isArray(p.lo) && Array.isArray(p.sc))) throw new Error('bad part entry');
  if (p.enc === 'q16'){ Vq = new Uint16Array(buf.slice(0, p.vb)); I = new Uint32Array(buf.slice(p.vb, p.vb + p.ni*4)); }
  else { const vb = new Uint8Array(buf, 0, p.vb), ib = new Uint8Array(buf, p.vb); Vq = new Uint16Array(p.nv*4); I = new Uint32Array(p.ni);
    MD.decodeVertexBuffer(new Uint8Array(Vq.buffer), p.nv, 8, vb); MD.decodeIndexBuffer(new Uint8Array(I.buffer), p.ni, 4, ib); }
  const pos = new Float32Array(p.nv*3);
  for (let i = 0; i < p.nv; i++) for (let k = 0; k < 3; k++) pos[i*3+k] = p.lo[k] + Vq[i*4+k]*p.sc[k];
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setIndex(new THREE.BufferAttribute(p.nv < 65536 ? Uint16Array.from(I) : I, 1));
  shadeNormals(g); g.computeBoundingBox(); return g; }
let MAN = null, POSES = null, PREV = null, TITLE = 'Model', SLUG = 'model';
async function load(){
  await Promise.resolve();   // let the rest of this script set up first
  hint.textContent = 'Loading the parts list…';
  { const c = document.createElement('canvas'); if (!(c.getContext('webgl2') || c.getContext('webgl'))) throw new Error('this browser or device cannot show 3D (WebGL is off or unsupported). Try another browser, or a computer');
    if (!window.DecompressionStream) throw new Error('this browser is too old to unpack the model. Update it and try again'); }
  MD = window.MeshoptDecoder; if (!MD || !MD.supported) throw new Error('this browser cannot run the model decoder (WebAssembly)'); await MD.ready;
  MAN = JSON.parse(await getText('manifest.json')); REV = MAN.rev || ''; PARTS = (MAN.parts || []).filter(p => p && typeof p.id === 'string');
  TITLE = String(MAN.title || 'Model'); SLUG = TITLE.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'model';
  document.title = TITLE + ' - markup'; $('ttl').textContent = TITLE;
  $('sub').textContent = (REV ? 'Revision ' + REV + '. ' : '') + 'Units ' + (MAN.units || 'mm') + (MAN.axes ? ', ' + MAN.axes : '') + '. ' + (MAN.note || 'Pin notes, measure, suggest moves: Claude reads every mark.');
  if (MAN.poses){ try { const pj = JSON.parse(await getText(MAN.poses)); const raw = Uint8Array.from(atob(pj.gz), c => c.charCodeAt(0));
    const b = await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer(); POSES = Object.assign(pj, {M: new Float32Array(b)}); delete POSES.gz; POSES.tracks = [];
    for (const L of Array.isArray(pj.links) ? pj.links : []){ const zb = Uint8Array.from(atob(L.gz), c => c.charCodeAt(0)), q = new Int32Array(await new Response(new Blob([zb]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()), P = new Float32Array(q.length), n = (L.n + 1)*2;
      for (let i = 0; i < q.length; i++){ const r = i % n; if (r > 1) q[i] += q[i-2]; P[i] = q[i]/50; }
      POSES.tracks.push({n: L.n, axes: L.axes, grid: L.grid, plane: L.plane, P}); } }
    catch (e){ POSES = null; poseNote = ' (The pose file could not be read, so poses are off.)'; } }
  if (MAN.previous && Array.isArray(MAN.previous.parts)) PREV = MAN.previous;
  let done = 0, fromDevice = 0, got = 0; const queue = [...PARTS], failed = [];
  const size = b => b < 1e5 ? Math.round(b/1e3) + ' kB' : (b/1e6).toFixed(1) + ' MB';
  async function worker(){ while (queue.length){ const p = queue.shift();
    try { const r = await loadPart(p); p.geo = r.g; if (r.cached) fromDevice++; else got += p.bytes || 0; }
    catch (e){ failed.push(p); }
    done++; hint.textContent = 'Loading parts: ' + done + ' of ' + PARTS.length + ' (' + fromDevice + ' from this device, ' + size(got) + ' downloaded)' + (failed.length ? ', ' + failed.length + ' failed' : ''); } }
  await Promise.all([worker(), worker(), worker(), worker(), worker(), worker()]);
  PARTS = PARTS.filter(p => p.geo);
  if (!PARTS.length) throw new Error('none of the ' + failed.length + ' parts could be loaded. Check the connection and reload');
  loadNote = (fromDevice === done - failed.length ? ' Loaded from this device, nothing downloaded.' : ' Downloaded ' + size(got) + (fromDevice ? ', ' + fromDevice + ' parts came from this device.' : '.'))
    + (failed.length ? ' ' + failed.length + ' part' + (failed.length > 1 ? 's' : '') + ' could not load and ' + (failed.length > 1 ? 'are' : 'is') + ' left out: ' + failed.slice(0, 4).map(p => p.label || p.id).join(', ') + (failed.length > 4 ? '…' : '') + '. Reload to try again.' : '') + poseNote;
  start(); }
let poseNote = '';
let loadNote = '';

function start(){
let dirty = true, camKey = '', ghosts = null, cmpOn = false;   // declared first: used from many places below
const GROUND = typeof MAN.ground === 'string' ? MAN.ground : (byIdPre('hw_ground') ? 'hw_ground' : '\u0000');
function byIdPre(id){ return PARTS.some(p => p.id === id); }
// ---------- scene: world = model coordinates, mm, Z up ----------
THREE.Object3D.DefaultUp.set(0, 0, 1);
const renderer = new THREE.WebGLRenderer({antialias: true, alpha: true, powerPreference: 'high-performance'});
renderer.outputEncoding = THREE.sRGBEncoding;
renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.localClippingEnabled = true;
stage.prepend(renderer.domElement); const cv = renderer.domElement;
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(40, 1, 1, 5000); camera.up.set(0, 0, 1);
// workshop light: soft sky and floor bounce, a key light over your left shoulder and a cool rim from behind; key and rim follow the view, so no side is ever dark
scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f98, 0.62));
const key = new THREE.DirectionalLight(0xfff6ea, 0.62), rim = new THREE.DirectionalLight(0xcfe0ff, 0.28);
key.position.set(-0.7, 0.9, 1); rim.position.set(0.9, 0.35, -0.9); camera.add(key, rim, key.target, rim.target); key.target.position.set(0, 0, 0); scene.add(camera);
const overlay = new THREE.Group(), temp = new THREE.Group(); scene.add(overlay, temp);
const startAs = p => ['ghost', 'outline', 'hidden'].includes(p.show) ? p.show : 'solid';   // windows start see-through
const meshes = [], byId = {}, DISP = {};
const clip = new THREE.Plane(new THREE.Vector3(1, 0, 0), 0);
const box = new THREE.Box3();
for (const p of PARTS){
  const g = p.geo;
  const mat = new THREE.MeshStandardMaterial({color: new THREE.Color(p.color).convertSRGBToLinear(), metalness: p.hw ? 0.25 : 0.05, roughness: p.hw ? 0.42 : 0.68, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
  const m = new THREE.Mesh(g, mat); m.userData = p; m.matrixAutoUpdate = false; scene.add(m); meshes.push(m); byId[p.id] = m;
  DISP[p.id] = startAs(p); if (p.id !== GROUND) box.union(g.boundingBox);
}
let planes = [];
function makeEdges(m, small){ if (m.userData.edges) return m.userData.edges;
  const eg = new THREE.EdgesGeometry(m.geometry, 30); m.userData.feat = eg.attributes.position.array;
  const e = new THREE.LineSegments(eg, new THREE.LineBasicMaterial({color: 0x11161c, transparent: true, opacity: 0.6, clippingPlanes: planes}));
  m.add(e); m.userData.edges = e; m.userData.smallEdges = !!small; return e; }
// outline edges on small parts, built a few at a time after the model shows
{ const todo = meshes.filter(m => m.userData.id !== GROUND && (m.userData.ni || 0)/3 < 60000);
  const step = () => { const t0 = performance.now(); while (todo.length && performance.now() - t0 < 12){ const m = todo.shift(); makeEdges(m, true); setDisp(m.userData.id, DISP[m.userData.id]); }
    dirty = true; if (todo.length) setTimeout(step, 30); };
  setTimeout(step, 200); }
const disposeAll = g => { while (g.children.length){ const o = g.children[0]; g.remove(o); if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); } };
const centre = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3()).length();
camera.near = size/2000; camera.far = size*20; camera.updateProjectionMatrix();
// floor grid just under the model, squares of a round size; it fades out, never picks, and hides when you look from below
const gstep = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find(v => size/v < 26) || 1000, gn = 24;
const grid = new THREE.GridHelper(gstep*gn, gn, 0x7d8a99, 0x7d8a99); grid.rotation.x = Math.PI/2; grid.material.transparent = true; grid.material.opacity = 0.28; grid.material.depthWrite = false;
grid.position.set(Math.round(centre.x/gstep)*gstep, Math.round(centre.y/gstep)*gstep, box.min.z - size*0.002); if (!byId[GROUND]) scene.add(grid);
const target = centre.clone();
let yaw = -2.3, pitch = 0.45, dist = size*1.15;
function fitDist(){ const fv = camera.fov*Math.PI/180, fh = 2*Math.atan(Math.tan(fv/2)*Math.max(camera.aspect, 0.2)); return size/2/Math.sin(Math.min(fv, fh)/2)*1.02; }
function setBg(){ renderer.setClearColor(0x000000, 0); dirty = true; }   // the stage's own CSS gradient shows through
setBg(); new MutationObserver(setBg).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', setBg);
function place(){ camera.position.set(target.x + dist*Math.cos(pitch)*Math.cos(yaw), target.y + dist*Math.cos(pitch)*Math.sin(yaw), target.z + dist*Math.sin(pitch)); camera.lookAt(target); camera.updateMatrixWorld(); grid.visible = camera.position.z > grid.position.z; }
function resize(){ const w = stage.clientWidth, h = stage.clientHeight; renderer.setSize(w, h, false); camera.aspect = w/Math.max(h, 1); camera.updateProjectionMatrix(); }
const ro = new ResizeObserver(resize); ro.observe(stage);
$('reset').onclick = () => { yaw = -2.3; pitch = 0.45; dist = fitDist(); target.copy(centre); dirty = true; };

// ---------- gizmo ----------
const proxy = new THREE.Object3D(); scene.add(proxy);
const tc = THREE.TransformControls ? new THREE.TransformControls(camera, cv) : null;
if (tc){ tc.setSpace('world'); tc.setSize(1.1); scene.add(tc); tc.addEventListener('change', () => { dirty = true; }); }
const snapOn = () => { if (!tc) return; const on = $('snap').checked; tc.setTranslationSnap(on ? 1 : null); tc.setRotationSnap(on ? THREE.MathUtils.degToRad(5) : null); };

// ---------- orbit controls ----------
const ptrs = new Map(); let down = null, pinch = null;
cv.addEventListener('contextmenu', e => e.preventDefault());
cv.addEventListener('pointerdown', e => { if (tc && (tc.dragging || tc.axis)) return;
  cv.setPointerCapture(e.pointerId); ptrs.set(e.pointerId, {x: e.clientX, y: e.clientY});
  if (ptrs.size === 1) down = {x: e.clientX, y: e.clientY, t: performance.now(), pan: e.button === 2 || e.shiftKey, moved: false};
  if (ptrs.size === 2){ const [a, b] = [...ptrs.values()]; pinch = {d: Math.hypot(a.x-b.x, a.y-b.y), mx: (a.x+b.x)/2, my: (a.y+b.y)/2}; down = null; } });
cv.addEventListener('pointermove', e => { if (!ptrs.has(e.pointerId)) return; const prev = ptrs.get(e.pointerId), cur = {x: e.clientX, y: e.clientY}; ptrs.set(e.pointerId, cur);
  if (ptrs.size === 2 && pinch){ const [a, b] = [...ptrs.values()]; const d = Math.hypot(a.x-b.x, a.y-b.y), mx = (a.x+b.x)/2, my = (a.y+b.y)/2;
    dist *= pinch.d/Math.max(d, 1); dist = Math.min(Math.max(dist, size*0.02), size*8); pan(mx-pinch.mx, my-pinch.my); pinch = {d, mx, my}; return; }
  if (!down) return; const dx = cur.x-prev.x, dy = cur.y-prev.y;
  if (Math.hypot(cur.x-down.x, cur.y-down.y) > 6) down.moved = true;
  if (down.pan) pan(dx, dy); else { yaw -= dx*0.008; pitch = Math.min(1.5, Math.max(-1.5, pitch + dy*0.008)); } });
function up(e){ if (!ptrs.has(e.pointerId)) return; const wasTap = down && !down.moved && ptrs.size === 1 && performance.now()-down.t < 500;
  ptrs.delete(e.pointerId); if (ptrs.size < 2) pinch = null; if (wasTap) tap(e.clientX, e.clientY); if (!ptrs.size) down = null; }
cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', e => { ptrs.delete(e.pointerId); down = null; pinch = null; });
cv.addEventListener('wheel', e => { e.preventDefault(); dist *= Math.exp(e.deltaY*0.001); dist = Math.min(Math.max(dist, size*0.02), size*8); }, {passive: false});
function pan(dx, dy){ const k = dist*0.0016; const r = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0), u = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
  target.addScaledVector(r, -dx*k).addScaledVector(u, dy*k); }

// ---------- transforms: your moves + pull apart ----------
let showChanges = true, pending = null, pA = null, mode = 'view', explode = 0;
const label = id => (PARTS.find(p => p.id === id) || {label: id}).label;
const kids = (id, seen = new Set([id])) => PARTS.filter(p => p.attached_to === id && !seen.has(p.id)).flatMap(p => { seen.add(p.id); return [p.id, ...kids(p.id, seen)]; });
const D2R = THREE.MathUtils.degToRad, r2 = v => +(+v).toFixed(2);
function moveMatrix(delta, rot, pivot){ const pv = new THREE.Vector3(...(pivot || [0, 0, 0]));
  const R = new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(...(rot || [0, 0, 0]).map(D2R), 'XYZ'));
  return new THREE.Matrix4().makeTranslation(pv.x+delta[0], pv.y+delta[1], pv.z+delta[2]).multiply(R).multiply(new THREE.Matrix4().makeTranslation(-pv.x, -pv.y, -pv.z)); }
let frame = 0, playing = false, playLo = 0, playHi = 1;
// live axes: null = the frame on the pose slider; else one value per axis slider, and every body is worked out from them
const LIVE = POSES && Array.isArray(POSES.live) ? POSES.live.filter(a => a && Number.isInteger(a.b) && a.b >= 0 && a.b < POSES.nb && (a.kind === 't' || a.kind === 'r') && [0, 1, 2].includes(a.k) && Number.isFinite(a.lo) && Number.isFinite(a.hi)) : [];
let live = null;
const curPose = () => live ? {live: live.slice()} : frame;
const poseOf = m => !m.pose ? 0 : (Array.isArray(m.pose.live) && LIVE.length && m.pose.live.length === LIVE.length ? {live: m.pose.live} : (Number.isFinite(m.pose.frame) ? m.pose.frame : 0));
const samePose = m => { const a = poseOf(m); return typeof a === 'number' ? !live && a === Math.round(frame) : !!live && a.live.every((v, i) => Math.abs(v - live[i]) < 0.01); };
const atOf = a => Number.isFinite(a.at) ? a.at : 0;   // the machine's own number for the modelled position
const liveLabel = () => LIVE.map((a, i) => live && Math.abs(live[i]) > 0.005 ? a.label + ' ' + (atOf(a) ? '' : live[i] > 0 ? '+' : '') + r2(live[i] + atOf(a)) + (a.kind === 'r' ? '\u00b0' : ' mm') : '').filter(Boolean).join(', ') || 'rest';
const poseRec = () => !POSES ? undefined : live ? {frame: 0, live: live.map(r2), label: liveLabel()} : {frame: Math.round(frame), label: poseLabel(Math.round(frame))};
function liveBody(b, vals){ const M = new THREE.Matrix4(), tr = (x, y, z) => new THREE.Matrix4().makeTranslation(x, y, z);   // tilts about the pivot in OpenSCAD's order, as the frames do
  LIVE.forEach((a, i) => { if (a.b !== b || !vals[i]) return; const v = [0, 0, 0];
    if (a.kind === 't'){ v[a.k] = vals[i]; M.premultiply(tr(...v)); }
    else { const p = a.piv || [0, 0, 0]; v[a.k] = 1; M.premultiply(tr(-p[0], -p[1], -p[2])).premultiply(new THREE.Matrix4().makeRotationAxis(new THREE.Vector3(...v), D2R(vals[i]))).premultiply(tr(...p)); } });
  return M; }
// chains and hoses: a row of points over one or two axes; each part is the link between two neighbours and turns with them
const LINKS = POSES && Array.isArray(POSES.tracks) ? POSES.tracks : [];
let rowKey = [], rowVal = [], rowRest = [];
function linkRow(L, vals){ const n = L.n + 1, P = L.P, out = new Float64Array(n*2), cell = i => { const g = L.grid[i], v = Math.min(Math.max(vals[L.axes[i]] || 0, g[0]), g[g.length-1]); let a = 0; while (a < g.length - 2 && g[a+1] < v) a++; return [a, (v - g[a])/(g[a+1] - g[a])]; };
  const [i, t] = cell(0), two = L.axes.length === 2, [j, w] = two ? cell(1) : [0, 0], nj = two ? L.grid[1].length : 1, at = (a, b, q) => P[(a*nj + b)*n*2 + q];
  for (let q = 0; q < n*2; q++){ const lo = (1-t)*at(i, j, q) + t*at(i+1, j, q); out[q] = two ? (1-w)*lo + w*((1-t)*at(i, j+1, q) + t*at(i+1, j+1, q)) : lo; }
  return out; }
function linkMatrix(p, vals){ const [li, k] = p.link, L = LINKS[li], key = L.axes.map(a => vals[a] || 0).join();
  if (!rowRest[li]) rowRest[li] = linkRow(L, []); if (rowKey[li] !== key){ rowKey[li] = key; rowVal[li] = linkRow(L, vals); }
  const mid = r => [(r[2*k] + r[2*k+2])/2, (r[2*k+1] + r[2*k+3])/2, Math.atan2(r[2*k+3] - r[2*k+1], r[2*k+2] - r[2*k])], [u0, v0, a0] = mid(rowRest[li]), [u1, v1, a1] = mid(rowVal[li]);
  const c = Math.cos(a1-a0), s = Math.sin(a1-a0), du = u1 - (c*u0 - s*v0), dv = v1 - (s*u0 + c*v0), M = new THREE.Matrix4();
  return L.plane === 'yz' ? M.set(1,0,0,0, 0,c,-s,du, 0,s,c,dv, 0,0,0,1) : L.plane === 'xz' ? M.set(c,0,-s,du, 0,1,0,0, s,0,c,dv, 0,0,0,1) : M.set(c,-s,0,du, s,c,0,dv, 0,0,1,0, 0,0,0,1); }
const bodiesOf = p => (Array.isArray(p.bodies) ? p.bodies : (p.body >= 0 ? [p.body] : [])).filter(b => Number.isInteger(b) && b >= 0 && POSES && b < POSES.nb);
function poseMatrix(id){ return poseMatrixAt(id, curPose()); }
function poseMatrixAt(id, fr){ const p = byId[id] && byId[id].userData; const M = new THREE.Matrix4(); if (!POSES || !p) return M;
  let vals = typeof fr === 'object' ? fr.live : null;
  if (!vals && LIVE.length && Array.isArray(POSES.lv) && POSES.lv.length === POSES.nf){ const f0 = Math.max(0, Math.min(POSES.nf - 1, Math.floor(fr))), f1 = Math.min(POSES.nf - 1, f0 + 1), t = Math.max(0, Math.min(1, fr - f0)); vals = POSES.lv[f0].map((v, i) => v*(1-t) + POSES.lv[f1][i]*t); }
  if (vals){ if (Array.isArray(p.link) && LINKS[p.link[0]]) M.copy(linkMatrix(p, vals)); for (const b of bodiesOf(p)) M.premultiply(liveBody(b, vals)); return M; }
  const f0 = Math.max(0, Math.min(POSES.nf - 1, Math.floor(fr))), f1 = Math.min(POSES.nf - 1, f0 + 1), t = Math.max(0, Math.min(1, fr - f0)), A = POSES.M;
  for (const b of bodiesOf(p)){ const o0 = (f0*POSES.nb + b)*12, o1 = (f1*POSES.nb + b)*12, v = k => A[o0+k]*(1-t) + A[o1+k]*t;   // blend between whole frames
    M.premultiply(new THREE.Matrix4().set(v(0), v(1), v(2), v(3), v(4), v(5), v(6), v(7), v(8), v(9), v(10), v(11), 0, 0, 0, 1)); }
  return M; }
// a suggested move is stored in world coordinates at the pose it was made in (m.pose.frame); it is applied in the part's own
// frame, so the part keeps the same place on its moving body at every other pose
function bodyMove(id, m, fr){ const Mw = moveMatrix(m.delta, m.rot, m.pivot), P0 = poseMatrixAt(id, fr); return P0.clone().invert().multiply(Mw).multiply(P0); }
function partMatrix(id, withPending, inclMoves = showChanges){ const B = new THREE.Matrix4();
  if (inclMoves) for (const m of marks) if (m.type === 'move' && (m.parts || [m.part]).includes(id)) B.premultiply(bodyMove(id, m, poseOf(m)));
  if (withPending && pending && pending.type === 'move' && pending.parts.includes(id)) B.premultiply(bodyMove(id, pending, curPose()));
  return poseMatrix(id).multiply(B); }
function dispMatrix(id){ const ex = (byId[id] && byId[id].userData.ex) || [0, 0, 0];
  return new THREE.Matrix4().makeTranslation(ex[0]*explode, ex[1]*explode, ex[2]*explode).multiply(partMatrix(id, true)); }
function applyOffsets(){ for (const m of meshes){ m.matrix.copy(dispMatrix(m.userData.id)); m.matrixWorldNeedsUpdate = true; } scene.updateMatrixWorld(true); dirty = true; }
const V = a => new THREE.Vector3(...a);
const shownOf = (id, at) => V(at).applyMatrix4(partMatrix(id, false)).toArray().map(r2);
const dispOf = (id, at) => { if (id && !byId[id]) return null; return V(at).applyMatrix4(id ? dispMatrix(id) : new THREE.Matrix4()).toArray(); };
$('changes').onclick = () => { showChanges = !showChanges; $('changes').setAttribute('aria-pressed', String(showChanges)); $('changes').textContent = 'Suggested moves: ' + (showChanges ? 'shown' : 'hidden'); refresh(); };

// ---------- display modes (old viewer: show / see-through / outline / hide) ----------
const MODES = {solid: 'Solid', ghost: 'See-through', outline: 'Outline', hidden: 'Hidden'};
function setDisp(id, md){ const m = byId[id]; if (!m) return; DISP[id] = md; const mat = m.material; dirty = true;
  m.visible = md !== 'hidden' && !m.userData._vhide; mat.visible = md !== 'outline';
  mat.transparent = md === 'ghost'; mat.opacity = md === 'ghost' ? 0.16 : 1; mat.depthWrite = md !== 'ghost'; mat.needsUpdate = true;
  if (md === 'outline') makeEdges(m, false);
  const e = m.userData.edges;
  if (e){ e.visible = !m.userData._vhide && (md === 'outline' || (md !== 'hidden' && m.userData.smallEdges));
    e.material.color.set(md === 'outline' ? m.userData.color : 0x11161c); if (md === 'outline') e.material.color.convertSRGBToLinear(); e.material.opacity = md === 'outline' ? 0.9 : (md === 'ghost' ? 0.28 : 0.6); }
  if (m.userData._sel) m.userData._sel.value = md; }

// ---------- picking ----------
const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
function pick(x, y){ const r = cv.getBoundingClientRect(); ndc.set((x-r.left)/r.width*2-1, -(y-r.top)/r.height*2+1); ray.setFromCamera(ndc, camera);
  const ok = md => meshes.filter(m => m.visible && m.userData.id !== GROUND && md.includes(DISP[m.userData.id]));
  const kept = hs => planes.length ? hs.filter(o => clip.distanceToPoint(o.point) >= 0) : hs;
  let hits = kept(ray.intersectObjects(ok(['solid']), false)); if (!hits.length) hits = kept(ray.intersectObjects(ok(['ghost', 'outline']), false));
  const h = hits[0]; if (!h) return null;
  const near = hits.filter(o => o.object !== h.object && o.distance - h.distance < 0.6).map(o => o.object.userData.id);
  let wp = h.point.clone(), snapped = false, dia = null;
  const sm = $('snapmode').value;
  if (sm !== 'off' && (mode === 'measure' || mode === 'gap')){ const sn = snapPoint(h, x, y, r, sm); if (sn){ wp = sn.p; snapped = sn.kind; dia = sn.dia || null; } }
  const at = h.object.worldToLocal(wp.clone());
  return {mesh: h.object, part: h.object.userData.id, label: h.object.userData.label, at: at.toArray().map(r2), shown: shownOf(h.object.userData.id, at.toArray()), world: wp,
    normal: [h.face.normal.x, h.face.normal.y, h.face.normal.z].map(v => +v.toFixed(3)), touching: [...new Set(near)], snapped, dia}; }
// feature edges per part (built once, on first snap): corners, edges, round-edge centres
function featEdges(m){ if (!m.userData.feat){ const e = new THREE.EdgesGeometry(m.geometry, 30); m.userData.feat = e.attributes.position.array; e.dispose(); } return m.userData.feat; }
function snapPoint(h, x, y, r, sm){ const m = h.object, F = featEdges(m), MW = m.matrixWorld;
  const lp = m.worldToLocal(h.point.clone()); const wpp = camera.position.distanceTo(h.point)*2*Math.tan(camera.fov*Math.PI/360)/r.height;
  const reach = Math.max(wpp*30, 0.5), A = new THREE.Vector3(), B = new THREE.Vector3(), segs = [];
  const scr = v => { const s = v.clone().applyMatrix4(MW).project(camera); return [(s.x+1)/2*r.width + r.left, (1-s.y)/2*r.height + r.top]; };
  for (let i = 0; i < F.length; i += 6){ A.fromArray(F, i); B.fromArray(F, i+3); const L = new THREE.Line3(A, B), c = new THREE.Vector3(); L.closestPointToPoint(lp, true, c);
    if (c.distanceTo(lp) < reach) segs.push(i); }
  if (!segs.length) return null;
  let best = null;
  for (const i of segs){ A.fromArray(F, i); B.fromArray(F, i+3); const sa = scr(A), sb = scr(B);
    for (const [P, s] of [[A, sa], [B, sb]]){ const d = Math.hypot(s[0]-x, s[1]-y); if (d < 14 && (!best || best.kind !== 'corner' || d < best.d)) best = {kind: 'corner', d, p: P.clone().applyMatrix4(MW), i}; }
    const vx = sb[0]-sa[0], vy = sb[1]-sa[1], L2 = vx*vx + vy*vy || 1, t = Math.max(0, Math.min(1, ((x-sa[0])*vx + (y-sa[1])*vy)/L2)), d = Math.hypot(sa[0]+vx*t-x, sa[1]+vy*t-y);
    if (d < 12 && (!best || (best.kind === 'edge' && d < best.d))) best = {kind: 'edge', d, p: A.clone().lerp(B, t).applyMatrix4(MW), i}; }
  if (sm === 'edges') return best;
  // hole centre: walk the edge loop through the nearest segment, fit a circle
  let start = best ? best.i : segs[0]; const key = (k) => Math.round(F[k]*100) + ',' + Math.round(F[k+1]*100) + ',' + Math.round(F[k+2]*100);
  const byEnd = new Map(); for (let i = 0; i < F.length; i += 6) for (const k of [i, i+3]){ const kk = key(k); if (!byEnd.has(kk)) byEnd.set(kk, []); byEnd.get(kk).push(i); }
  const seen = new Set([start]), q = [start], pts = [];
  while (q.length && seen.size < 600){ const i = q.pop(); for (const k of [i, i+3]){ pts.push(new THREE.Vector3().fromArray(F, k)); for (const j of byEnd.get(key(k)) || []) if (!seen.has(j)){ seen.add(j); q.push(j); } } }
  if (pts.length < 12) return best;
  const p0 = pts[0], p1 = pts[Math.floor(pts.length/3)], p2 = pts[Math.floor(2*pts.length/3)];
  const a = p1.clone().sub(p0), b = p2.clone().sub(p0), n = a.clone().cross(b), n2 = n.lengthSq(); if (n2 < 1e-9) return best;
  const c = p0.clone().add(b.clone().cross(n).multiplyScalar(a.lengthSq()).add(n.clone().cross(a).multiplyScalar(b.lengthSq())).divideScalar(2*n2));
  const rad = c.distanceTo(p0); const nn = n.clone().normalize();
  if (!(rad > 0.3 && rad < 400) || pts.some(p => Math.abs(p.distanceTo(c) - rad) > rad*0.05 + 0.05 || Math.abs(p.clone().sub(c).dot(nn)) > rad*0.05 + 0.05)) return best;
  return {kind: 'centre', d: 0, p: c.applyMatrix4(MW), dia: +(2*rad).toFixed(2)}; }
const fmt = a => '(' + a.map(v => String(+(+v).toFixed(2))).join(', ') + ')';   // up to 2 decimals, no trailing zeros
const snapTxt = h => h.snapped === 'centre' ? ' (centre of Ø' + h.dia + ')' : h.snapped ? ' (' + h.snapped + ')' : '';

// ---------- gap: nearest point on any other part ----------
const _w = new THREE.Vector3(), _t = new THREE.Triangle(), _a = new THREE.Vector3(), _b = new THREE.Vector3(), _c = new THREE.Vector3(), _q = new THREE.Vector3();
function nearestOther(h){ const P = h.world; let best = {d: Infinity};
  const cands = meshes.filter(m => m !== h.mesh && m.visible && m.userData.id !== GROUND)
    .map(m => ({m, bd: m.geometry.boundingBox.clone().applyMatrix4(m.matrixWorld).distanceToPoint(P)})).sort((a, b) => a.bd - b.bd);
  for (const {m, bd} of cands){ if (bd >= best.d) break;
    const lp = P.clone().applyMatrix4(new THREE.Matrix4().copy(m.matrixWorld).invert());
    const pos = m.geometry.attributes.position.array, idx = m.geometry.index.array; let bd2 = best.d*best.d; const bp = new THREE.Vector3(); let found = false;
    for (let i = 0; i < idx.length; i += 3){ const ia = idx[i]*3, ib = idx[i+1]*3, ic = idx[i+2]*3;
      const dx = Math.max(Math.min(pos[ia], pos[ib], pos[ic]) - lp.x, 0, lp.x - Math.max(pos[ia], pos[ib], pos[ic]));
      const dy = Math.max(Math.min(pos[ia+1], pos[ib+1], pos[ic+1]) - lp.y, 0, lp.y - Math.max(pos[ia+1], pos[ib+1], pos[ic+1]));
      const dz = Math.max(Math.min(pos[ia+2], pos[ib+2], pos[ic+2]) - lp.z, 0, lp.z - Math.max(pos[ia+2], pos[ib+2], pos[ic+2]));
      if (dx*dx + dy*dy + dz*dz >= bd2) continue;
      _a.fromArray(pos, ia); _b.fromArray(pos, ib); _c.fromArray(pos, ic); _t.set(_a, _b, _c); _t.closestPointToPoint(lp, _q);
      const d2 = _q.distanceToSquared(lp); if (d2 < bd2){ if (planes.length && clip.distanceToPoint(_w.copy(_q).applyMatrix4(m.matrixWorld)) < 0) continue; bd2 = d2; bp.copy(_q); found = true; } }
    if (found) best = {d: Math.sqrt(bd2), mesh: m, local: bp.clone(), world: bp.clone().applyMatrix4(m.matrixWorld)}; }
  return best; }

// ---------- modes ----------
const HINTS = {view: 'Drag to turn, right-drag or Shift-drag to pan, scroll or pinch to zoom. Tap a part for options, double-tap to zoom to it.',
  pin: 'Pin note: tap the spot you want to talk about, then write the note in the panel.', measure: 'Measure: tap the first point.', gap: 'Gap: tap a spot to find the nearest other part.',
  move: 'Suggest move: tap the part you want to move or rotate.'};
function setMode(m){ endGizmo(); mode = m; if (m !== 'view' && playing){ playing = false; $('pplay').setAttribute('aria-pressed', 'false'); $('pplay').textContent = 'Play'; setFrame(Math.round(frame)); } for (const k of ['view', 'pin', 'measure', 'gap', 'move']) $('m-'+k).setAttribute('aria-pressed', String(k === m));
  closeSheet(); select(null); pA = null; pending = null; clearTemp(); hint.textContent = HINTS[m];
  if ((m === 'measure' || m === 'gap' || m === 'move') && explode){ $('ex').value = 0; explode = 0; applyOffsets(); drawMarks(); hint.textContent += ' (Pull apart reset to 0 so sizes are true.)'; }
  $('snapwrap').hidden = !(m === 'measure' || m === 'gap'); $('ex').disabled = m === 'measure' || m === 'gap' || m === 'move'; }
for (const k of ['view', 'pin', 'measure', 'gap', 'move']) $('m-'+k).onclick = () => setMode(k);
const tempLabels = [];
function clearTemp(){ pendAt = null; pendPin.hidden = true; disposeAll(temp); tempLabels.length = 0; applyOffsets(); }
function dot(at, color, g){ dirty = true; const s = new THREE.Mesh(new THREE.SphereGeometry(size*0.004, 12, 8), new THREE.MeshBasicMaterial({color, depthTest: false})); s.renderOrder = 6; s.position.copy(at.isVector3 ? at : V(at)); (g || temp).add(s); }
function line(a, b, color, g){ dirty = true; const geo = new THREE.BufferGeometry().setFromPoints([a.isVector3 ? a : V(a), b.isVector3 ? b : V(b)]); const l = new THREE.Line(geo, new THREE.LineBasicMaterial({color, depthTest: false})); l.renderOrder = 5; (g || temp).add(l); }

// ---------- selection bar (orbit mode) ----------
let sel = null, lastTap = {t: 0, id: null};
function select(id){ if (sel && byId[sel]) byId[sel].material.emissive.setHex(0x000000); sel = id; dirty = true;
  if (!id){ $('selbar').hidden = true; hint.hidden = false; return; }
  if (!byId[id]) return; hint.hidden = true;
  byId[id].material.emissive.setHex(0x3a3a20); $('sel-name').textContent = label(id); $('selbar').hidden = false; }
function zoomTo(id){ const m = byId[id]; if (!m) return; const bb = m.geometry.boundingBox.clone().applyMatrix4(m.matrixWorld);
  bb.getCenter(target); dist = Math.max(bb.getSize(new THREE.Vector3()).length()*1.8, size*0.06); }
$('s-zoom').onclick = () => sel && zoomTo(sel);
$('s-solid').onclick = () => sel && setDisp(sel, 'solid'); $('s-ghost').onclick = () => sel && setDisp(sel, 'ghost');
$('s-outline').onclick = () => sel && setDisp(sel, 'outline'); $('s-hide').onclick = () => { if (sel){ setDisp(sel, 'hidden'); select(null); } };
$('s-iso').onclick = () => { if (!sel) return; const keep = new Set([sel, ...kids(sel)]); for (const m of meshes){ const id = m.userData.id; if (id !== GROUND) setDisp(id, keep.has(id) ? 'solid' : 'hidden'); } zoomTo(sel); };
$('s-all').onclick = () => { for (const m of meshes) setDisp(m.userData.id, 'solid'); };
$('s-close').onclick = () => select(null);

// ---------- taps ----------
function tap(x, y){
  if (mode === 'view'){ const h = pick(x, y); const now = performance.now();
    if (!h){ select(null); return; }
    if (lastTap.id === h.part && now - lastTap.t < 400){ zoomTo(h.part); lastTap = {t: 0, id: null}; return; }
    lastTap = {t: now, id: h.part}; select(h.part); return; }
  if (mode !== 'measure' && mode !== 'gap' && !$('sheet').hidden){ hint.textContent = 'Save or cancel the open note first.'; return; }
  const dropped = (mode === 'measure' || mode === 'gap') && !$('sheet').hidden && pending;
  const h = pick(x, y); if (!h){ hint.textContent = 'Nothing there - tap on the model.'; return; }
  const poseNow = poseRec();
  if (mode === 'pin'){ clearTemp(); pendAt = h.world.clone ? h.world.clone() : V(h.world); fillPin(pendPin, YOU, '\u2026'); pendPin.hidden = false; pending = {type: 'pin', part: h.part, at: h.at, shown: h.shown, normal: h.normal, tags: [], withChanges: showChanges, pose: poseNow}; if (h.touching.length) pending.touching = h.touching;
    openSheet('Pin note on ' + h.label, 'At ' + fmt(h.shown) + ' mm'); onChips(h); tagChips(); }
  else if (mode === 'measure'){
    if (!pA){ clearTemp(); closeSheet(); pending = null; pA = h; dot(h.world, 0xd62f1f); hint.textContent = (dropped ? 'Started a new measurement (the unsaved one was dropped). ' : '') + 'Measure: first point on ' + h.label + ' ' + fmt(h.shown) + snapTxt(h) + '. Tap the second point.'; return; }
    dot(h.world, 0xd62f1f); line(pA.world, h.world, 0xd62f1f);
    const d = Math.hypot(...h.shown.map((v, i) => v - pA.shown[i]));
    pending = {type: 'measure', a: {part: pA.part, at: pA.at, shown: pA.shown, snap: pA.snapped || undefined, dia: pA.dia || undefined}, b: {part: h.part, at: h.at, shown: h.shown, snap: h.snapped || undefined, dia: h.dia || undefined}, measured: r2(d), withChanges: showChanges, pose: poseNow};
    tempLabels.push({at: pA.world.clone().add(h.world).multiplyScalar(0.5), text: d.toFixed(1) + ' mm'});
    openSheet('Measured ' + d.toFixed(2) + ' mm', pA.label + ' ' + fmt(pA.shown) + snapTxt(pA) + ' to ' + h.label + ' ' + fmt(h.shown) + snapTxt(h) + (showChanges && marks.some(m => m.type === 'move') ? ' (with your moves)' : ''));
    $('sh-target').hidden = false; pA = null; }
  else if (mode === 'gap'){ clearTemp(); closeSheet(); hint.textContent = 'Finding the nearest part…';
    setTimeout(() => { const n = nearestOther(h); if (!n.mesh){ hint.textContent = 'No other part found.'; return; }
      dot(h.world, 0xd62f1f); dot(n.world, 0xd62f1f); line(h.world, n.world, 0xd62f1f);
      tempLabels.push({at: h.world.clone().add(n.world).multiplyScalar(0.5), text: n.d.toFixed(1) + ' mm'});
      const bat = n.local.toArray().map(r2);
      pending = {type: 'gap', a: {part: h.part, at: h.at, shown: h.shown}, b: {part: n.mesh.userData.id, at: bat, shown: shownOf(n.mesh.userData.id, bat)}, measured: r2(n.d), withChanges: showChanges, pose: poseNow};
      openSheet('Gap ' + n.d.toFixed(1) + ' mm to ' + label(n.mesh.userData.id), 'From ' + h.label + ' ' + fmt(h.shown) + '. Nearest visible part; hide parts to ignore them.');
      $('sh-target').hidden = false; $('target').placeholder = 'min'; }, 20); }
  else if (mode === 'move') startGizmo(h);
}
function onChips(h){ const box = $('on-chips'); box.textContent = ''; if (!h.touching.length){ $('sh-on').hidden = true; return; }
  $('sh-on').hidden = false;
  for (const id of [h.part, ...h.touching]){ const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = label(id);
    b.setAttribute('aria-pressed', String(id === pending.part));
    b.onclick = () => { const m = byId[id]; pending.part = id; pending.at = m.worldToLocal(h.world.clone()).toArray().map(r2);
      $('sh-title').textContent = 'Pin note on ' + label(id); for (const c of box.children) c.setAttribute('aria-pressed', String(c === b)); };
    box.append(b); } }
const TAGS = ['Cut', 'Extend', 'Remove', 'Bigger', 'Smaller', 'Hole here', 'Weld here', 'Check clearance', 'Question'];
function tagChips(){ const box = $('sh-tags'); box.textContent = ''; box.hidden = false;
  for (const t of TAGS){ const b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = t; b.setAttribute('aria-pressed', 'false');
    b.onclick = () => { const on = pending.tags.includes(t); pending.tags = on ? pending.tags.filter(x => x !== t) : [...pending.tags, t]; b.setAttribute('aria-pressed', String(!on)); };
    box.append(b); } }

// ---------- move with the gizmo ----------
let base = null;
function startGizmo(h){ clearTemp(); const ks = kids(h.part);
  const bb = h.mesh.geometry.boundingBox.clone().applyMatrix4(partMatrix(h.part, false)); const c = bb.getCenter(new THREE.Vector3());
  pending = {type: 'move', part: h.part, parts: [h.part, ...ks], delta: [0, 0, 0], rot: [0, 0, 0], pivot: c.toArray().map(r2), pose: poseRec()};
  proxy.position.copy(c); proxy.rotation.set(0, 0, 0); proxy.updateMatrixWorld(); base = c.clone();
  if (tc){ tc.attach(proxy); setGizmo('translate'); snapOn(); }
  syncFields();
  openSheet('Move or rotate ' + h.label, tc ? 'Drag an arrow to slide it along X, Y or Z, or a ring to turn it. Or type exact values.' : 'Type how far to move or turn it.');
  $('sheet').classList.add('compact'); $('sh-move').hidden = false; $('carry').checked = true; $('sh-carry').hidden = !ks.length; $('carry-txt').textContent = 'Move attached parts too (' + ks.map(label).join(', ') + ')'; }
function endGizmo(){ if (tc) tc.detach(); base = null; }
function setGizmo(m){ if (tc) tc.setMode(m); $('g-move').setAttribute('aria-pressed', String(m === 'translate')); $('g-rot').setAttribute('aria-pressed', String(m === 'rotate')); }
$('g-move').onclick = () => setGizmo('translate'); $('g-rot').onclick = () => setGizmo('rotate'); $('snap').onchange = snapOn;
function syncFields(){ if (!pending || pending.type !== 'move') return;
  ['dx', 'dy', 'dz'].forEach((id, i) => $(id).value = +pending.delta[i].toFixed(2)); ['rx', 'ry', 'rz'].forEach((id, i) => $(id).value = +pending.rot[i].toFixed(1)); }
if (tc) tc.addEventListener('objectChange', () => { if (!pending || pending.type !== 'move' || !base) return;
  pending.delta = [proxy.position.x-base.x, proxy.position.y-base.y, proxy.position.z-base.z].map(r2);
  pending.rot = [proxy.rotation.x, proxy.rotation.y, proxy.rotation.z].map(v => +THREE.MathUtils.radToDeg(v).toFixed(1)); applyOffsets(); syncFields(); });
for (const id of ['dx', 'dy', 'dz', 'rx', 'ry', 'rz']) $(id).addEventListener('input', () => { if (!pending || pending.type !== 'move') return;
  pending.delta = ['dx', 'dy', 'dz'].map(k => +$(k).value || 0); pending.rot = ['rx', 'ry', 'rz'].map(k => +$(k).value || 0);
  if (base){ proxy.position.set(base.x+pending.delta[0], base.y+pending.delta[1], base.z+pending.delta[2]); proxy.rotation.set(...pending.rot.map(D2R)); proxy.updateMatrixWorld(); }
  applyOffsets(); });
$('carry').addEventListener('change', () => { if (!pending || pending.type !== 'move') return; pending.parts = $('carry').checked ? [pending.part, ...kids(pending.part)] : [pending.part]; applyOffsets(); });

// ---------- sheet: note, voice, photo ----------
let photoId = null;
function openSheet(title, what){ $('sh-title').textContent = title; $('sh-what').textContent = what;
  for (const id of ['sh-target', 'sh-move', 'sh-carry', 'sh-tags', 'sh-on']) $(id).hidden = true;
  $('target').value = ''; $('target').placeholder = ''; $('note').value = ''; photoId = null; $('photo').value = ''; $('photo-prev').hidden = true;
  $('sheet').classList.remove('compact'); $('sheet').hidden = false; if (innerWidth > 760) $('sheet').scrollIntoView({block: 'nearest'}); }
function closeSheet(){ $('sheet').hidden = true; $('sheet').classList.remove('compact'); }
$('cancel').onclick = () => { endGizmo(); pending = null; closeSheet(); clearTemp(); hint.textContent = HINTS[mode]; };
$('photo').addEventListener('change', async () => { const f = $('photo').files[0]; if (!f || !assets) return;
  $('sh-what').textContent = 'Uploading photo…';
  try { const r = await assets.upload(f); photoId = r.id; $('photo-prev').src = r.url; $('photo-prev').hidden = false; $('sh-what').textContent = 'Photo attached.'; }
  catch (e){ $('sh-what').textContent = 'Photo could not be uploaded (' + (e && e.code || 'error') + ').'; } });
$('sheet').addEventListener('submit', async e => { e.preventDefault(); if (!pending) return;
  const m = JSON.parse(JSON.stringify(pending));
  if ((m.type === 'measure' || m.type === 'gap') && $('target').value !== '') m.target = +$('target').value;
  if (m.type === 'move'){ if (!m.delta.some(v => v) && !m.rot.some(v => v)){ $('sh-what').textContent = 'Drag the gizmo or type a value first.'; return; } if (!m.rot.some(v => v)) delete m.rot; }
  if (m.tags && !m.tags.length) delete m.tags;
  if (photoId) m.photo = photoId;
  if (!m.pose && POSES) m.pose = poseRec();
  if (!m.pose) delete m.pose;
  m.text = $('note').value.trim(); m.author = 'you'; m.rev = REV; m.created = Date.now(); m.status = 'open';
  m.n = marks.reduce((a, b) => Math.max(a, b.n || 0), 0) + 1;   // shown number; two devices saving at once can share one
  m.view = {yaw: +yaw.toFixed(3), pitch: +pitch.toFixed(3), dist: +dist.toFixed(1), target: target.toArray().map(v => +v.toFixed(1)), up: 'z'};
  endGizmo(); closeSheet(); hint.textContent = 'Saved mark ' + m.n + '. ' + HINTS[mode];
  await saveMark(m); pending = null; clearTemp(); });

// ---------- marks: check what comes from the store ----------
const isV3 = v => Array.isArray(v) && v.length === 3 && v.every(x => typeof x === 'number' && Number.isFinite(x));
const str = v => typeof v === 'string' ? v : '';
const strs = v => Array.isArray(v) ? v.filter(x => typeof x === 'string') : [];
function cleanMark(raw, id){ const d = raw && typeof raw === 'object' ? raw : {}; const bad = why => ({id, n: Number.isInteger(d.n) ? d.n : null, type: 'bad', why, text: str(d.text), status: d.status === 'done' ? 'done' : 'open', created: +d.created || 0, author: d.author === 'claude' ? 'claude' : 'you', tags: [], replies: [], reply: ''});
  const m = {id, type: str(d.type), n: Number.isInteger(d.n) ? d.n : null, text: str(d.text), status: d.status === 'done' ? 'done' : 'open', author: d.author === 'claude' ? 'claude' : 'you',
    created: Number.isFinite(+d.created) ? +d.created : 0, rev: str(d.rev), tags: strs(d.tags), reply: str(d.reply),
    replies: Array.isArray(d.replies) ? d.replies.filter(r => r && typeof r === 'object' && typeof r.text === 'string').map(r => ({author: r.author === 'you' ? 'you' : 'claude', text: r.text, at: +r.at || 0})) : []};
  if (typeof d.photo === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(d.photo)) m.photo = d.photo;
  if (d.pose && typeof d.pose === 'object' && Number.isInteger(d.pose.frame) && d.pose.frame >= 0) { m.pose = {frame: d.pose.frame, label: str(d.pose.label)}; if (Array.isArray(d.pose.live) && d.pose.live.length <= 60 && d.pose.live.every(Number.isFinite)) m.pose.live = d.pose.live.slice(); }
  const vw = d.view; if (vw && typeof vw === 'object' && vw.up === 'z' && [vw.yaw, vw.pitch, vw.dist].every(Number.isFinite) && vw.dist > 0 && isV3(vw.target)) m.view = {yaw: vw.yaw, pitch: vw.pitch, dist: vw.dist, target: vw.target, up: 'z'};
  const end = e => e && typeof e === 'object' && typeof e.part === 'string' && isV3(e.at) ? {part: e.part, at: e.at, shown: isV3(e.shown) ? e.shown : null, dia: Number.isFinite(e.dia) ? e.dia : undefined, snap: str(e.snap) || undefined} : null;
  if (m.type === 'pin'){ if (typeof d.part !== 'string' || !isV3(d.at)) return bad('a note without a place'); m.part = d.part; m.at = d.at; if (isV3(d.shown)) m.shown = d.shown; m.touching = strs(d.touching); }
  else if (m.type === 'measure' || m.type === 'gap'){ m.a = end(d.a); m.b = end(d.b); if (!m.a || !m.b) return bad('a measurement without both ends'); m.measured = Number.isFinite(+d.measured) ? +d.measured : 0; if (Number.isFinite(d.target)) m.target = d.target; }
  else if (m.type === 'move'){ if (typeof d.part !== 'string') return bad('a move without a part'); m.part = d.part; m.parts = strs(d.parts).length ? strs(d.parts) : [d.part];
    m.delta = isV3(d.delta) ? d.delta : [0, 0, 0]; if (isV3(d.rot)) m.rot = d.rot; m.pivot = isV3(d.pivot) ? d.pivot : null;
    if (!m.pivot){ const mesh = byId[m.part]; if (mesh){ m.pivot = mesh.geometry.boundingBox.getCenter(new THREE.Vector3()).toArray(); } else m.pivot = [0, 0, 0]; } }
  else if (m.type === 'note'){ if (typeof d.part === 'string') m.part = d.part; if (isV3(d.at)) m.at = d.at; if (isV3(d.to)) m.to = d.to; if (Number.isFinite(d.radius) && d.radius > 0) m.radius = d.radius; if (typeof d.label === 'string') m.label = d.label; }
  else return bad('a kind of mark this page does not know (' + (m.type || 'none') + ')');
  return m; }
const missing = m => [m.part, m.a && m.a.part, m.b && m.b.part, ...(m.parts || [])].filter(p => typeof p === 'string' && !byId[p]);
const byOrder = (a, b) => (a.created - b.created) || ((a.n || 0) - (b.n || 0));

// ---------- marks in 3D ----------
const pinEls = new Map(), markLabels = [];
function anchor(m){ try { return anchorRaw(m); } catch (e){ return null; } }
function anchorRaw(m){ if (m.type === 'bad') return null;
  if ((m.type === 'measure' || m.type === 'gap') && m.a && m.b){ const a = dispOf(m.a.part, m.a.at), b = dispOf(m.b.part, m.b.at); return a && b ? a.map((v, i) => (v+b[i])/2) : null; }
  if (m.type === 'move' && m.pivot) return dispOf(null, m.pivot.map((v, i) => v + m.delta[i]));
  if (m.type === 'move'){ const mesh = byId[m.part]; if (!mesh) return null; const c = mesh.geometry.boundingBox.getCenter(new THREE.Vector3()); return dispOf(m.part, c.toArray()); }
  if (m.author === 'claude' && m.at) return m.part ? dispOf(m.part, m.at) : m.at;
  return m.at ? (m.part ? dispOf(m.part, m.at) : m.at) : null; }
// a pin is a speech bubble with the initial of who wrote it and the mark's number; the one being written shows straight away
const YOU = typeof MAN.you === 'string' && MAN.you.trim() ? [...MAN.you.trim()][0].toUpperCase() : '';
function fillPin(e, who, n){ e.replaceChildren(); if (who){ e.append(el('b', null, who), el('i', null, n)); e.classList.add('who'); } else e.textContent = n; }
const pendPin = document.createElement('div'); pendPin.className = 'pin new'; pendPin.hidden = true; stage.appendChild(pendPin);
let pendAt = null;
function drawMarks(){ for (const el of pinEls.values()) el.remove(); pinEls.clear();
  for (const m of marks){
    const el = document.createElement('button'); el.className = 'pin' + (m.author === 'claude' ? ' claude' : '') + (m.status === 'done' ? ' done' : ''); fillPin(el, m.author === 'claude' ? 'C' : YOU, m.n || '?');
    el.title = m.text || m.type; el.onclick = () => focusMark(m); stage.appendChild(el); pinEls.set(m.id, el); }
  drawLines(); }
function drawLines(){ disposeAll(overlay); markLabels.length = 0; dirty = true;
  for (const m of marks){ try {
    if ((m.type === 'measure' || m.type === 'gap') && m.a && m.b){ const a = dispOf(m.a.part, m.a.at), b = dispOf(m.b.part, m.b.at); if (a && b) line(a, b, 0xd62f1f, overlay); }
    if (m.type === 'move' && m.pivot && m.delta.some(v => v) && (!m.pose || samePose(m))) line(m.pivot, m.pivot.map((v, i) => v + m.delta[i]), 0x1f5fbf, overlay);
    if (m.author === 'claude'){
      if (Array.isArray(m.at) && +m.radius > 0){ const s = new THREE.Mesh(new THREE.SphereGeometry(+m.radius, 24, 16), new THREE.MeshBasicMaterial({color: 0x1f5fbf, transparent: true, opacity: 0.25, depthTest: false})); s.renderOrder = 4; s.position.set(...m.at); overlay.add(s); }
      if (Array.isArray(m.at) && Array.isArray(m.to)){ line(m.at, m.to, 0x1f5fbf, overlay); dot(m.at, 0x1f5fbf, overlay); dot(m.to, 0x1f5fbf, overlay);
        if (m.label) markLabels.push({at: m.at.map((v, i) => (v + m.to[i])/2), text: String(m.label), claude: true}); } }
  } catch (e){} } }
const v3 = new THREE.Vector3();
function project(at, el){ v3.set(...(at.isVector3 ? at.toArray() : at)); v3.project(camera);
  if (v3.z > 1 || v3.z < -1){ el.style.display = 'none'; return; } el.style.display = '';
  el.style.left = ((v3.x+1)/2*stage.clientWidth) + 'px'; el.style.top = ((1-v3.y)/2*stage.clientHeight) + 'px'; }
const labEls = [];
let lastT = performance.now();
function tick(){ requestAnimationFrame(tick); const now = performance.now(), dt = Math.min(0.1, (now - lastT)/1000); lastT = now;
  if (playing && POSES){ let f = frame + dt*24; if (f >= playHi - 1) f = playLo + (f - playLo) % Math.max(1, playHi - 1 - playLo); setFrame(f, true); }
  const k = yaw + ',' + pitch + ',' + dist + ',' + target.x + ',' + target.y + ',' + target.z + ',' + stage.clientWidth + ',' + stage.clientHeight;
  if (!dirty && k === camKey) return;   // nothing changed: no redraw (saves battery)
  dirty = false; camKey = k; place(); renderer.render(scene, camera);
  if (pendAt) project(pendAt, pendPin);
  for (const m of marks){ const el = pinEls.get(m.id), a = anchor(m); if (el && a) project(a, el); else if (el) el.style.display = 'none'; }
  const all = [...tempLabels, ...markLabels];
  while (labEls.length < all.length){ const d = document.createElement('div'); d.className = 'mlabel'; stage.appendChild(d); labEls.push(d); }
  labEls.forEach((d, i) => { if (i < all.length){ d.textContent = all[i].text; d.className = 'mlabel' + (all[i].claude ? ' claude' : ''); project(all[i].at, d); } else d.style.display = 'none'; }); }
function focusMark(m){ dirty = true; if (m.pose && POSES && typeof m.pose.frame === 'number' && !poseLocked()){ playing = false; $('pplay').setAttribute('aria-pressed', 'false'); $('pplay').textContent = 'Play'; { const q = poseOf(m); if (typeof q === 'object') setLive(q.live); else setFrame(q); } }
  if (m.view && m.view.up === 'z'){ yaw = m.view.yaw; pitch = m.view.pitch; dist = m.view.dist; target.set(...m.view.target); }
  else { const a = anchor(m); if (a){ target.set(...a); dist = Math.min(dist, size*0.35); } }
  const li = document.querySelector('[data-id="' + CSS.escape(m.id) + '"]'); if (li) li.scrollIntoView({block: 'nearest'}); }

// ---------- list ----------
function summary(m){ try { const s = summaryRaw(m); const miss = missing(m); return miss.length ? s + ' (not in this model now: ' + miss.join(', ') + ')' : s; } catch (e){ return 'This mark could not be shown.'; } }
function summaryRaw(m){
  if (m.type === 'bad') return 'Unreadable mark: ' + m.why + '.';
  if (m.type === 'pin') return label(m.part) + ' at ' + fmt(m.shown || m.at) + (m.touching && m.touching.length ? ' (touching ' + m.touching.map(label).join(', ') + ')' : '');
  if (m.type === 'measure') return label(m.a.part) + ' to ' + label(m.b.part) + ': ' + m.measured + ' mm' + (m.target != null ? ', should be ' + m.target + ' mm' : '');
  if (m.type === 'gap') return 'Gap ' + label(m.a.part) + ' to ' + label(m.b.part) + ': ' + m.measured + ' mm' + (m.target != null ? ', want at least ' + m.target + ' mm' : '');
  if (m.type === 'move'){ const s = (m.parts || [m.part]).map(label).join(' + '); const p = []; if (m.delta.some(v => v)) p.push('move ' + fmt(m.delta) + ' mm'); if (m.rot && m.rot.some(v => v)) p.push('turn ' + fmt(m.rot) + '°'); return s + ': ' + (p.join(', ') || 'no move given'); }
  if (m.type === 'note') return (m.label ? m.label + ' - ' : '') + (m.part ? 'on ' + label(m.part) : 'note from Claude');
  return m.part ? label(m.part) : ''; }
const withPose = (m, txt) => txt + (m.pose && (m.pose.frame || m.pose.live) ? ' - at ' + m.pose.label : '');
const KIND = {pin: 'Note', measure: 'Measure', gap: 'Gap', move: 'Move', note: 'Claude', bad: 'Unreadable'};
const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };
const drafts = new Map();   // reply text being typed, kept across list refreshes
function renderList(){ const ul = $('list'); ul.textContent = ''; $('empty').hidden = marks.length > 0;
  for (const m of marks){ try { renderItem(ul, m); } catch (e){ ul.append(el('li', null, 'Mark ' + (m.n || '?') + ' could not be shown.')); } } }
function renderItem(ul, m){ { const li = el('li', (m.author === 'claude' ? 'claude ' : '') + (m.status === 'done' ? 'done' : '')); li.dataset.id = m.id;
    const top = el('div', 'top'); top.append(el('span', 'num', m.n || '?'), el('span', 'kind', (KIND[m.type] || m.type) + (m.status === 'done' ? ' (resolved)' : ''))); li.append(top);
    if (Array.isArray(m.tags) && m.tags.length){ const tg = el('div', 'tags'); for (const t of m.tags) tg.append(el('span', 'tag', t)); li.append(tg); }
    li.append(el('div', 'meta', withPose(m, summary(m))));
    if (m.text) li.append(el('div', null, m.text));
    if (typeof m.photo === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(m.photo)){ const im = el('img'); im.alt = 'Photo on mark ' + m.n; im.src = '/_blob/' + m.photo; im.onerror = () => im.remove(); li.append(im); }
    if (m.reply) li.append(el('div', 'reply', 'Claude: ' + m.reply));
    for (const r of m.replies || []) li.append(el('div', 'reply' + (r.author === 'you' ? ' you' : ''), (r.author === 'you' ? 'You: ' : 'Claude: ') + r.text));
    const acts = el('div', 'acts');
    const bs = el('button', null, 'Show'); bs.onclick = () => focusMark(m);
    const bd = el('button', null, m.status === 'done' ? 'Reopen' : 'Resolve'); bd.onclick = () => updateMark(m, {status: m.status === 'done' ? 'open' : 'done'});
    const openReply = focus => { if (li.querySelector('textarea')) return; const ta = el('textarea'); ta.setAttribute('aria-label', 'Reply'); ta.value = drafts.get(m.id) || '';
      ta.oninput = () => drafts.set(m.id, ta.value); const ok = el('button', null, 'Send'); ok.className = 'send';
      ok.onclick = () => { const t = ta.value.trim(); if (!t) return; drafts.delete(m.id); updateMark(m, {replies: [...(m.replies || []), {author: 'you', text: t, at: Date.now()}]}); };
      li.append(ta, ok); if (focus) ta.focus(); };
    const br = el('button', null, 'Reply'); br.onclick = () => openReply(true);
    const bx = el('button', 'del', 'Delete'); let armed = null;
    bx.onclick = () => { if (!armed){ bx.textContent = 'Tap again to delete'; bx.classList.add('armed'); armed = setTimeout(() => { armed = null; bx.textContent = 'Delete'; bx.classList.remove('armed'); }, 4000); return; }
      clearTimeout(armed); drafts.delete(m.id); removeMark(m); };
    acts.append(bs, bd, br, bx); li.append(acts); ul.append(li);
    if (drafts.has(m.id)) openReply(false); } }
function refresh(){ applyOffsets(); drawMarks(); renderList(); updateGhosts(); }

// ---------- view: pull apart, cut, parts ----------
$('ex').oninput = () => { explode = +$('ex').value/100*2; applyOffsets(); drawMarks(); };
function cut(){ const a = $('ca').value; $('cs').disabled = !a; $('cf').disabled = !a;
  planes = a ? [clip] : []; dirty = true;
  if (a){ const k = 'XYZ'.indexOf(a), t = +$('cs').value/1000, lo = box.min.getComponent(k), hi = box.max.getComponent(k), v = lo + (hi-lo)*t;
    const flip = $('cf').getAttribute('aria-pressed') === 'true'; const n = new THREE.Vector3(); n.setComponent(k, flip ? 1 : -1); clip.set(n, flip ? -v : v);
    hint.textContent = 'Cut at ' + a.toLowerCase() + ' = ' + v.toFixed(0) + ' mm' + (flip ? ' (showing the far side)' : '') + '.'; }
  else hint.textContent = HINTS[mode];
  for (const m of meshes){ m.material.clippingPlanes = planes; m.material.needsUpdate = true; if (m.userData.edges){ m.userData.edges.material.clippingPlanes = planes; m.userData.edges.material.needsUpdate = true; } } }
$('ca').onchange = cut; $('cs').oninput = cut; $('cf').onclick = () => { $('cf').setAttribute('aria-pressed', String($('cf').getAttribute('aria-pressed') !== 'true')); cut(); };
$('v-reset').onclick = () => { $('ex').value = 0; explode = 0; $('ca').value = ''; cut(); for (const m of meshes) setDisp(m.userData.id, startAs(m.userData)); applyOffsets(); drawMarks(); $('reset').onclick(); hint.textContent = HINTS[mode]; };
const pl = $('plist'); $('pcount').textContent = PARTS.length;
const groups = {}; for (const m of meshes){ const p = m.userData; if (p.id === GROUND) continue; (groups[p.group || 'Parts'] = groups[p.group || 'Parts'] || []).push(m); }
for (const [gname, list] of Object.entries(groups)){
  const gh = el('div', 'prow ghead'); const gl = el('span', 'l', gname + ' (' + list.length + ')'); const gs = el('select'); gs.setAttribute('aria-label', 'Show all of ' + gname);
  const o0 = el('option', null, 'Set all…'); o0.value = ''; gs.append(o0);
  for (const [k, v] of Object.entries(MODES)){ const o = el('option', null, v); o.value = k; gs.append(o); }
  gs.onchange = () => { if (gs.value) for (const m of list) setDisp(m.userData.id, gs.value); gs.value = ''; };
  gh.append(el('span'), gl, el('span'), gs); pl.append(gh);
  for (const m of list){ const p = m.userData; const row = el('div', 'prow');
    const sw = el('span', 'sw'); sw.style.background = /^#[0-9a-f]{3,8}$/i.test(p.color) ? p.color : '#888';
    const tx = el('span', 'l', p.label); tx.title = 'Zoom to it'; tx.onclick = () => { zoomTo(p.id); select(p.id); };
    const sl = el('select'); sl.setAttribute('aria-label', 'Show ' + p.label);
    for (const [k, v] of Object.entries(MODES)){ const o = el('option', null, v); o.value = k; sl.append(o); }
    sl.onchange = () => setDisp(p.id, sl.value); p._sel = sl; const mt = el('span', 'mt', typeof p.mat === 'string' ? p.mat : ''); mt.title = mt.textContent; row.append(sw, tx, mt, sl); pl.append(row); } }
$('p-all').onclick = () => { for (const m of meshes) setDisp(m.userData.id, 'solid'); };
const FRAME = typeof MAN.frame === 'string' && byId[MAN.frame] ? MAN.frame : (byId.hw_frame ? 'hw_frame' : null);
$('p-hw').onclick = () => { for (const m of meshes) if (m.userData.hw && ![FRAME, GROUND].includes(m.userData.id)) setDisp(m.userData.id, 'hidden'); };
if (FRAME){ $('p-frame').textContent = label(FRAME) + ' see-through'; $('p-frame').onclick = () => setDisp(FRAME, DISP[FRAME] === 'ghost' ? 'solid' : 'ghost'); } else $('p-frame').hidden = true;
if (!meshes.some(m => m.userData.hw)) $('p-hw').hidden = true;

// ---------- storage ----------
async function saveMark(m){
  if (col){ try { await col.add(m); return; } catch (e){ statusEl.textContent = 'Could not save (' + (e && e.code || 'error') + '). Use Copy for Claude.'; statusEl.className = ''; } }
  m.id = 'local-' + m.created; marks.push(m); refresh(); }
async function updateMark(m, data){
  if (col && !String(m.id).startsWith('local-')){ try { await col.doc(m.id).update(data); return; } catch (e){ statusEl.textContent = 'Could not update (' + (e && e.code || 'error') + ').'; return; } }
  Object.assign(m, data); refresh(); }
async function removeMark(m){
  if (col && !String(m.id).startsWith('local-')){ try { await col.doc(m.id).delete(); return; } catch (e){ statusEl.textContent = 'Could not delete (' + (e && e.code || 'error') + ').'; return; } }
  marks = marks.filter(x => x !== m); refresh(); }
$('copy').onclick = async () => {
  const txt = '3D marks on ' + REV + ' (model mm, Z up):\n' + marks.map(m => '#' + m.n + ' ' + (KIND[m.type] || m.type) + (m.tags && m.tags.length ? ' [' + m.tags.join(', ') + ']' : '') + ': ' + summary(m) + (m.text ? ' - ' + m.text : '')).join('\n') + '\n\n' + JSON.stringify(marks);
  try { await navigator.clipboard.writeText(txt); $('copy').textContent = 'Copied'; setTimeout(() => $('copy').textContent = 'Copy for Claude', 1500); }
  catch (e){ const b = $('copybox'); b.hidden = false; b.value = txt; b.focus(); b.select(); } };

const use = n => { try { return window.claude ? Promise.resolve(claude.use(n)).catch(() => null) : Promise.resolve(null); } catch (e){ return Promise.resolve(null); } };
const timer = setTimeout(() => { if (!col) statusEl.textContent = 'Data store not reachable - marks stay on this screen. Use Copy for Claude.'; }, 10000);
use('db').then(d => {
  if (!d){ clearTimeout(timer); statusEl.textContent = 'Not connected to the data store - marks stay on this screen. Use Copy for Claude.'; return; }
  col = d.collection('marks');
  const t2 = setTimeout(() => { statusEl.textContent = 'Marks may be out of date - still waiting for the data store.'; }, 10000);
  col.onSnapshot(snap => {
    if (!snap.metadata.fromCache){ clearTimeout(t2); clearTimeout(timer); statusEl.textContent = 'Connected: marks save to this page, and Claude can read them.'; statusEl.className = 'ok'; }
    const locals = marks.filter(m => String(m.id).startsWith('local-'));
    marks = snap.docs.map(s => cleanMark(s.data(), s.id)).concat(locals).sort(byOrder); refresh(); maybeImport(); },
    err => { clearTimeout(t2); statusEl.textContent = 'Data store error (' + err.code + '). Use Copy for Claude.'; statusEl.className = ''; });
});
use('assets').then(a => { if (a){ assets = a; $('photo-l').hidden = false; } });
let importOffered = false;
async function maybeImport(){ if (importOffered || !col || marks.length) return; importOffered = true;
  let data = null; try { data = JSON.parse(await getText('marks.json')); } catch (e){ return; }
  const list = (Array.isArray(data) ? data : (data && Array.isArray(data.marks) ? data.marks : [])).filter(x => x && typeof x === 'object');
  if (!list.length) return;
  const b = $('importb'); b.hidden = false; b.textContent = 'Import ' + list.length + ' mark' + (list.length > 1 ? 's' : '') + ' from the pack';
  b.onclick = async () => { b.disabled = true; let ok = 0; for (const x of list){ const c = cleanMark(x, ''); if (c.type === 'bad') continue; const d = JSON.parse(JSON.stringify(x)); delete d.id; try { await col.add(d); ok++; } catch (e){} }
    b.textContent = 'Imported ' + ok + ' of ' + list.length; }; }

// ---------- variants ----------
const VARS = Array.isArray(MAN.variants) ? MAN.variants.map(String) : [];
let curVar = VARS.length > 1 ? VARS[0] : null;
function showVariant(v){ curVar = v; for (const m of meshes){ m.userData._vhide = curVar !== null && m.userData.variant !== curVar; setDisp(m.userData.id, DISP[m.userData.id]); } }
if (VARS.length > 1){ $('vbox').hidden = false; for (const v of VARS){ const o = el('option', null, v); o.value = v; $('vsel').append(o); } $('vsel').onchange = () => showVariant($('vsel').value); showVariant(curVar); }

// ---------- poses ----------
function readout(f){ if (!POSES) return ''; if (Array.isArray(POSES.text)) return String(POSES.text[f] || '');
  const I = (POSES.info || [])[f], L = POSES.info_labels || []; return I ? I.map((v, i) => (L[i] || 'value ' + (i+1)) + ' ' + v).join(' · ') : ''; }
function poseLabel(f){ if (!POSES) return 'rest'; const sq = POSES.seq.find(q => f >= q.start && f < q.start + q.n); return (sq ? sq.name + ' f' + f : 'frame ' + f) + (readout(f) ? ': ' + readout(f) : ''); }
const poseLocked = () => (pending && pending.type === 'move') || (mode !== 'view' && (pA || !$('sheet').hidden));
function setFrame(f, fromPlay){ if (!POSES) return; if (poseLocked()){ $('pfr').value = Math.round(frame); hint.textContent = 'Save or cancel the open mark before changing the pose.'; return; }
  live = null; showLive(); frame = Math.max(0, Math.min(POSES.nf - 1, f)); const fi = Math.round(frame); $('pfr').value = fi;
  $('pread').textContent = 'Frame ' + fi + ' of ' + (POSES.nf - 1) + (fi === 0 ? ' (rest)' : '') + (readout(fi) ? ': ' + readout(fi) : '');
  applyOffsets(); drawLines(); updateGhosts(); }
// ---------- one slider per axis of the travel table ----------
const liveRows = [];
function showLive(){ liveRows.forEach((r, i) => { const v = live ? live[i] : 0; r.s.value = v; r.n.value = r2(v + atOf(LIVE[i])); }); }
const PUSH = POSES && Array.isArray(POSES.push) ? POSES.push.filter(q => q && LIVE[q.a] && LIVE[q.b] && Number.isFinite(q.close)) : [];
// two groups on one rail: the one you drag shoves the other along, and stops only when that one is at its own limit
function shove(v, i){ const lim = k => { v[k] = Math.max(LIVE[k].lo, Math.min(LIVE[k].hi, v[k])); };
  for (const q of PUSH) if (q.sg*(v[q.a] - v[q.b]) > q.close){ if (i === q.b){ v[q.a] = v[q.b] + q.sg*q.close; lim(q.a); v[q.b] = v[q.a] - q.sg*q.close; } else { v[q.b] = v[q.a] - q.sg*q.close; lim(q.b); v[q.a] = v[q.b] + q.sg*q.close; } }
  return v; }
function setLive(vals){ if (poseLocked()){ showLive(); hint.textContent = 'Save or cancel the open mark before changing the pose.'; return; }
  if (playing){ playing = false; $('pplay').setAttribute('aria-pressed', 'false'); $('pplay').textContent = 'Play'; }
  live = LIVE.map((a, i) => Math.max(a.lo, Math.min(a.hi, +vals[i] || 0))); frame = 0; $('pfr').value = 0; if (live.every(v => !v)) live = null;
  showLive(); $('pread').textContent = live ? liveLabel() : 'At rest'; applyOffsets(); drawLines(); updateGhosts(); }
if (LIVE.length){ $('axbox').hidden = false;
  LIVE.forEach((a, i) => { const row = el('div', 'axrow'), u = a.kind === 'r' ? '\u00b0' : 'mm', s = el('input'), n = el('input'), lb = el('label', null, a.label);
    s.type = 'range'; s.min = a.lo; s.max = a.hi; s.step = 'any'; s.value = 0; s.id = 'ax' + i; lb.htmlFor = s.id; n.type = 'number'; n.step = 'any'; n.min = a.lo + atOf(a); n.max = a.hi + atOf(a); n.value = atOf(a); n.setAttribute('aria-label', a.label + ' in ' + u);
    const set = v => { const all = live ? live.slice() : LIVE.map(() => 0); all[i] = Math.max(a.lo, Math.min(a.hi, v)); setLive(shove(all, i)); };
    s.oninput = () => set(+s.value); n.onchange = () => set(+n.value - atOf(a)); s.ondblclick = () => set(0);
    const lim = el('div', 'lim'); lim.append(el('span', null, r2(a.lo + atOf(a))), el('span', null, r2(a.hi + atOf(a)))); row.append(lb, s, n, el('span', 'u', u), lim); $('axrows').append(row); liveRows.push({s, n}); });
  $('axrest').onclick = () => setLive(LIVE.map(() => 0)); }
if (POSES){ $('posebox').hidden = false; $('pfr').max = POSES.nf - 1;
  const all = el('option', null, 'All sequences'); all.value = -1; $('pseq').append(all);
  POSES.seq.forEach((q, i) => { const o = el('option', null, q.name); o.value = i; $('pseq').append(o); });
  const range = () => { const v = +$('pseq').value; if (v < 0){ playLo = 0; playHi = POSES.nf; } else { playLo = POSES.seq[v].start; playHi = playLo + POSES.seq[v].n; } };
  $('pseq').onchange = () => { range(); setFrame(playLo); }; range();
  $('pfr').oninput = () => setFrame(+$('pfr').value);
  $('pplay').onclick = () => { if (poseLocked()){ hint.textContent = 'Save or cancel the open mark before playing poses.'; return; } playing = !playing; $('pplay').setAttribute('aria-pressed', String(playing)); $('pplay').textContent = playing ? 'Pause' : 'Play'; if (!playing) setFrame(Math.round(frame)); };
  const quick = Array.isArray(POSES.quick) ? POSES.quick.filter(q => q && Number.isInteger(q.frame) && q.frame >= 0 && q.frame < POSES.nf).map(q => [String(q.label), q.frame]) : [['Rest', 0]];
  for (const [n, f] of quick){ const b = el('button', null, n); b.onclick = () => { playing = false; $('pplay').setAttribute('aria-pressed', 'false'); $('pplay').textContent = 'Play'; setFrame(f); }; $('pquick').append(b); }
  setFrame(0); }

// ---------- compare with the previous revision ----------
function updateGhosts(){ if (!ghosts) return; for (const gm of ghosts){ gm.visible = cmpOn; gm.matrix.copy(poseMatrix(gm.userData.id)); gm.matrixWorldNeedsUpdate = true; } dirty = true; }
if (PREV){ $('cmpbox').hidden = false; $('cmp').textContent = 'Compare with rev ' + PREV.rev; let loadingPrev = false;
  $('cmp').onclick = async () => { if (loadingPrev) return; cmpOn = !cmpOn; $('cmp').setAttribute('aria-pressed', String(cmpOn));
    if (cmpOn && !ghosts){ loadingPrev = true; ghosts = []; $('cmpmsg').textContent = 'Loading rev ' + PREV.rev + '…';
      for (const p of PREV.parts){ try { const r = await loadPart(p); const g = r.g;
        const gm = new THREE.Mesh(g, new THREE.MeshBasicMaterial({color: 0xff8a00, transparent: true, opacity: 0.35, depthWrite: false})); gm.matrixAutoUpdate = false; gm.userData = {id: p.id}; scene.add(gm); ghosts.push(gm); } catch (e){} }
      const now = new Map(PARTS.map(p => [p.id, p.hash])), prevIds = new Set(PREV.parts.map(p => p.id));
      const changed = PREV.parts.filter(p => now.has(p.id) && now.get(p.id) !== p.hash).map(p => label(p.id));
      const gone = PREV.parts.filter(p => !now.has(p.id)).map(p => p.label || p.id), added = Array.isArray(PREV.added) ? PREV.added.map(label) : [];
      $('cmpmsg').textContent = 'Orange = rev ' + PREV.rev + '. Changed: ' + (changed.length ? changed.join(', ') : 'none') + (gone.length ? '. Removed since: ' + gone.join(', ') : '') + (added.length ? '. New: ' + added.join(', ') : '') + '.';
      loadingPrev = false; }
    updateGhosts(); if (!cmpOn) $('cmpmsg').textContent = ''; }; }

// ---------- downloads ----------
let downloads = null, fflateP = null;
const dmsg = t => { $('d-msg').textContent = t; };
const safe = x => String(x).replace(/[^A-Za-z0-9_.-]+/g, '_').slice(0, 80);
function getZip(){ if (window.fflate) return Promise.resolve(window.fflate);
  return fflateP || (fflateP = new Promise((res, rej) => { const sc = document.createElement('script'); sc.src = 'https://cdn.jsdelivr.net/npm/fflate@0.8.2/umd/index.js'; sc.integrity = 'sha384-DT0Ls0mO7JmjTnT+oBuMhEJzYJO1zUqzuuMXNdnOmOQRIpN2BgSjvBV/j50NngIT'; sc.crossOrigin = 'anonymous';
    sc.onload = () => window.fflate ? res(window.fflate) : rej(new Error('zip library missing')); sc.onerror = () => rej(new Error('zip library could not load')); document.head.append(sc); })); }
function stlOf(m, moves){ const g = m.geometry, pos = g.attributes.position.array, idx = g.index.array, nt = idx.length/3;
  const M = partMatrix(m.userData.id, false, moves);
  const out = new ArrayBuffer(84 + nt*50), dv = new DataView(out), head = (TITLE + ' ' + REV + ' ' + m.userData.id + ' mm').slice(0, 80);
  for (let i = 0; i < head.length; i++) dv.setUint8(i, head.charCodeAt(i) & 0x7f); dv.setUint32(80, nt, true);
  const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), n = new THREE.Vector3(), e = new THREE.Vector3();
  for (let t = 0; t < nt; t++){ a.fromArray(pos, idx[t*3]*3).applyMatrix4(M); b.fromArray(pos, idx[t*3+1]*3).applyMatrix4(M); c.fromArray(pos, idx[t*3+2]*3).applyMatrix4(M);
    n.subVectors(b, a).cross(e.subVectors(c, a)).normalize(); let o = 84 + t*50;
    for (const v of [n, a, b, c]){ dv.setFloat32(o, v.x, true); dv.setFloat32(o+4, v.y, true); dv.setFloat32(o+8, v.z, true); o += 12; } }
  return new Uint8Array(out); }
async function saveFile(filename, data){ if (!downloads){ dmsg('Downloads are not available in this view.'); return; }
  try { await downloads.save({filename, data}); dmsg('Saved ' + filename + '.'); }
  catch (e){ dmsg(e && e.code === 'declined' ? 'Download cancelled.' : e && e.code === 'host_unavailable' ? 'This app cannot save files - open the page in a browser or on a computer.' : 'Could not download (' + (e && e.code || 'error') + ').'); } }
function readme(list, moves){ return TITLE + ', revision ' + REV + '\nUnits: mm' + (MAN.axes ? ', ' + MAN.axes : '') + '.\n' +
  'Pose: ' + (live ? liveLabel() : poseLabel(Math.round(frame))) + '\n' + (moves ? 'Your suggested moves from the markup page ARE applied.\n' : 'As designed: suggested moves are NOT applied.\n') +
  'Meshes are display copies: positions stored to about 0.03 mm. For machining use the STEP and DXF files from Claude, not these.\n\nParts:\n' + list.map(m => '- ' + safe(m.userData.id) + '.stl  ' + m.userData.label).join('\n') + '\n'; }
const zipAsync = (z, files, opts) => new Promise((res, rej) => z.zip(files, opts || {level: 1}, (err, out) => err ? rej(err) : res(out)));
const pause = () => new Promise(r => setTimeout(r, 0));
let zipping = false;
// one 3MF holding every part as its own named object, in place: slicers ask whether to keep them as one object
function threemf(list, moves, z){ const enc = [], x = t => String(t).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]);
  enc.push('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><metadata name="Title">' + x(TITLE + ' ' + REV) + '</metadata><resources>');
  list.forEach((m, i) => { const pos = m.geometry.attributes.position.array, idx = m.geometry.index.array, M = partMatrix(m.userData.id, false, moves), v = new THREE.Vector3(), seen = new Map(), to = new Uint32Array(pos.length/3), vs = [], ts = [];
    for (let k = 0; k < to.length; k++){ const key = pos[3*k] + ',' + pos[3*k+1] + ',' + pos[3*k+2]; let n = seen.get(key);   // corners split for shading are joined again
      if (n === undefined){ n = seen.size; seen.set(key, n); v.fromArray(pos, 3*k).applyMatrix4(M); vs.push('<vertex x="' + v.x.toFixed(4) + '" y="' + v.y.toFixed(4) + '" z="' + v.z.toFixed(4) + '"/>'); } to[k] = n; }
    for (let k = 0; k < idx.length; k += 3){ const p = to[idx[k]], q = to[idx[k+1]], r = to[idx[k+2]]; if (p !== q && q !== r && p !== r) ts.push('<triangle v1="' + p + '" v2="' + q + '" v3="' + r + '"/>'); }
    enc.push('<object id="' + (i+1) + '" type="model" name="' + x(m.userData.label) + '"><mesh><vertices>' + vs.join('') + '</vertices><triangles>' + ts.join('') + '</triangles></mesh></object>'); });
  enc.push('</resources><build>' + list.map((m, i) => '<item objectid="' + (i+1) + '"/>').join('') + '</build></model>');
  return {'[Content_Types].xml': z.strToU8('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'),
    '_rels/.rels': z.strToU8('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'),
    '3D/3dmodel.model': z.strToU8(enc.join(''))}; }
async function getParts(list, name, fmt){ if (zipping) return; if (!list.length){ dmsg('No parts to download there.'); return; } zipping = true;
  const moves = $('d-moves').checked, tail = (moves ? '_with-my-moves' : '') + '_' + safe(REV);
  try {
    if (fmt === 'stl' && list.length === 1){ await saveFile(name + tail + '.stl', new Blob([stlOf(list[0], moves)])); zipping = false; return; }
    const z = await getZip();
    if (fmt === '3mf'){ const nt = list.reduce((n, m) => n + m.geometry.index.count/3, 0);
      if (nt > 1500000) throw new Error('that is ' + (nt/1e6).toFixed(1) + ' million triangles, too many for one 3MF here - take the STL zip or fewer parts');
      dmsg('Writing ' + list.length + ' part' + (list.length > 1 ? 's' : '') + ' to one 3MF\u2026'); await pause();
      await saveFile(name + tail + '.3mf', new Blob([await zipAsync(z, threemf(list, moves, z), {level: 6})])); zipping = false; return; }
    const files = {'README.txt': z.strToU8(readme(list, moves))}; let k = 0;
    for (const m of list){ files[safe(m.userData.id) + '.stl'] = stlOf(m, moves); if (++k % 4 === 0){ dmsg('Preparing parts: ' + k + ' of ' + list.length); await pause(); } }
    dmsg('Zipping ' + list.length + ' parts\u2026'); await saveFile(name + tail + '.zip', new Blob([await zipAsync(z, files, {level: 1})])); }
  catch (e){ dmsg('Could not build the download: ' + (e && e.message || e)); }
  zipping = false; }
const allParts = meshes.filter(m => m.userData.id !== GROUND), matsOf = {};
for (const m of meshes) setDisp(m.userData.id, DISP[m.userData.id]);
for (const m of allParts) if (typeof m.userData.mat === 'string' && m.userData.mat && !m.userData.hw) (matsOf[m.userData.mat] = matsOf[m.userData.mat] || []).push(m);
const WHAT = [['sel', 'The part I tapped', () => sel && byId[sel] ? [byId[sel]] : []], ['vis', 'Everything I can see', () => allParts.filter(m => m.visible && DISP[m.userData.id] !== 'hidden')],
  ['made', 'All made parts (no bought ones)', () => allParts.filter(m => !m.userData.hw && !m.userData._vhide)], ...Object.keys(matsOf).sort((a, b) => matsOf[b].length - matsOf[a].length).map(k => ['mat-' + safe(k), 'Made of ' + k, () => matsOf[k].filter(m => !m.userData._vhide)])];
for (const [k, t, f] of WHAT){ const n = k === 'sel' || k === 'vis' ? '' : ' (' + f().length + ')'; const o = el('option', null, t + n); o.value = k; $('d-what').append(o); }
$('d-what').value = allParts.some(m => !m.userData.hw) ? 'made' : 'vis';
$('d-go').onclick = () => { const w = WHAT.find(q => q[0] === $('d-what').value), list = w[2](); if (w[0] === 'sel' && !list.length){ dmsg('Tap a part in Orbit mode first, then download it.'); return; }
  getParts(list, SLUG + '_' + (w[0] === 'sel' ? safe(sel) : w[0] === 'vis' ? 'visible-parts' : w[0] === 'made' ? 'made-parts' : w[0].slice(4)), $('d-fmt').value); };
$('s-dl').onclick = () => { if (sel && byId[sel]) getParts([byId[sel]], SLUG + '_' + safe(sel), $('d-fmt').value).then(() => { hint.textContent = $('d-msg').textContent; }); };
$('d-pack').onclick = async () => { dmsg('Collecting the model pack…');
  try { const z = await getZip(); const files = {}; const txt = getText;
    files['manifest.json'] = [z.strToU8(await txt('manifest.json')), {level: 6}];
    if (!EMB){ for (const f of ['index.html', 'meshopt_decoder.mjs', 'tools/decode_pack.mjs']) files[f] = [z.strToU8(await txt(f)), {level: 6}]; files['README.md'] = [z.strToU8(await txt('README_pack.md')), {level: 6}]; }
    else { files['meshopt_decoder.mjs'] = [z.strToU8(EMB.decoder || ''), {level: 6}]; for (const k of ['tools/decode_pack.mjs', 'README_pack.md']) if (EMB.files[k]) files[k === 'README_pack.md' ? 'README.md' : k] = [z.strToU8(EMB.files[k]), {level: 6}]; }
    const okPath = f => typeof f === 'string' && /^[A-Za-z0-9_.\/-]+$/.test(f) && !f.split('/').includes('..') && !f.startsWith('/');
    if (MAN.poses && okPath(MAN.poses)) files[MAN.poses] = [z.strToU8(await txt(MAN.poses)), {level: 0}];
    let k = 0; const q = [...(MAN.parts || []), ...(PREV ? PREV.parts : [])].filter(p => okPath(p.file)); const w = async () => { while (q.length){ const p = q.shift(); files[p.file] = [z.strToU8(await txt(p.file)), {level: 0}]; if (++k % 10 === 0) dmsg('Collecting the model pack… ' + k + ' files'); } };
    await Promise.all([w(), w(), w(), w(), w(), w()]); dmsg('Zipping…');
    files['marks.json'] = [z.strToU8(JSON.stringify({rev: REV, units: 'mm', marks}, null, 2)), {level: 6}];
    const zipped = await zipAsync(z, files, {level: 0}); await saveFile(SLUG + '_model-pack_' + safe(REV) + '.zip', new Blob([zipped])); }
  catch (e){ dmsg('Could not build the pack: ' + (e && e.message || e)); } };
$('d-marks').onclick = () => saveFile(SLUG + '_marks_' + safe(REV) + '.json', JSON.stringify({rev: REV, units: 'mm', marks}, null, 2));
const extras = Array.isArray(MAN.downloads) ? MAN.downloads : [];
for (const x of extras){ if (!/^[a-f0-9]{16,64}$/.test(String(x.asset))) continue; const bt = el('button', null, x.label);
  bt.onclick = async () => { dmsg('Fetching ' + x.label + '…'); try { const r = await fetch('/_blob/' + x.asset); if (!r.ok) throw new Error(r.status); await saveFile(safe(x.filename), await r.blob()); } catch (e){ dmsg('Could not fetch it (' + (e && e.message || e) + ').'); } };
  $('d-btns').append(bt); }
use('downloads').then(d => { downloads = d; if (!d){ dmsg('Downloads are not available in this view.'); for (const b of [...$('d-btns').querySelectorAll('button'), $('d-go'), $('s-dl')]) b.disabled = true; } });

hint.textContent = HINTS.view + loadNote + (tc ? '' : ' (Drag handles unavailable - typed values still work.)');
resize(); dist = fitDist(); refresh(); tick();
}
}
