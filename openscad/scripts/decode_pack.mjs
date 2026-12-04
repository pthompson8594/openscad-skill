// Decode a markup-viewer model pack (format meshopt-1) into STL files, using the pack's own meshopt decoder.
// usage: node tools/decode_pack.mjs [PACK_DIR=.] [OUT_DIR=PACK_DIR/stl] [--frame N]   (frame 0 = ride height)
import fs from 'fs'; import path from 'path'; import zlib from 'zlib'; import { pathToFileURL } from 'url';
const args = process.argv.slice(2), fi = args.indexOf('--frame'), frame = fi >= 0 ? +args[fi + 1] : 0;
const pos = args.filter((a, i) => !a.startsWith('--') && i !== fi + 1 || fi < 0 && !a.startsWith('--'));
const pack = path.resolve(pos[0] || '.'), out = path.resolve(pos[1] || path.join(pack, 'stl'));
const { MeshoptDecoder: MD } = await import(pathToFileURL(path.join(pack, 'meshopt_decoder.mjs')).href); await MD.ready;
const man = JSON.parse(fs.readFileSync(path.join(pack, 'manifest.json'), 'utf8'));
const gz = f => zlib.gunzipSync(Buffer.from(JSON.parse(fs.readFileSync(path.join(pack, f), 'utf8')).gz, 'base64'));
let M = null, P = null;
if (man.poses){ P = JSON.parse(fs.readFileSync(path.join(pack, man.poses), 'utf8')); const b = gz(man.poses); M = new Float32Array(b.buffer, b.byteOffset, b.length / 4); }
fs.mkdirSync(out, { recursive: true });
for (const p of man.parts){
  const blob = gz(p.file), vb = blob.subarray(0, p.vb), ib = blob.subarray(p.vb);
  let Q, I;
  if (p.enc === 'q16'){ Q = new Uint16Array(blob.buffer.slice(blob.byteOffset, blob.byteOffset + p.vb)); I = new Uint32Array(blob.buffer.slice(blob.byteOffset + p.vb, blob.byteOffset + p.vb + p.ni * 4)); }
  else { Q = new Uint16Array(p.nv * 4); I = new Uint32Array(p.ni); MD.decodeVertexBuffer(new Uint8Array(Q.buffer), p.nv, 8, vb); MD.decodeIndexBuffer(new Uint8Array(I.buffer), p.ni, 4, ib); }
  const V = new Float64Array(p.nv * 3);
  for (let i = 0; i < p.nv; i++) for (let k = 0; k < 3; k++) V[i*3+k] = p.lo[k] + Q[i*4+k] * p.sc[k];
  const bodies = Array.isArray(p.bodies) ? p.bodies : (p.body >= 0 ? [p.body] : []);
  if (M && frame) for (const b of bodies){ const o = (frame * P.nb + b) * 12;
    for (let i = 0; i < p.nv; i++){ const x = V[i*3], y = V[i*3+1], z = V[i*3+2];
      for (let r = 0; r < 3; r++) V[i*3+r] = M[o+r*4]*x + M[o+r*4+1]*y + M[o+r*4+2]*z + M[o+r*4+3]; } }
  const nt = p.ni / 3, buf = Buffer.alloc(84 + nt * 50); buf.write((man.title + ' ' + man.rev + ' ' + p.id + ' mm').slice(0, 80), 0, 'ascii'); buf.writeUInt32LE(nt, 80);
  for (let t = 0; t < nt; t++){ const a = I[t*3]*3, b = I[t*3+1]*3, c = I[t*3+2]*3;
    const ux = V[b]-V[a], uy = V[b+1]-V[a+1], uz = V[b+2]-V[a+2], vx = V[c]-V[a], vy = V[c+1]-V[a+1], vz = V[c+2]-V[a+2];
    let nx = uy*vz-uz*vy, ny = uz*vx-ux*vz, nz = ux*vy-uy*vx; const l = Math.hypot(nx, ny, nz) || 1; nx /= l; ny /= l; nz /= l;
    let o = 84 + t * 50; for (const w of [nx, ny, nz, V[a], V[a+1], V[a+2], V[b], V[b+1], V[b+2], V[c], V[c+1], V[c+2]]){ buf.writeFloatLE(w, o); o += 4; } }
  fs.writeFileSync(path.join(out, p.id + '.stl'), buf); console.log(p.id.padEnd(28), String(nt).padStart(7), 'triangles');
}
const what = !P ? '' : Array.isArray(P.text) ? (P.text[frame] || '') : (P.info && P.info[frame] ? (P.info_labels || []).map((l, i) => l + ' ' + P.info[frame][i]).join(', ') : '');
console.log(`wrote ${man.parts.length} STLs to ${out} (frame ${frame}${what ? ': ' + what : ''})`);
