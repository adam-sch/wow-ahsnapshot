/* rooms.js: original procedural pixel-art places and frames.
   Rooms.paint(name, canvas, {width, hour, seed, scale, live}) paints a whole room.
   Rooms.layers('hall') -> [{name, depth, paint(canvas, opts), animate(canvas, t)}], back to front.
   Rooms.animate(name, canvas, t, layer?) draws the moving parts (t in seconds) on a transparent overlay.
   Rooms.frame(name) -> {url, slice, width, css} for CSS border-image. */
(function () {
'use strict';
var P = ['#0b0a12', '#141526', '#1e2340', '#2d3757', '#43516f', '#64748f', '#92a2b4', '#c3d0d8', '#eef3ee',
  '#1b1216', '#33201f', '#4e2f26', '#6f462e', '#955f39', '#bb8549', '#dfb068', '#f5dc98',
  '#7a2a1c', '#ba4520', '#e97a24', '#ffb53d', '#fff2b8',
  '#451622', '#7c2230', '#b53a3a', '#143748', '#1f6070', '#46988f',
  '#152a2b', '#2b5140', '#5d7d4c', '#5a3560', '#a5506a', '#e88c6a', '#453c45', '#73655f', '#a5937f'];
var RGB = P.map(function (c) { var n = parseInt(c.slice(1), 16); return [n >> 16, n >> 8 & 255, n & 255]; });
// materials: [cool ramp, warm ramp], eight steps each, dark to light
var STONE = 1, WOOD = 2, IRON = 3, GOLD = 4, RED = 5, TEAL = 6, PAPER = 7, GREEN = 8, SNOW = 9, FLAT = 10, HIDE = 11;
var RAMP = []; 
RAMP[STONE] = [[0, 1, 2, 3, 4, 5, 6, 7], [0, 9, 10, 34, 35, 35, 36, 15]];
RAMP[WOOD] = [[0, 1, 9, 10, 11, 12, 13, 14], [0, 9, 10, 11, 12, 13, 14, 15]];
RAMP[IRON] = [[0, 1, 2, 3, 4, 5, 6, 8], [0, 1, 9, 34, 35, 36, 7, 16]];
RAMP[GOLD] = [[0, 9, 10, 11, 12, 13, 14, 16], [0, 10, 11, 13, 14, 15, 16, 21]];
RAMP[RED] = [[0, 1, 22, 22, 23, 23, 24, 33], [0, 9, 22, 23, 23, 24, 24, 33]];
RAMP[TEAL] = [[0, 1, 25, 25, 26, 26, 27, 6], [0, 9, 25, 25, 26, 26, 27, 15]];
RAMP[PAPER] = [[0, 1, 34, 35, 36, 6, 7, 8], [0, 10, 12, 13, 14, 15, 16, 21]];
RAMP[GREEN] = [[0, 1, 28, 28, 29, 29, 30, 6], [0, 9, 28, 29, 29, 30, 30, 15]];
RAMP[SNOW] = [[1, 2, 3, 4, 5, 6, 7, 8], [1, 3, 4, 32, 33, 15, 16, 8]];
RAMP[HIDE] = [[0, 9, 10, 34, 35, 35, 36, 6], [0, 9, 11, 12, 13, 14, 15, 16]];
var BAY = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map(function (v) { return (v + .5) / 16; });
function bay(x, y) { return BAY[(y & 3) * 4 + (x & 3)]; }
function h(a, b, c) { var n = (a | 0) * 374761393 + (b | 0) * 668265263 + (c | 0) * 1274126177 | 0; n = Math.imul(n ^ n >>> 13, 1274126177); n = Math.imul(n ^ n >>> 15, 1911520717); return ((n ^ n >>> 16) >>> 0) / 4294967296; }
function cl(v, a, b) { return v < a ? a : v > b ? b : v; }
var R = Math.round, F = Math.floor, A = Math.abs;
function mk(w, hh) { var c = document.createElement('canvas'); c.width = w; c.height = hh; return c; }

/* ---- buffer: each pixel is a material and a tone; light comes later ---- */
function Buf(w, hh) { this.w = w; this.h = hh; var n = w * hh; this.m = new Uint8Array(n); this.v = new Float32Array(n); this.id = new Uint16Array(n); this.o = 0; }
var B = Buf.prototype;
B.obj = function () { this.o++; return this; };
B.set = function (x, y, m, v) { x = F(x); y = F(y); if (x < 0 || y < 0 || x >= this.w || y >= this.h) return; var i = y * this.w + x; this.m[i] = m; this.v[i] = v; this.id[i] = this.o; };
B.mul = function (x, y, k) { x = F(x); y = F(y); if (x < 0 || y < 0 || x >= this.w || y >= this.h) return; var i = y * this.w + x; if (this.m[i] !== FLAT) this.v[i] *= k; };
B.rect = function (x, y, w, hh, m, v) { for (var j = 0; j < hh; j++) for (var i = 0; i < w; i++) this.set(x + i, y + j, m, v); return this; };
B.shade = function (x, y, w, hh, k) { for (var j = 0; j < hh; j++) for (var i = 0; i < w; i++) this.mul(x + i, y + j, k); return this; };
B.bev = function (x, y, w, hh, m, v, d) { d = d || .16; this.rect(x, y, w, hh, m, v); this.rect(x, y, w, 1, m, v + d); this.rect(x, y + 1, 1, hh - 1, m, v + d * .5); this.rect(x, y + hh - 1, w, 1, m, v - d * 1.4); this.rect(x + w - 1, y + 1, 1, hh - 1, m, v - d); return this; };
// wooden board with grain; along = 'h' or 'v'
B.board = function (x, y, w, hh, v, vert, m) {
  m = m || WOOD; this.bev(x, y, w, hh, m, v, .13); var L = vert ? hh : w, T = vert ? w : hh, s = x * 7 + y * 13;
  for (var t = 1; t < T - 1; t++) for (var k = 1; k < L - 1;) { var r = h(t, k, s), len = 3 + F(r * 14); if (h(k, t, s + 5) < .3) for (var q = 0; q < len && k + q < L - 1; q++) this.set(vert ? x + t : x + k + q, vert ? y + k + q : y + t, m, v - .09); k += len; }
  return this;
};
B.line = function (x0, y0, x1, y1, m, v, th) { var n = Math.max(A(x1 - x0), A(y1 - y0), 1), st = A(x1 - x0) > A(y1 - y0); th = th || 1; for (var i = 0; i <= n; i++) { var x = R(x0 + (x1 - x0) * i / n), y = R(y0 + (y1 - y0) * i / n); for (var t = 0; t < th; t++) this.set(st ? x : x + t, st ? y + t : y, m, v + (th > 1 ? (t === 0 ? .12 : t === th - 1 ? -.16 : 0) : 0)); } return this; };
B.ell = function (cx, cy, rx, ry, m, v, sh) { for (var y = -Math.ceil(ry); y <= ry; y++) for (var x = -Math.ceil(rx); x <= rx; x++) { var a = x / (rx + .4), b = y / (ry + .4), d = a * a + b * b; if (d <= 1) this.set(cx + x, cy + y, m, v + (sh ? -(a * .45 + b * .8) * sh - d * sh * .3 : 0)); } return this; };
B.ring = function (cx, cy, r, th, m, v, ky) { ky = ky || 1; for (var y = -r - 1; y <= r + 1; y++) for (var x = -r - 1; x <= r + 1; x++) { var d = Math.sqrt(x * x + y * y / (ky * ky)); if (d <= r + .3 && d > r - th + .3) this.set(cx + x, cy + y, m, v - (x * .35 + y * .7) / r * .22); } return this; };
B.poly = function (pts, m, v) { var y0 = 1e9, y1 = -1e9; pts.forEach(function (p) { y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]); }); for (var y = F(y0); y <= y1; y++) { var xs = [], yy = y + .5; for (var i = 0; i < pts.length; i++) { var a = pts[i], b = pts[(i + 1) % pts.length]; if (a[1] <= yy !== b[1] <= yy) xs.push(a[0] + (yy - a[1]) / (b[1] - a[1]) * (b[0] - a[0])); } xs.sort(function (p, q) { return p - q; }); for (i = 0; i + 1 < xs.length; i += 2) for (var x = R(xs[i]); x < R(xs[i + 1]); x++) this.set(x, y, m, typeof v === 'function' ? v(x, y) : v); } return this; };
B.art = function (x, y, rows, key) { for (var j = 0; j < rows.length; j++) for (var i = 0; i < rows[j].length; i++) { var k = key[rows[j][i]]; if (k) this.set(x + i, y + j, k[0], k[1]); } return this; };
// dark contour round everything painted (own buffers only)
B.outline = function () { var src = this.m.slice(), w = this.w, hh = this.h; for (var y = 0; y < hh; y++) for (var x = 0; x < w; x++) { var i = y * w + x; if (src[i]) continue; if (x && src[i - 1] || x < w - 1 && src[i + 1] || y && src[i - w] || y < hh - 1 && src[i + w]) { this.m[i] = WOOD; this.v[i] = .1; this.id[i] = this.o; } } return this; };
B.blit = function (s, x, y, k) { x = F(x); y = F(y); k = k || 1; this.obj(); var mx = 0; for (var j = 0; j < s.h; j++) for (var i = 0; i < s.w; i++) { var q = j * s.w + i; if (s.m[q] && x + i >= 0 && x + i < this.w && y + j >= 0 && y + j < this.h) { var p = (y + j) * this.w + x + i; this.m[p] = s.m[q]; this.v[p] = s.m[q] === FLAT ? s.v[q] : s.v[q] * k; this.id[p] = this.o + s.id[q]; mx = Math.max(mx, s.id[q]); } } this.o += mx; return this; };
// soft contact shadow under a thing
B.contact = function (cx, y, rx, ry, k) { for (var j = -ry; j <= ry; j++) for (var i = -rx; i <= rx; i++) { var d = i * i / (rx * rx) + j * j / (ry * ry); if (d < 1) this.mul(cx + i, y + j, (k || .45) + (1 - (k || .45)) * d * d); } return this; };
function spr(w, hh, f) { var b = new Buf(w, hh); f(b); return b; }

/* ---- light: warm and cool lamps, thrown shadows, rims, ordered dither onto ramps ---- */
// lights: {x, y, r, i, c (1 warm, 0 cool), ky (vertical squash)}; amb: cool base; fade: [y0, y1] to floor colour
function light(b, amb, lights, o) {
  o = o || {}; var w = b.w, hh = b.h, c = mk(w, hh), g = c.getContext('2d'), im = g.createImageData(w, hh), d = im.data, amp = o.amp === undefined ? .48 : o.amp;
  for (var y = 0; y < hh; y++) for (var x = 0; x < w; x++) {
    var i = y * w + x, m = b.m[i]; if (!m) continue; var idx, t = bay(x, y);
    if (m === FLAT) idx = b.v[i]; else {
      var cool = typeof amb === 'function' ? amb(x, y) : amb, warm = 0, vx = 0, vy = 0;
      for (var k = 0; k < lights.length; k++) { var l = lights[k], dx = l.x - x, dy = (l.y - y) * (l.ky || 1), q = 1 - Math.sqrt(dx * dx + dy * dy) / l.r; if (q <= 0) continue; if (l.box && !l.box(x, y)) continue; q = q * q * l.i; if (l.c) { warm += q; } else cool += q; var n = Math.sqrt(dx * dx + dy * dy) + 1; vx += dx / n * q; vy += dy / n * q; }
      var sum = cool + warm, L = b.v[i] * sum, id = b.id[i];
      if (id && !o.flatLight) { // rim on the lit edge, shade behind a nearer thing
        var sx = vx > .12 ? 1 : vx < -.12 ? -1 : 0, sy = vy > .12 ? 1 : vy < -.12 ? -1 : 0;
        if (sx || sy) { var X = x + sx, Y = y + sy; if (X >= 0 && X < w && Y >= 0 && Y < hh) { var j = Y * w + X; if (b.id[j] < id && b.m[j] !== FLAT) L *= 1.22; }
          for (var s = 1; s < 5; s++) { X = x + sx * s; Y = y + sy * s; if (X < 0 || Y < 0 || X >= w || Y >= hh) break; j = Y * w + X; if (b.id[j] > id && b.m[j]) { L *= .5 + s * .08; break; } } }
      }
      if (o.fade && y > o.fade[0]) L *= Math.max(0, 1 - (y - o.fade[0]) / (o.fade[1] - o.fade[0]));
      L = L > .8 ? .8 + (L - .8) * .45 : L;
      var rp = RAMP[m][warm / (sum + .001) + (t - .5) * .22 > .36 ? 1 : 0]; var f7 = L * 7; idx = rp[cl(R(f7 + (t - .5) * (f7 < 1.6 ? amp * .35 : amp)), 0, 7)];
    }
    var col = RGB[idx], p = i * 4; d[p] = col[0]; d[p + 1] = col[1]; d[p + 2] = col[2]; d[p + 3] = 255;
  }
  g.putImageData(im, 0, 0); return c;
}

/* ---- surfaces, sampled in room units; fu/fv = room units per screen pixel ---- */
var tm = STONE;
function mod(a, n) { return ((a % n) + n) % n; }
function texStone(bw, bh, v0) { return function (u, v, fu, fv) {
  tm = STONE; var row = F(v / bh), U = u + F(h(row, 3, 1) * bw), col = F(U / bw), W = bw; if (h(col >> 1, row, 9) < .3) { col = (col >> 1) * 2; W = bw * 2; }
  var lx = mod(U, W), ly = mod(v, bh), r = h(col, row, 4), val = v0 + (r - .5) * .17, soft = r > .72 ? .5 : 1;
  if (ly >= bh - Math.max(1, fv) || lx >= W - Math.max(1, fu)) return val - .24 * soft;
  if (ly < Math.max(1, fv)) return val + .08; if (lx < Math.max(1, fu)) return val + .04;
  if (h(F(u / 3), F(v / 2), 8) < .045) return val - .09; return val; }; }
function texPlank(pw, v0, horiz) { return function (a, b2, fa, fb) {
  tm = WOOD; var u = horiz ? b2 : a, v = horiz ? a : b2, fu = horiz ? fb : fa; var col = F(u / pw), lx = mod(u, pw), r = h(col, 2, 6), val = v0 + (r - .5) * .16;
  if (lx >= pw - Math.max(1, fu)) return val - .24; if (lx < Math.max(1, fu)) return val + .06;
  if (h(F(u), F((v + h(F(u), col, 2) * 60) / 17), 3) < .24) return val - .07;
  var end = mod(v + r * 90, 90); if (end < 1) return val - .2; return val; }; }
function texFlag(v0) { return function (u, z, fu, fz) {
  tm = STONE; var bh = 24, row = F(z / bh), bw = 26 + F(h(row, 1, 3) * 10), U = u + h(row, 5, 2) * bw, col = F(U / bw), lx = mod(U, bw), lz = mod(z, bh), r = h(col, row, 11), val = v0 + (r - .5) * .2;
  if (lz < Math.max(1, fz) || lx < Math.max(1, fu)) return val - .22; if (lx > bw - 1 - fu) return val + .06;
  if (h(F(u / 4), F(z / 5), 2) < .05) return val - .08; return val; }; }

/* one-point perspective shell: back wall at true size, side walls, floor and ceiling run towards us */
function shell(b, r) { // r: cx, hy, bw, ct, fl, D, wall, side, floor, ceil, hung:[{side, z, y, b}]
  for (var y = 0; y < b.h; y++) for (var x = 0; x < b.w; x++) {
    var dx = x + .5 - r.cx, dy = y + .5 - r.hy, sx = A(dx) / r.bw, sf = dy / (r.fl - r.hy), sc = -dy / (r.hy - r.ct), s = Math.max(1, sx, sf, sc), v, z = r.D * (1 - 1 / s);
    tm = STONE;
    if (s === 1) v = r.wall(dx, y, 1, 1);
    else {
      var fz = r.D / (s * s);
      if (s === sx) { var wy = r.hy + dy / s; v = r.side(z, wy, fz / r.bw, 1 / s); (r.hung || []).forEach(function (q) { if ((dx < 0 ? -1 : 1) !== q.side) return; var qx = F(z - q.z), qy = F(wy - q.y); if (qx >= 0 && qy >= 0 && qx < q.b.w && qy < q.b.h) { if (q.side < 0) qx = q.b.w - 1 - qx; var k = qy * q.b.w + qx; if (q.b.m[k]) { tm = q.b.m[k]; v = q.b.v[k]; } } }); v *= 1.02 - (s - 1) * .5; if (sx < 1.03) v *= .72; }
      else if (s === sf) { v = r.floor(dx / s, z, 1 / s, fz / (r.fl - r.hy)); if (sf < 1.05) v *= .7; }
      else { v = r.ceil(dx / s, z, 1 / s, fz / (r.hy - r.ct)) * .75; }
    }
    b.set(x, y, tm, v);
  }
  // corners and ceiling line sink into shade
  for (y = 0; y < b.h; y++) for (x = 0; x < b.w; x++) { dx = A(x + .5 - r.cx); dy = y + .5 - r.hy; if (dx < r.bw && y > r.ct && y < r.fl) { var e = Math.min(r.bw - dx, (y - r.ct) * 1.2, (r.fl - y) * 2 + 2); if (e < 12) b.mul(x, y, .66 + e * .028); } }
}
/* ---- things ---- */
function barrel(w, hh) { return spr(w, hh, function (b) {
  var cx = (w - 1) / 2; for (var y = 0; y < hh; y++) { var k = y / (hh - 1), hw = w / 2 * (.84 + .16 * Math.sin(k * Math.PI)) - .3; for (var x = 0; x < w; x++) { var a = (x - cx) / hw; if (A(a) > 1) continue; var v = .66 - a * .2 - a * a * .3, st = F((a + 1) * 3.2); if (F((((x + 1 - cx) / hw) + 1) * 3.2) !== st) v -= .13; else v += (h(st, w, 3) - .5) * .1; var hoop = y > hh * .16 && y < hh * .16 + 2.4 || y > hh * .74 && y < hh * .74 + 2.4; b.set(x, y, hoop ? IRON : WOOD, hoop ? .7 - a * .2 - a * a * .35 : v); } }
  b.ell(F(cx), 2, w / 2 - 3, 2, WOOD, .8); b.ell(F(cx), 2, w / 2 - 5, 1, WOOD, .56); b.outline(); }); }
function crate(w, hh) { return spr(w, hh, function (b) {
  for (var y = 1; y < hh - 1; y++) for (var x = 1; x < w - 1; x++) b.set(x, y, WOOD, (y % 5 === 0 ? .26 : .5) + (h(F(y / 5), w, 1) - .5) * .12);
  b.line(3, hh - 5, w - 5, 3, WOOD, .64, 3); b.board(1, 1, w - 2, 4, .68); b.board(1, hh - 5, w - 2, 4, .6); b.board(1, 1, 4, hh - 2, .66, 1); b.board(w - 5, 1, 4, hh - 2, .56, 1);
  [[2, 2], [w - 4, 2], [2, hh - 4], [w - 4, hh - 4]].forEach(function (p) { b.set(p[0] + 1, p[1], IRON, .9); }); b.outline(); }); }
function sack(w, hh) { return spr(w, hh, function (b) { b.ell(w >> 1, hh - F(hh * .4) - 1, w / 2 - 2, hh * .4, HIDE, .6, .3); b.rect((w >> 1) - 2, 2, 4, 4, HIDE, .6); b.line((w >> 1) - 4, 1, w >> 1, 4, HIDE, .7, 2); b.line((w >> 1) + 3, 1, w >> 1, 4, HIDE, .5, 2); b.rect((w >> 1) - 2, 5, 4, 1, RED, .7); b.line((w >> 1) - 3, hh - 4, (w >> 1) - 5, hh - 9, HIDE, .38); b.outline(); }); }
var JAR = [TEAL, RED, GREEN, GOLD, PAPER, HIDE];
function jar(b, x, y, k) { // y = shelf top line; returns width
  var m = JAR[F(h(k, 1, 2) * 6)], t = F(h(k, 2, 7) * 4), hh = 7 + F(h(k, 3, 3) * 4);
  if (t === 0) { b.ell(x + 3, y - 4, 3, 3, m, .62, .3); b.rect(x + 2, y - 9, 3, 2, HIDE, .6); b.set(x + 2, y - 5, PAPER, .95); return 9; }
  if (t === 1) { b.rect(x, y - hh, 6, hh, m, .52); b.rect(x + 1, y - hh, 1, hh - 1, m, .82); b.rect(x + 5, y - hh, 1, hh, m, .32); b.rect(x, y - hh - 2, 6, 2, WOOD, .66); b.rect(x + 1, y - hh + 3, 4, 2, PAPER, .72); return 8; }
  if (t === 2) { b.rect(x + 1, y - 6, 4, 6, m, .5); b.rect(x + 1, y - 6, 1, 6, m, .8); b.rect(x + 2, y - 10, 2, 4, m, .55); b.set(x + 2, y - 11, HIDE, .8); b.set(x + 3, y - 11, HIDE, .6); return 7; }
  b.ell(x + 4, y - 3, 4, 2.4, HIDE, .6, .3); b.rect(x + 1, y - 7, 7, 1, HIDE, .76); b.rect(x + 2, y - 6, 5, 1, HIDE, .4); return 10; }
function jars(b, x, y, w, k) { var X = x; while (X < x + w - 9) { if (h(k, X, 1) < .16) { X += 5; continue; } X += jar(b, X, y, k * 31 + X) + 1; } }
function books(b, x, y, w, hh, k) { var X = x, n = 0; while (X < x + w) { n++; var r = h(k, n, 1), bw = Math.min(2 + F(r * 3), x + w - X), bh = hh - F(h(k, n, 2) * 4.4), m = [RED, WOOD, TEAL, HIDE, GREEN, WOOD, RED][F(h(k, n, 3) * 7)], v = .5 + h(k, n, 4) * .2; if (h(k, n, 5) < .07) { X += 3; continue; }
    if (h(k, n, 6) < .045 && X + 9 < x + w) { for (var q = 0; q < 3; q++) b.bev(X + (q & 1), y - 3 - q * 3, 8, 3, [RED, HIDE, TEAL][q], .56); X += 10; continue; }
    b.rect(X, y - bh, bw, bh, m, v); b.rect(X, y - bh, 1, bh, m, v + .16); if (bw > 2) { b.rect(X + bw - 1, y - bh, 1, bh, m, v - .2); if (r > .4) { b.rect(X, y - bh + 2, bw, 1, GOLD, .66); b.rect(X, y - 3, bw, 1, GOLD, .56); } } else b.rect(X + bw - 1, y - bh, 1, bh, m, v - .2); X += bw; } }
function shelf(w, hh, rows, fill) { return spr(w, hh, function (b) { b.rect(0, 0, w, hh, WOOD, .22); for (var y = 0; y < hh; y++) for (var x = 5; x < w; x += 7) b.set(x, y, WOOD, .15);
  var rh = F((hh - 9) / rows); for (var r = 0; r < rows; r++) { var top = 6 + r * rh, bot = top + rh - 3; b.shade(3, top, w - 6, 3, .6); b.obj(); fill(b, 4, bot, w - 8, rh - 5, r); b.obj(); b.board(3, bot, w - 6, 3, .64); }
  b.obj(); b.board(0, 3, 4, hh - 3, .62, 1); b.board(w - 4, 3, 4, hh - 3, .52, 1); b.board(-1 + 1, 0, w, 5, .7); b.rect(1, 5, w - 2, 1, WOOD, .3); }); }
function banner(w, hh, m, sign) { return spr(w + 6, hh + 5, function (b) {
  for (var x = 0; x < w; x++) { var tail = hh - A(x - (w - 1) / 2) * .0 - (x < w / 2 ? (w / 2 - x) * -.0 : 0), cut = F((w / 2 - A(x - w / 2 + .5)) * .7), fold = Math.sin(x / w * 9.5 + .6) * .11; for (var y = 3; y < tail - cut; y++) { var v = .6 + fold * (.5 + y / hh) - (y < 8 ? .14 : 0), e = x < 2 || x >= w - 2 || y >= tail - cut - 2; b.set(x + 3, y, e ? GOLD : m, e ? .5 + fold : v); } }
  b.line(0, 2, w + 5, 2, WOOD, .7, 2); b.set(0, 1, GOLD, .9); b.set(w + 5, 1, GOLD, .9);
  var s = SIGN[sign], ox = 3 + ((w - s[0].length) >> 1), oy = F(hh * .34); for (y = 0; y < s.length; y++) for (x = 0; x < s[0].length; x++) if (s[y][x] !== ' ') { b.set(ox + x, oy + y, GOLD, s[y][x] === '#' ? .82 : .56); } }); }
var SIGN = {
  hammer: ['  #######- ', ' #########-', ' #########-', ' #########-', '  -------- ', '    ##-    ', '    ##-    ', '    ##-    ', '    ##-    ', '    ##-    ', '    ##-    ', '    ##-    ', '   ####-   ', '    --     '],
  tusk: ['#         #', '##       ##', '##-     -##', '###     ###', '-##-   -##-', ' ###   ### ', ' -##- -##- ', '  ### ###  ', '   -# #-   ', '  #-----#  ', ' ######### ', '  -------  '],
  coin: ['   #####   ', '  #-----#  ', ' #-     -# ', '#-   #   -#', '#-  ###  -#', '#- ## ## -#', '#-  ###  -#', '#-   #   -#', ' #-     -# ', '  #-----#  ', '   #####   ']
};
function sword(b, x, y, L, v) { b.rect(x, y, 1, L, IRON, v + .3); b.rect(x + 1, y, 1, L, IRON, v); b.set(x, y + L, IRON, v); b.rect(x - 2, y - 2, 6, 2, GOLD, .7); b.rect(x, y - 7, 2, 5, HIDE, .5); b.rect(x, y - 9, 2, 2, GOLD, .8); }
function axe(b, x, y, L) { b.rect(x, y, 2, L, WOOD, .7); b.rect(x + 1, y, 1, L, WOOD, .46); b.poly([[x + 2, y + 2], [x + 5, y], [x + 8, y - 1], [x + 9, y + 5], [x + 8, y + 11], [x + 5, y + 9], [x + 2, y + 8]], IRON, function (X) { return X > x + 6 ? .95 : .6; }); b.rect(x - 2, y + 3, 2, 4, IRON, .55); }
function spear(b, x, y, L) { b.rect(x, y + 6, 1, L - 6, WOOD, .7); b.poly([[x, y - 3], [x + 2.6, y + 4], [x + 1, y + 7], [x, y + 7], [x - 1.6, y + 4]], IRON, .85); b.rect(x - 1, y + 7, 3, 1, RED, .7); }
function shield(b, cx, cy, r, m) { b.ell(cx, cy, r, r, IRON, .7, .3); b.ell(cx, cy, r - 2, r - 2, m, .62, .25); b.rect(cx, cy - r + 2, 1, r * 2 - 3, m, .36); b.ell(cx, cy, 2.4, 2.4, GOLD, .7, .5); for (var a = 0; a < 8; a++) b.set(cx + R(Math.cos(a * .785 + .4) * (r - 1)), cy + R(Math.sin(a * .785 + .4) * (r - 1)), IRON, 1); }
function weaponRack(w, hh) { return spr(w, hh, function (b) { b.board(0, hh - 7, w, 6, .56); b.board(0, F(hh * .42), w, 4, .6); b.board(1, 8, 4, hh - 8, .62, 1); b.board(w - 5, 8, 4, hh - 8, .5, 1); b.obj(); spear(b, 9, 3, hh - 8); axe(b, 14, 10, hh - 16); if (w > 40) { sword(b, 29, 20, hh - 30, .6); spear(b, 36, 1, hh - 6); axe(b, w - 16, 14, hh - 20); } b.obj(); b.rect(3, F(hh * .42) + 1, w - 6, 1, WOOD, .7); b.outline(); }); }
function chest(w, hh, open) { return spr(w, hh, function (b) { var lid = F(hh * .42);
  if (open) { b.poly([[2, 0], [w - 2, 0], [w - 1, lid - 1], [1, lid - 1]], WOOD, .3); b.rect(2, 0, w - 4, 2, WOOD, .66); b.ell(w >> 1, lid + 1, w / 2 - 4, 4, GOLD, .7, .3); for (var i = 0; i < w; i++) if (h(i, w, 2) < .4) b.set(3 + h(i, 2, 2) * (w - 6), lid - 3 + h(i, 3, 3) * 4, GOLD, 1); }
  else for (var y = 0; y < lid; y++) { var ins = y < 1 ? 3 : y < 2 ? 2 : y < 4 ? 1 : 0; for (var x = ins; x < w - ins; x++) b.set(x, y, WOOD, .78 - y / lid * .3 - (y % 4 === 3 ? .12 : 0)); }
  b.rect(0, lid, w, hh - lid, WOOD, .52); for (y = lid + 4; y < hh; y += 5) b.rect(0, y, w, 1, WOOD, .34); b.obj();
  b.rect(0, lid, w, 2, IRON, .7); b.rect(0, hh - 2, w, 2, IRON, .5); [1, w - 4, F(w / 2) - 1].forEach(function (x, k) { if (k < 2 || !open) b.rect(x, open ? lid : 1, 3, hh - (open ? lid : 1), IRON, .62); b.set(x + 1, hh - 4, IRON, 1); }); b.bev(F(w / 2) - 3, lid - 1, 6, 6, GOLD, .7); b.rect(F(w / 2) - 1, lid + 1, 2, 3, WOOD, .1); b.outline(); }); }
function hearth(w, hh, H) { // stone chimney piece, opening w-24 wide
  return spr(w, H, function (b) { var top = H - hh, t = texStone(14, 8, .62), x, y; for (y = 0; y < top; y++) for (x = 7; x < w - 7; x++) b.set(x, y, STONE, t(x + 40, y, 1, 1) * (x > w - 10 ? .7 : 1)); b.obj();
    for (y = top; y < H; y++) for (x = 2; x < w - 2; x++) b.set(x, y, STONE, texStone(11, 7, .62)(x + 7, y, 1, 1)); 
    var ow = w - 24, cx = w >> 1, oy = top + 21, r = ow / 2; for (y = oy - 8; y < H; y++) for (x = 12; x < w - 12; x++) { var a = (x + .5 - cx) / r, arch = oy + 1 - Math.sqrt(Math.max(0, 1 - a * a)) * 9; if (y >= arch) { b.set(x, y, STONE, .2 + (y - arch < 2 ? -.12 : 0) + ((y % 7) === 0 ? -.07 : 0)); } else if (y >= arch - 4) b.set(x, y, STONE, ((x - cx + 60) % 6 === 0) ? .44 : .78); }
    b.obj(); b.board(0, top + 1, w, 5, .78); b.rect(2, top + 6, w - 4, 2, WOOD, .32); b.obj(); // mantel
    for (x = 0; x < ow - 6; x++) b.set(15 + x, H - 3, IRON, .5); b.rect(16, H - 8, 2, 7, IRON, .7); b.rect(w - 18, H - 8, 2, 7, IRON, .5); b.line(17, H - 6, w - 20, H - 5, WOOD, .66, 4); b.line(20, H - 9, w - 24, H - 8, WOOD, .54, 3); b.ell(18, H - 5, 1, 2, WOOD, .95); }); }
function candle(b, x, y, L) { b.rect(x, y - L, 3, L, PAPER, .8); b.rect(x + 2, y - L, 1, L, PAPER, .55); b.set(x, y - L + 2, PAPER, 1); b.set(x - 1, y - 1, PAPER, .8); b.rect(x - 2, y, 7, 1, GOLD, .7); b.rect(x - 1, y + 1, 5, 1, GOLD, .4); }
function scroll(b, x, y, L, k) { b.rect(x, y, L, 5, PAPER, .7); b.rect(x, y, L, 1, PAPER, .9); b.rect(x, y + 4, L, 1, PAPER, .42); b.rect(x + (L >> 1) - 1, y, 2, 5, k ? TEAL : RED, .66); b.ell(x, y + 2, 1.4, 2, PAPER, .5); b.ell(x + L, y + 2, 1.4, 2, PAPER, .85); b.set(x + L, y + 2, PAPER, .4); }
function dagger(b, x, y) { b.rect(x, y, 2, 2, GOLD, .9); b.rect(x, y + 2, 2, 4, RED, .7); b.rect(x + 1, y + 2, 1, 4, RED, .45); b.rect(x - 2, y + 6, 6, 1, GOLD, .8); b.rect(x, y + 7, 1, 6, IRON, 1); b.rect(x + 1, y + 7, 1, 5, IRON, .6); b.shade(x + 2, y + 8, 2, 5, .5); }
function anvil() { return spr(46, 44, function (b) { b.poly([[10, 24], [36, 24], [39, 44], [7, 44]], WOOD, function (x, y) { return .56 - (x - 23) * .012 + ((x * 7 + (y >> 3)) % 5 === 0 ? -.1 : 0); }); b.rect(8, 30, 30, 3, IRON, .55); b.rect(8, 30, 30, 1, IRON, .8); b.obj(); b.poly([[14, 25], [18, 20], [18, 15], [30, 15], [30, 20], [34, 25]], IRON, function (x) { return .5 - (x - 24) * .02; }); b.poly([[13, 7], [43, 7], [43, 12], [32, 16], [16, 16], [11, 12], [0, 9], [0, 8]], IRON, function (x, y) { return y < 9 ? 1 : .62 - (y - 9) * .04; }); b.set(38, 7, IRON, .2); b.set(39, 7, IRON, .2); b.outline(); }); }
function armillary(r) { return spr(r * 2 + 14, r * 2 + 26, function (b) { var c = r + 7, y = r + 3; b.poly([[c - 8, y + r + 22], [c + 9, y + r + 22], [c + 4, y + r + 17], [c + 2, y + r + 3], [c - 1, y + r + 3], [c - 3, y + r + 17]], GOLD, function (x) { return .7 - (x - c) * .06; }); b.obj(); b.ring(c, y, r, 2, GOLD, .7); b.obj(); b.ell(c, y, r * .52, r * .52, TEAL, .66, .5); b.ell(c - 2, y - 1, r * .2, r * .16, GREEN, .8); b.ell(c + 3, y + 3, r * .16, r * .12, GREEN, .6); b.obj(); b.ring(c, y, r - 2, 1.2, GOLD, .82, .34); for (var i = -r - 4; i <= r + 4; i++) { var X = c + R(i * .42), Y = y + i; if (A(i) > r * .55) { b.set(X, Y, GOLD, .9); b.set(X + 1, Y, GOLD, .5); } } b.outline(); }); }
function coins(b, x, y, n) { for (var i = 0; i < n; i++) { b.rect(x, y - i * 2 - 1, 6, 2, GOLD, .52); b.rect(x + 1, y - i * 2 - 1, 4, 1, GOLD, .9); } b.rect(x + 1, y - n * 2, 4, 1, GOLD, 1); }

function vn(x, y, s) { var a = F(x), c = F(y), p = x - a, q = y - c; p = p * p * (3 - 2 * p); q = q * q * (3 - 2 * q); return (h(a, c, s) * (1 - p) + h(a + 1, c, s) * p) * (1 - q) + (h(a, c + 1, s) * (1 - p) + h(a + 1, c + 1, s) * p) * q; }
/* ---- moving things: f(ctx, t) with t = 0 for the still picture ---- */
function px(g, x, y, w, hh, c) { g.fillStyle = P[c]; g.fillRect(R(x), R(y), w, hh); }
function fire(cx, y, w, hh, sd) { return function (g, t) { var f = F(t * 11), lay = [[18, 1, 1], [19, .8, .8], [20, .6, .58], [21, .34, .32]];
  lay.forEach(function (l, k) { for (var i = -w / 2; i < w / 2; i++) { var a = (i + .5) / (w / 2) / l[1]; if (A(a) >= 1) continue; var n = Math.sin(i * .9 + f * .83 + sd) * .22 + Math.sin(i * .47 - f * .57 + sd * 2) * .24 + (h(i >> 1, f, sd) - .5) * .13, H = R(hh * l[2] * Math.pow(1 - a * a, .55) * (.7 + n)); if (H > 0) px(g, cx + i, y - H, 1, H, l[0]); } });
  for (var e = 0; e < 3; e++) { var q = (t * (.5 + e * .13) + h(e, sd, 1)) % 1; if (q < .8) px(g, cx + Math.sin(q * 7 + e * 2) * w * .22, y - hh * .7 - q * hh * .8, 1, q < .3 ? 2 : 1, q < .4 ? 20 : 19); } }; }
function flame(x, y, sd) { return function (g, t) { var f = h(F(t * 7), sd, 1), s = f > .8 ? 1 : f < .15 ? -1 : 0; px(g, x - 1, y - 3, 3, 3, 19); px(g, x, y - 5, 1, 2, 19); px(g, x + s, y - 6, 1, 1, 18); px(g, x - 1, y - 2, 3, 1, 20); px(g, x, y - 3 - (f > .5 ? 1 : 0), 1, 3, 21); }; }
var GC = {};
function glow(cx, cy, r, i, sd) { var c = null; return function (g, t) { if (!c) { var key = r + ':' + i; c = GC[key]; if (!c) { c = GC[key] = mk(r * 2, r * 2); var k = c.getContext('2d'); for (var y = 0; y < r * 2; y++) for (var x = 0; x < r * 2; x++) { var d = 1 - Math.sqrt((x - r) * (x - r) + (y - r) * (y - r)) / r; if (d <= 0) continue; var q = d * d * 4 + bay(x, y) - .5, a = q > 2.2 ? .34 : q > 1.1 ? .2 : q > .5 ? .1 : 0; if (a) { k.globalAlpha = a * i; k.fillStyle = P[d > .5 ? 20 : 19]; k.fillRect(x, y, 1, 1); } } } }
  g.globalAlpha = t ? .62 + .24 * h(F(t * 6), sd, 2) + .14 * Math.sin(t * 3 + sd) : .8; g.drawImage(c, R(cx - r), R(cy - r)); g.globalAlpha = 1; }; }
function lantern(x, top, len, sd) { // hangs from (x, top); swings
  var s = null; return function (g, t, live) { if (!s) s = light(spr(13, 19, function (b) { b.rect(5, 0, 3, 1, IRON, .7); b.rect(4, 1, 1, 2, IRON, .7); b.rect(8, 1, 1, 2, IRON, .5); b.poly([[4, 3], [9, 3], [12, 7], [1, 7]], IRON, .62); b.rect(1, 7, 11, 1, IRON, .85); b.rect(2, 8, 9, 8, FLAT, 19); b.rect(3, 8, 7, 7, FLAT, 20); b.rect(5, 9, 3, 6, FLAT, 21); b.rect(4, 11, 5, 3, FLAT, 21); b.rect(2, 8, 1, 8, IRON, .4); b.rect(10, 8, 1, 8, IRON, .3); b.rect(1, 16, 11, 1, IRON, .7); b.rect(3, 17, 7, 1, IRON, .35); }), .9, [], { flatLight: 1 });
    var a = live && t ? Math.sin(t * .9 + sd * 2.1) * 1.7 : 0, y = 0; for (; y < len; y++) px(g, x + a * y / len, top + y, 1, 1, y % 3 === 2 ? 0 : y % 3 ? 34 : 35); glow(x + a, top + len + 11, 30, 1, sd)(g, t); g.drawImage(s, R(x + a) - 6, top + len); }; }
function sparks(x, y, sd, n, spread, up) { return function (g, t) { for (var i = 0; i < n; i++) { var T = t * 1.1 + h(i, sd, 1), c = F(T), q = T - c; if (h(c >> 1, sd, 7) < .3) continue; var a = (h(i, c, sd) - .5) * spread, v = up * (.6 + h(i, c, sd + 1) * .7), X = x + a * q * 1.4, Y = y - v * q * 2.2 + up * 2 * q * q; px(g, X, Y, 1, 1, q < .3 ? 21 : q < .6 ? 20 : 18); } }; }
function embers(x, y, w, up, n, sd) { return function (g, t) { for (var i = 0; i < n; i++) { var q = (t * (.12 + h(i, sd, 2) * .12) + h(i, sd, 1)) % 1; if (q > .85) continue; px(g, x + (h(i, sd, 3) - .5) * w + Math.sin(q * 9 + i) * 3, y - q * up, 1, 1, q < .4 ? 20 : q < .7 ? 19 : 18); } }; }
/* ---- the hall ---- */
var HH = 216;
function hallPlan(W) { var cx = W / 2, hw = R(cl(W * .092, 25, 42)), bw = Math.max(84, W * .36); return { cx: cx, hw: hw, bw: bw, wt: 34, wb: 112, hx: R(cx + Math.max(hw + 45, bw - 40)), lx: R(cx - Math.max(hw + 40, bw - 38)), wide: W >= 250, lan: R(W < 250 ? W * .43 : cl(W * .215, 0, bw - 58)) }; }
function inWin(L, x, y) { var dx = x + .5 - L.cx, cy = L.wt + L.hw; return A(dx) < L.hw && y < L.wb && (y >= cy || dx * dx + (y - cy) * (y - cy) < L.hw * L.hw); }
function phase(hr) { return hr >= 5 && hr < 8 ? 'dawn' : hr >= 8 && hr < 16 ? 'day' : hr >= 16 && hr < 20 ? 'dusk' : 'night'; }
var SKY = { night: [0, 1, 2, 2, 3, 4], dusk: [2, 31, 32, 33, 20], dawn: [3, 31, 32, 33, 16], day: [4, 5, 5, 6, 7] };
function outside(W, o) {
  var L = hallPlan(W), c = mk(W, HH), g = c.getContext('2d'), ph = phase(o.hour), sk = SKY[ph], s = o.seed, hz = 96, x, y, cx = L.cx;
  for (y = 0; y < HH; y++) for (x = 0; x < W; x++) { var q = cl((y - 22) / (hz - 26), 0, .999) * (sk.length - 1); g.fillStyle = P[sk[F(q) + (q % 1 > bay(x, y) * .7 + .15 ? 1 : 0)]]; g.fillRect(x, y, 1, 1); }
  if (ph === 'night') for (x = 0; x < W; x++) for (y = 10; y < 84; y++) { var r = h(x, y, s + 3); if (r < .011) px(g, x, y, 1, 1, r < .002 ? 8 : r < .006 ? 6 : 4); }
  // moon or sun crosses the window through the night / day
  var span = ph === 'night' ? ((o.hour + 4) % 24) / 9 : ph === 'dusk' ? .75 : ph === 'dawn' ? .25 : (o.hour - 8) / 8, mx = R(cx + (span - .5) * L.hw * 1.05), my = R(ph === 'night' ? 57 - Math.sin(span * Math.PI) * 6 : ph === 'day' ? 50 : 76), mr = ph === 'night' ? 9 : 8;
  for (y = -30; y <= 30; y++) for (x = -30; x <= 30; x++) { var d = Math.sqrt(x * x + y * y); if (d < 30 && (1 - d / 30) * .85 > bay(x + 40, y + 40) + (d < 16 ? -.2 : .12)) px(g, mx + x, my + y, 1, 1, ph === 'night' ? (d < 15 ? 4 : 3) : ph === 'day' ? 7 : 33); if (d <= mr + .3) px(g, mx + x, my + y, 1, 1, ph === 'night' ? (x + y > 7 ? 6 : x + y > 3 && bay(x + 40, y + 40) < .5 ? 6 : h((x + 20) >> 2, (y + 20) >> 1, 5) < .2 ? 7 : 8) : ph === 'day' ? 8 : 16); }
  // thin cloud bars
  for (var k = 0; k < W / 26; k++) { var bx = h(k, s, 21) * W, by = 40 + F(h(k, s, 22) * 34), bl = 12 + h(k, s, 23) * 22; for (x = 0; x < bl; x++) if (x > 2 && x < bl - 3 || x & 1) { px(g, bx + x, by, 1, 1, { night: 3, dusk: 32, dawn: 33, day: 7 }[ph]); if (x > bl * .3 && x < bl * .7) px(g, bx + x, by - 1, 1, 1, { night: 4, dusk: 33, dawn: 16, day: 8 }[ph]); } }
  // mountains: far range pale, near range strong, lit from the light's side
  var lit = mx < cx ? -1 : 1;
  function range(base, step, hi, cols, sd, off) { var pk = [], i; for (i = -2; i < W / step + 3; i++) pk.push([cx + (i - F(W / step / 2)) * step + off + (h(i - F(W / step / 2), sd, 1) - .5) * step * .5, base - hi * (.6 + .4 * h(i - F(W / step / 2), sd, 2))]);
    for (x = 0; x < W; x++) { var best = 1e9, bp; pk.forEach(function (p, n) { var yy = p[1] + A(x - p[0]) * (.82 + .3 * h(n, sd, 3)) + (h(x >> 1, sd, 4) - .5) * 2.4; if (yy < best) { best = yy; bp = p; } });
      for (y = F(best); y < base + 24; y++) { var dep = y - bp[1], jag = Math.sin(dep * .55 + sd) * 2.4 + Math.sin(dep * .23 + bp[0]) * dep * .16, side = (x - bp[0] - jag) * lit > 0, line = hi * .46 + Math.sin(x * .8 + sd) * 3 + ((x * 3) % 5), snow = dep < line, rock = h((x + dep * lit * -1 + 400) >> 2, dep >> 2, sd) < .22; px(g, x, y, 1, 1, side ? (snow && !rock ? cols[0] : cols[2]) : (snow && !(rock && dep > 6) ? cols[1] : cols[3])); } } }
  var M = { night: [[5, 4, 4, 3], [7, 5, 4, 2]], dusk: [[33, 32, 32, 31], [16, 32, 35, 31]], dawn: [[33, 32, 32, 31], [16, 6, 35, 31]], day: [[7, 6, 6, 5], [8, 6, 5, 4]] }[ph];
  range(98, 30, 28, M[0], s + 5, 12); range(108, 50, 56, M[1], s + 9, 21);
  // pines on snowy hills
  var G = { night: [28, 25, 6, 3], dusk: [28, 29, 33, 31], dawn: [28, 29, 7, 31], day: [28, 29, 8, 5] }[ph];
  function pine(X, Y, H) { for (var j = 0; j < H; j++) { var tier = j % 6, wd = (j / H) * H * .26 + tier * .5 - .6; for (var i = -F(wd); i <= wd; i++) px(g, X + i, Y - H + j, 1, 1, i * lit > wd * .25 ? (tier < 2 && j > 2 ? G[2] : G[1]) : G[0]); } px(g, X, Y, 1, 2, 9); }
  function hill(yb, sd, col, col2, step, hmin, hr, gap) { for (x = 0; x < W; x++) { var yy = yb + Math.sin((x - cx) * .07 + sd) * 3; for (y = F(yy); y < HH; y++) px(g, x, y, 1, 1, y < yy + 1 ? col2 : (y - yy) / 26 > bay(x, y) ? 2 : col); } for (x = F(cx % step); x < W; x += step) { var n = R((x - cx) / step), rr = h(n, sd, 6); if (rr < .82) { var X = x + rr * 5; if (A(X - cx + 3) < gap) continue; pine(X, yb + Math.sin((X - cx) * .07 + sd) * 3 + 2, hmin + h(n, sd, 8) * hr); } } }
  hill(95, 1.2, G[3], ph === 'night' ? 5 : G[2], 6, 6, 6, 0); hill(105, 4, ph === 'night' ? 4 : 5, G[2], 11, 14, 17, L.hw * .42);
  return { c: c, L: L, anims: [function (g2, t) { // snow, seen only through the window
    for (var i = 0; i < L.hw * .9; i++) { var sp = 5 + h(i, 4, 4) * 9, big = h(i, 5, 5) < .25, Y = L.wt + (h(i, 1, 1) * 80 + t * sp) % 80, X = L.cx - L.hw + mod(h(i, 2, 2) * L.hw * 2 + Math.sin(t * .6 + i) * 3 + t * 2, L.hw * 2); if (inWin(L, F(X), F(Y))) px(g2, F(X), F(Y), 1, big ? 2 : 1, big ? 8 : 6); } }] };
}
// a hanging rope of fir with berries and small lights
function swag(b, x0, x1, y0, sag, sd, th) { for (var x = x0; x < x1; x++) { var t = (x - x0) / (x1 - x0), y = y0 + Math.sin(t * Math.PI) * sag, e = h(x, sd, 1); for (var j = -th; j <= th; j++) if (A(j) < th - 1 || h(x, j, sd) < .55) b.set(x, y + j, GREEN, .5 - j / th * .22 + (h(x, j, sd + 1) - .5) * .3); if (F(x - x0) % 9 === 4) { var c = [[RED, 1], [FLAT, 20], [SNOW, .8]][F((x - x0) / 9) % 3]; b.set(x, y + 1, c[0], c[1]); b.set(x + 1, y + 1, c[0], c[1]); b.set(x, y + 2, c[0], c[1] === 20 ? 19 : c[1] * .7); b.set(x + 1, y + 2, c[0], c[1] === 20 ? 19 : c[1] * .7); } } }
function hallScene(W, o) {
  var L = hallPlan(W), cx = L.cx, b = new Buf(W, HH), s = o.seed, ph = phase(o.hour), x, y, i, side, hw = L.hw, bw = L.bw, an = [];
  var wallS = texStone(18, 9, .54), wains = texPlank(9, .52);
  var hung = [{ side: -1, z: 7, y: 84, b: weaponRack(50, 60) }, { side: -1, z: 14, y: 34, b: spr(40, 40, function (q) { shield(q, 19, 19, 15, TEAL); }) }, { side: 1, z: 12, y: 40, b: banner(24, 66, RED, 'tusk') }, { side: 1, z: 48, y: 40, b: banner(24, 66, TEAL, 'hammer') }];
  shell(b, { cx: cx, hy: 104, bw: bw, ct: 12, fl: 141, D: 250, hung: L.wide ? hung : [],
    wall: function (u, v) { if (v > 114) { if (v < 117) { tm = WOOD; return v < 115 ? .8 : .5; } return wains(u + 300, v, 1, 1); } return wallS(u + 400, v, 1, 1); },
    side: function (z, v, fu, fv) { if (v > 114) { if (v < 117) { tm = WOOD; return .66; } return wains(z + 90, v, fu, fv); } return wallS(z + 60, v, fu, fv); },
    floor: function (u, z, a, c) { return texFlag(.62)(u + 500, z, a, c); }, ceil: function (u, z, a, c) { return texPlank(11, .5)(u + 400, z, a, c); } });
  // window: deep stone reveal, voussoirs, sill, tracery
  b.obj(); var cy = L.wt + hw;
  for (y = L.wt - 9; y < L.wb; y++) for (x = F(cx - hw - 9); x < cx + hw + 9; x++) { var dx = x + .5 - cx, dy = y + .5 - cy, d = y < cy ? Math.sqrt(dx * dx + dy * dy) : A(dx); if (d >= hw + 8 || d < hw - .5) continue; var q = d - hw, seg = y < cy ? (Math.atan2(dy, dx) + 7) * (hw + 5) / 7.4 : (y - cy) / 9 + .5, jt = seg % 1 < (y < cy ? .12 : .12), v = q < 3 ? .42 - (dx > 0 ? 0 : .08) : q < 4 ? .95 : .74 + (h(F(seg), dx > 0, 4) - .5) * .14 - (jt ? .26 : 0) - (q > 7 ? .2 : 0); b.set(x, y, STONE, v); }
  b.bev(F(cx) - hw - 11, L.wb, hw * 2 + 22, 5, STONE, .86, .14); b.shade(F(cx) - hw - 9, L.wb + 5, hw * 2 + 18, 3, .55);
  b.obj(); function bar(X, Y) { if (inWin(L, X, Y)) b.set(X, Y, IRON, .34); }
  var hole = new Uint8Array(W * HH); for (y = L.wt; y < L.wb; y++) for (x = 0; x < W; x++) if (inWin(L, x, y)) { dx = x + .5 - cx; dy = y - cy; var rr = Math.sqrt(dx * dx + (dy + 0) * (dy + 0)), m1 = A(dx) < 1.6, m2 = A(A(dx) - hw / 2) < .9 && y > cy, m3 = y > cy && (y - F(cy)) % 21 === 0, m6 = A(y - cy) < 1.1;
    if (m1 || m2 || m3  || m6) { b.set(x, y, STONE, m1 && dx > 0 || m6 && y < cy ? .5 : .3); } else hole[y * W + x] = 1; }
  // snow lies on the bars and in the corners of every pane, on the outside
  for (y = L.wb - 1; y > L.wt; y--) for (x = 0; x < W; x++) { if (!hole[y * W + x]) continue; var up2 = 0; while (up2 < 7 && hole[(y + up2 + 1) * W + x]) up2++; if (up2 > 6) continue; var px2 = 0; while (px2 < 6 && hole[y * W + x + px2 + 1] && hole[y * W + x - px2 - 1]) px2++; var dep = (y + up2 > L.wb - 3 ? 3 : 1.2) + (px2 < 4 ? (4 - px2) * .5 : 0) + h(x >> 1, y > cy + 21, 21) * 1.2; if (up2 < dep) { b.set(x, y, FLAT, up2 + 1 >= dep - .4 ? 8 : up2 + 2 >= dep ? 7 : 6); hole[y * W + x] = 2; } }
  // banners beside the window
  var bn = [banner(19, 62, RED, 'tusk'), banner(19, 62, TEAL, 'hammer')], bo = hw + 23;
  if (W < 200) bo = hw + 17;
  b.blit(bn[0], cx - bo - 12, 30).blit(bn[1], cx + bo - 12, 30);
  // left: jar shelves; right: hearth
  var sh = shelf(58, 74, 4, function (q, X, Y, w, hh, r) { r === 3 ? books(q, X, Y, w, hh, 7) : jars(q, X, Y, w, r + 3 + s); });
  b.blit(sh, L.lx - 29, 67).contact(L.lx, 142, 34, 4);
  if (W > 460) { b.blit(shelf(34, 60, 3, function (q, X, Y, w, hh, r) { r ? books(q, X, Y, w, hh, r + 20) : jars(q, X, Y, w, 40); }), L.lx + 34, 81); }
  var he = hearth(72, 74, 128); b.blit(he, L.hx - 36, 14).contact(L.hx, 144, 40, 5, .5);
  b.obj(); [-1, 1].forEach(function (d) { b.line(L.hx - d * 20, 64, L.hx + d * 17, 32, WOOD, .7, 2); b.line(L.hx + d * 17, 32, L.hx + d * 21, 28, IRON, 1, 2); }); b.obj(); shield(b, L.hx, 49, 12, RED); b.obj();  
  b.obj(); candle(b, L.hx - 27, 67, 8); candle(b, L.hx + 24, 67, 6); jars(b, L.hx - 18, 69, 20, 12);
  if (o.green) { // midwinter greenery: a swag on the mantel, three stockings, one of them orc size
    b.obj(); swag(b, L.hx - 35, L.hx + 35, 70, 4, 23, 3);
    [[-30, 5, 9], [-20, 5, 9], [19, 10, 24]].forEach(function (q, k) { b.obj(); var X = F(L.hx + q[0]), Y = 75, w = q[1], H2 = q[2], m = k === 1 ? TEAL : RED, x2, y2; for (y2 = 0; y2 < H2 + w * .6; y2++) for (x2 = 0; x2 < w * 2; x2++) { var foot = y2 > H2 - w * .55, inn = foot ? (x2 + .5 < w * 1.75 && Math.pow(Math.max(0, x2 - w * .7) / (w * 1.05), 2) + Math.pow(Math.max(0, H2 - y2 + 1) / (w * .75), 2) < 1 && (y2 < H2 + w * .6 - 1 || x2 > 0)) : x2 < w; if (inn) b.set(X + x2, Y + y2, m, .44 - (x2 / w) * .1 + (x2 === 0 ? .14 : 0) + (foot && x2 > w * 1.3 ? .16 : 0)); } b.rect(X - 1, Y - 1, w + 2, k === 2 ? 4 : 3, SNOW, .62); if (k === 2) { b.rect(X + 2, Y + 7, 5, 5, GOLD, .5); b.rect(X + 3, Y + 8, 3, 1, GOLD, .8); } }); }
  // things standing on the floor in the middle distance
  if (L.wide) { var bx = F(cx - bw - 2);
    b.contact(bx + 14, 153, 34, 5).blit(crate(27, 25), bx - 18, 128).blit(barrel(23, 30), bx + 8, 127).blit(crate(18, 16), bx - 12, 113);
    var rx = F(cx + bw - 4); b.contact(rx + 10, 153, 32, 5).blit(barrel(23, 30), rx + 10, 125).blit(sack(22, 23), rx - 6, 132).blit(barrel(20, 26), rx + 30, 134); }
  // roof trusses: posts, tie beam, curved braces; the near one is the dark frame
  function truss(k, yt, th, v) { var X = bw * k, yb = yt; b.obj();
    for (var sd = -1; sd <= 1; sd += 2) { var px0 = cx + sd * X; if (px0 > -20 && px0 < W + 20) { b.board(F(px0 - th * .7), yb, R(th * 1.4), HH, v, 1); }
      for (var a = 0; a <= 60; a++) { var t = a / 60, r = Math.min(64 * k, X * .72), ax = px0 - sd * (r - Math.cos(t * 1.571) * 0 - r * Math.sin(t * 1.571)) , ay = yb + r * .92 * (1 - Math.cos(t * 1.571)); for (var n = 0; n < th * .8; n++) for (var n2 = 0; n2 < 2; n2++) b.set(ax + n2, ay + n, WOOD, v + (n === 0 ? -.06 : n > th * .8 - 1.5 ? .16 : 0) - (n > 1 && h(a >> 2, n, 3) < .25 ? .07 : 0)); } }
    b.obj(); b.board(0, yb - 2, W, th, v); b.rect(0, yb - 2 + th, W, 1, WOOD, .1);
    for (sd = -1; sd <= 1; sd += 2) for (n = 0; n < 2; n++) b.set(cx + sd * (X - 6) + n * 3 - 1, yb + 1, IRON, .9); }
  truss(1.03, 14, 6, .5);
  if (L.wide) truss(1.24, 5, 9, .42); else { b.obj(); b.board(0, 2, W, 8, .42); }
  if (o.green) { b.obj(); for (x = F(mod(cx, 52)) - 52; x < W; x += 52) swag(b, x, x + 52, 20, 8, 17, 2.4); }
  // light
  var fi = 1.55, lights = [{ x: L.hx, y: 128, r: 150, i: fi, c: 1 }, { x: L.hx, y: 150, r: 90, i: .9, c: 1, ky: 2.2 }], ws = [L.lan]; if (W > 330) ws.push(R(bw * 1.16));
  var ly = W < 250 ? 24 : 25; ws.forEach(function (q, k) { for (var sd = -1; sd <= 1; sd += 2) { var X = R(cx + sd * q), Y = ly + k * 12; lights.push({ x: X, y: Y + 16, r: k ? 100 : 104, i: k ? .85 : 1, c: 1 }); an.push(lantern(X, 8, Y - 8, k * 3 + sd)); } });
  var cool = ph === 'day' ? .56 : ph === 'night' ? .46 : .5; lights.push({ x: cx, y: 100, r: 170, i: .28, c: 1 }, { x: L.lx, y: 120, r: 110, i: .5, c: 1 }, { x: cx - bw * 1.2, y: 110, r: 84, i: .8, c: 1 }); lights.push({ x: cx, y: 78, r: hw * 2.4, i: ph === 'day' ? 1.3 : .8, c: ph === 'dusk' ? 1 : 0 });
  // window light lies on the floor between the two places
  lights.push({ x: cx, y: 156, r: 62, i: 1.3, c: ph === 'dusk' || ph === 'dawn' ? 1 : 0, ky: 2.6, box: function (X, Y) { return Y > 138; } });
  var dim = cl(.5 + W / 854, .64, 1); lights.forEach(function (l) { if (l.c) l.i *= dim; });
  var c = light(b, function (X, Y) { return cool * (1 - .45 * cl((A(X - cx) / W * 2 - .5) * 2, 0, 1)) * (Y < 30 ? .7 : 1); }, lights), g = c.getContext('2d');
  for (y = L.wt; y < L.wb; y++) for (x = 0; x < W; x++) if (hole[y * W + x] === 1) g.clearRect(x, y, 1, 1);
  an.push(glow(L.hx, 126, 54, 1, 5), fire(L.hx, 138, 32, 25, 3), embers(L.hx, 112, 14, 30, 4, 9), flame(L.hx - 26, 59, 1), flame(L.hx + 25, 61, 2));
  return { c: c, L: L, anims: an };
}
function counterScene(W, o) {
  var L = hallPlan(W), cx = L.cx, b = new Buf(W, HH), an = [], x, y, T = 164, ph = phase(o.hour), fl = texFlag(.6);
  for (y = 200; y < HH; y++) for (x = 0; x < W; x++) { var s = (y - 104) / 37; b.set(x, y, STONE, fl((x - cx) / s + 500, 250 * (1 - 1 / s) + 11, 1 / s, 250 / (s * s) / 37)); }
  b.obj(); var top = texPlank(4, .74, 1); for (y = T; y < T + 7; y++) for (x = 0; x < W; x++) b.set(x, y, WOOD, y === T ? .7 : top(x + 90, (y - T) * 1.3, 1, 1));
  b.obj(); b.rect(0, T + 7, W, 1, WOOD, 1); b.rect(0, T + 8, W, 3, WOOD, .66); b.rect(0, T + 11, W, 1, WOOD, .3); for (x = mod(F(cx), 6); x < W; x += 6) b.rect(x, T + 9, 2, 2, WOOD, .36);
  b.rect(0, T + 12, W, 27, WOOD, .5); var pw = 42, n0 = -Math.ceil(cx / pw) - 1;
  for (var n = n0; n < -n0 + 1; n++) { var X = F(cx + n * pw + pw / 2); b.board(X + 4, T + 15, pw - 8, 20, .5); b.rect(X + 4, T + 15, pw - 8, 1, WOOD, .22); b.rect(X + 4, T + 15, 1, 20, WOOD, .26); b.rect(X + 4, T + 34, pw - 8, 1, WOOD, .72); b.bev(X + 9, T + 19, pw - 18, 12, WOOD, .6, .16); b.poly([[X + pw / 2, T + 20], [X + pw / 2 + 7, T + 25], [X + pw / 2, T + 30], [X + pw / 2 - 7, T + 25]], WOOD, .76); b.poly([[X + pw / 2, T + 22], [X + pw / 2 + 4, T + 25], [X + pw / 2, T + 28], [X + pw / 2 - 4, T + 25]], WOOD, .44); b.obj(); b.board(X - 4, T + 11, 8, 28, .66, 1); b.set(X - 1, T + 14, IRON, 1); b.set(X - 1, T + 35, IRON, .9); }
  b.obj(); b.rect(0, T + 39, W, 1, WOOD, .8); b.rect(0, T + 40, W, 3, WOOD, .46); for (y = 0; y < 5; y++) b.shade(0, T + 43 + y, W, 1, .3 + y * .12);
  // cloth over the middle with a coin sign
  b.obj(); var cw = 40, c0 = F(cx) - 20; for (y = T; y < T + 34; y++) for (x = 0; x < cw; x++) { var hem = T + 33 - F(A(x - 19.5) * .28), fold = y > T + 7 ? Math.sin(x * .62) * .07 : .08; if (y > hem) continue; var e = y > hem - 2 || x === 1 || x === cw - 2; b.set(c0 + x, y, e ? GOLD : RED, (e ? .56 : .6) + fold + (y === T + 7 ? .2 : y === T + 8 ? -.1 : 0)); }
  var sg = SIGN.coin; for (y = 0; y < 11; y++) for (x = 0; x < 12; x++) if (sg[y][x] !== ' ' && sg[y][x]) b.set(c0 + 14 + x, T + 12 + y, GOLD, sg[y][x] === '#' ? .9 : .5);
  // goods on the counter
  function put(fn) { b.obj(); fn(); }
  put(function () { b.rect(cx - 12, T + 1, 11, 4, WOOD, .6); b.rect(cx - 12, T + 1, 11, 1, WOOD, .9); b.obj(); b.rect(cx - 11, T - 4, 7, 5, WOOD, .7); b.rect(cx - 11, T - 4, 7, 1, WOOD, 1); b.rect(cx - 9, T - 4, 2, 5, GOLD, .8); b.line(cx - 4, T - 1, cx + 5, T + 2, WOOD, .8, 2); });
  put(function () { coins(b, F(cx) + 9, T + 4, 3); coins(b, F(cx) + 14, T + 5, 2); });
  var sm = W < 250, cd = sm ? [[-.47, 9]] : [[-.27, 11], [.275, 9], [.045, 0]];
  cd.forEach(function (q) { if (!q[1]) return; var X = R(cx + q[0] * W); put(function () { candle(b, X, T + 4, q[1]); }); an.push(glow(X + 1, T - q[1], 22, .9, X), flame(X + 1, T + 3 - q[1], X)); });
  if (!sm) { put(function () { var X = F(cx - W * .345), g = GOLD; b.rect(X - 6, T + 2, 13, 3, g, .6); b.rect(X - 6, T + 2, 13, 1, g, .9); b.rect(X, T - 20, 2, 22, g, .8); b.rect(X + 1, T - 20, 1, 22, g, .5); b.line(X - 13, T - 17, X + 14, T - 19, g, .85); b.rect(X, T - 22, 2, 2, g, 1); [[-13, -16], [14, -18]].forEach(function (p) { b.line(X + p[0], T + p[1], X + p[0] - 4, T + p[1] + 9, g, .5); b.line(X + p[0], T + p[1], X + p[0] + 4, T + p[1] + 9, g, .5); b.rect(X + p[0] - 5, T + p[1] + 9, 11, 1, g, .95); b.rect(X + p[0] - 4, T + p[1] + 10, 9, 1, g, .6); b.rect(X + p[0] - 2, T + p[1] + 11, 5, 1, g, .4); }); coins(b, X - 16, T - 7, 1); });
    put(function () { var X = F(cx + W * .335); b.poly([[X - 15, T + 5], [X - 11, T], [X, T + 1], [X, T + 6]], PAPER, .8); b.poly([[X, T + 6], [X, T + 1], [X + 12, T], [X + 16, T + 5]], PAPER, .7); b.rect(X, T + 1, 1, 5, PAPER, .35); for (var k = 0; k < 3; k++) { b.rect(X - 10 + k, T + 2 + k, 7, 1, PAPER, .45); b.rect(X + 3, T + 2 + k, 8 - k, 1, PAPER, .4); } b.rect(X - 15, T + 6, 31, 1, HIDE, .4); b.obj(); b.rect(X + 21, T, 5, 5, IRON, .5); b.rect(X + 21, T, 5, 1, IRON, .8); b.line(X + 23, T, X + 28, T - 11, PAPER, .9); b.line(X + 25, T - 4, X + 29, T - 11, PAPER, .7); }); }
  // dark foreground pieces close the frame
  if (W >= 330) { b.contact(14, 212, 40, 6).blit(barrel(38, 50), -11, 166, .85).blit(crate(30, 28), 21, 188, .8); b.contact(W - 12, 212, 42, 6).blit(crate(44, 40), W - 34, 176, .8).blit(sack(26, 27), W - 54, 189, .9); }
  var lights = [{ x: cx, y: T - 26, r: 150, i: .95, c: 1 }, { x: L.hx, y: T - 40, r: 130, i: .8, c: 1 }, { x: cx - L.lan, y: 96, r: 150, i: .9, c: 1 }, { x: 0, y: 130, r: 90, i: .8, c: 1 }, { x: W, y: 130, r: 90, i: .8, c: 1 }];
  cd.forEach(function (q) { if (q[1]) lights.push({ x: cx + q[0] * W, y: T - q[1] - 2, r: 46, i: .85, c: 1 }); });
  return { c: light(b, .38, lights, { fade: [196, HH + 2] }), L: L, anims: an };
}
/* ---- section bands ---- */
var BH = 116, FADE = [93, 116];
function band(W, o, r, build) { var b = new Buf(W, BH), cx = W / 2, an = [], li = []; shell(b, { cx: cx, hy: r.hy || 46, bw: Math.max(90, W * (r.bw || .44)), ct: r.ct || 4, fl: r.fl || 82, D: 200, wall: r.wall, side: r.side || r.wall, floor: r.floor || function (u, z, a, c) { return texFlag(.6)(u + 600, z, a, c); }, ceil: r.ceil || function (u, z, a, c) { return texPlank(11, .4)(u + 500, z, a, c); } });
  build(b, cx, li, an); li.push({ x: cx, y: 60, r: Math.max(150, W * .75), i: .3, c: 1 }); return { c: light(b, function (X, Y) { return (r.amb || .3) * 1.35 * (1 - .3 * cl(A(X - cx) / W * 2, 0, 1)); }, li, { fade: FADE }), L: { cx: cx }, anims: an }; }
function sconce(b, X, Y, li, an, i) { b.obj(); b.rect(X - 1, Y + 1, 3, 9, IRON, .6); b.rect(X - 4, Y - 1, 9, 2, IRON, .8); b.rect(X - 3, Y + 1, 7, 1, IRON, .4); b.rect(X - 2, Y - 5, 5, 4, WOOD, .6); li.push({ x: X, y: Y - 9, r: 84, i: i || 1.15, c: 1 }); an.push(glow(X, Y - 9, 28, 1, X), fire(X, Y - 4, 8, 12, X)); }
function hangLamp(X, len, li, an, i) { li.push({ x: X, y: len + 10, r: 92, i: i || 1.15, c: 1 }); an.push(lantern(X, 0, len, X)); }
function floorPlanks(u, z, a, c) { return texPlank(13, .56)(u + 600, z, a, c); }
function nail(b, x, y) { b.set(x, y, IRON, 1); b.set(x + 1, y, IRON, .5); b.set(x, y + 1, IRON, .3); }
function notice(w, hh, k) { return spr(w + 1, hh + 1, function (b) { var v = .66 + h(k, 3, 1) * .16, x, y; for (x = 0; x < w; x++) { var e = hh - (h(x >> 1, k, 2) < .3 ? 2 : h(x >> 1, k, 2) < .55 ? 1 : 0); for (y = 0; y < e; y++) b.set(x, y, PAPER, v + (y === 0 ? .1 : 0) - (x > w - 3 ? .1 : 0) - (y > e - 3 ? .12 : 0)); }
  if (h(k, 9, 9) < .5) { b.set(w - 1, hh - 2, 0, 0); b.set(w - 2, hh - 3, PAPER, .4); }
  var ty = 3; if (w > 17 && hh > 24) { b.rect(3, 3, w - 6, 2, WOOD, .3); var c = w >> 1, py = 15; b.rect(4, 7, w - 8, 15, PAPER, v - .16); b.ell(c, py - 2, 4, 4, WOOD, .2); b.rect(c - 6, py + 3, 12, 4, WOOD, .2); if (k & 1) { b.rect(c - 6, py - 4, 13, 1, WOOD, .2); b.rect(c - 3, py - 7, 7, 3, WOOD, .2); } else { b.set(c - 2, py, PAPER, .9); b.set(c + 2, py, PAPER, .9); b.line(c - 5, py - 3, c - 7, py - 6, WOOD, .2); b.line(c + 5, py - 3, c + 7, py - 6, WOOD, .2); } ty = 25; }
  for (y = ty; y < hh - 4; y += 3) { var L2 = w - 6 - F(h(y, k, 4) * 6); b.rect(3, y, Math.max(3, L2), 1, WOOD, .42); }
  if (h(k, 1, 8) < .5 && hh < 26) { b.ell(w - 5, hh - 6, 2, 2, RED, .8, .3); } }); }
var ROOM = {
  wanted: function (W, o) { return band(W, o, { bw: .7, fl: 86, wall: texPlank(13, .54), floor: floorPlanks, amb: .3 }, function (b, cx, li, an) {
    b.obj(); b.board(0, 8, W, 6, .6); b.shade(0, 14, W, 3, .55); b.obj(); b.board(0, 78, W, 7, .56); b.shade(0, 85, W, 3, .5);
    var n = Math.ceil(W / 120), k; for (k = -n; k <= n; k++) { var X = F(cx + k * 116 + 58); b.obj(); b.board(X - 5, 0, 10, 86, .62, 1); b.shade(X + 5, 15, 3, 63, .6); [11, 81].forEach(function (y) { b.set(X - 2, y, IRON, 1); b.set(X + 1, y, IRON, .8); }); }
    // notices: big ones in the middle of each bay, small ones around
    for (k = -n; k <= n; k++) { var c = F(cx + k * 116), s = k * 11 + o.seed; [[-50, 24, 15, 19], [-31, 19, 23, 38], [-49, 47, 14, 17], [-4, 20, 27, 44], [-31, 60, 17, 14], [27, 22, 15, 18], [26, 44, 23, 26], [44, 26, 8, 12]].forEach(function (p, j) { if (j !== 3 && h(s, j, 5) < .12) return; var x = c + p[0] + F(h(s, j, 1) * 4) - 2, y = p[1] + F(h(s, j, 2) * 4) - 1; b.blit(notice(p[2], p[3], s + j * 3), x, y); b.obj(); if (j === 3) dagger(b, x + 13, y - 8); else nail(b, x + (p[2] >> 1), y + 1); }); }
    // rope swags from post to post
    for (k = -n; k <= n; k++) { b.obj(); var x0 = cx + k * 116 - 58; for (var i = 0; i <= 116; i++) { var y = 10 + Math.sin(i / 116 * Math.PI) * 9; b.set(x0 + i, y, HIDE, i % 4 < 2 ? .85 : .55); b.set(x0 + i, y + 1, HIDE, i % 4 < 2 ? .5 : .34); } b.obj(); b.ell(x0, 11, 3, 3, HIDE, .8, .3); b.line(x0 - 1, 13, x0 - 2, 30, HIDE, .66, 2); b.rect(x0 - 3, 30, 4, 4, HIDE, .8); }
    for (k = -n; k <= n; k++) { var lp = F(cx + k * 116 + 58); if (lp > 2 && lp < W - 2) hangLamp(lp, 16, li, an, W < 250 ? .8 : 1.05); } li.push({ x: cx, y: 40, r: 90, i: .45, c: 1 }); }); },
  vault: function (W, o) { return band(W, o, { bw: .42, wall: texStone(20, 10, .56), ceil: function (u, z, a, c) { return texStone(16, 12, .4)(u + 500, z, a, c); }, amb: .36 }, function (b, cx, li, an) {
    var wide = W >= 250, dx = F(cx + (wide ? 62 : 32)), x, y, i;
    // shallow vault ribs on piers
    var pr = []; for (i = -3; i <= 3; i++) pr.push(F(cx + i * 124 + (wide ? 0 : 62)));
    // iron door in a round arch
    b.obj(); var r = 25, dy = 40; for (y = dy - r - 8; y < 82; y++) for (x = -r - 8; x <= r + 8; x++) { var d = y < dy ? Math.sqrt(x * x + (y - dy) * (y - dy)) : A(x); if (d > r + 7.4) continue; if (d > r) { var sg = y < dy ? (Math.atan2(y - dy, x) + 7) * 4.4 : y / 9; b.set(dx + x, y, STONE, sg % 1 < .14 ? .5 : d > r + 6 ? .6 : .84 + (h(F(sg), x > 0, 3) - .5) * .12); } else b.set(dx + x, y, STONE, .06); }
    b.obj(); for (y = dy - r + 2; y < 82; y++) for (x = -r + 2; x <= r - 2; x++) { d = y < dy ? Math.sqrt(x * x + (y - dy) * (y - dy)) : A(x); if (d > r - 1.6) continue; var v = .56 - x * .005 + (d > r - 4 ? .16 : 0) + ((x + 60) % 12 === 0 ? -.2 : 0) + ((x + 60) % 12 === 1 ? .1 : 0); b.set(dx + x, y, IRON, v); }
    [28, 62].forEach(function (Y) { b.obj(); var q = Y < dy ? 19 : 23; b.bev(dx - q, Y, q * 2 + 1, 5, IRON, .72, .2); for (x = -q + 3; x < q; x += 7) { b.set(dx + x, Y + 2, IRON, 1); b.set(dx + x + 1, Y + 3, IRON, .3); } });
    b.obj(); b.ell(dx, 49, 8, 8, IRON, .7, .3); b.ring(dx, 49, 7, 1.4, GOLD, .8); for (i = 0; i < 4; i++) { var a = i * .785 + .39; b.line(dx - R(Math.cos(a) * 9), 49 - R(Math.sin(a) * 9), dx + R(Math.cos(a) * 9), 49 + R(Math.sin(a) * 9), GOLD, .7); } b.ell(dx, 49, 2, 2, GOLD, 1, .3);
    b.contact(dx, 83, 34, 4);
    pr.forEach(function (X) { b.obj(); for (y = 30; y < 84; y++) for (x = -7; x <= 7; x++) { var cap = y < 35 || y > 78; if (!cap && A(x) > 5) continue; b.set(X + x, y, STONE, .72 - x * .025 - (y % 12 === 0 && !cap ? .2 : 0) - (y === 34 || y === 79 ? .2 : 0)); } b.contact(X, 84, 14, 4); });
    b.obj(); for (i = 0; i < pr.length - 1; i++) { var m = (pr[i] + pr[i + 1]) / 2, hr = (pr[i + 1] - pr[i]) / 2; for (a = 0; a <= 200; a++) { var th = a / 200 * Math.PI; for (var n = 0; n < 7; n++) b.set(m + Math.cos(th) * (hr - n * .9), 32 - Math.sin(th) * (30 - n), STONE, (n === 0 ? .4 : n > 4 ? .9 : .7) - (a % 14 === 0 ? .2 : 0)); } }
    if (wide) { [-1, 1].forEach(function (s) { for (var q = 0; q < 2; q++) { var X = F(cx + (s < 0 ? -62 - q * 124 : 186 + q * 124)); if (X < -30 || X > W + 30) continue; b.blit(shelf(54, 46, 3, function (g, x2, y2, w, hh, rw) { if (rw === 1) { for (var z = 0; z < w - 8; z += 8) coins(g, x2 + z, y2, 1 + F(h(z, X, 2) * 3.4)); } else jars(g, x2, y2, w, rw + X); }), X - 27, 37).contact(X, 84, 30, 4); } });
      [[-126, 0], [-96, 1], [112, 0], [-206, 1], [214, 0]].forEach(function (p) { var X = F(cx + p[0]); b.contact(X + 16, 93, 22, 4).blit(chest(32, 25, p[1]), X, 69); });
      b.contact(cx + 150, 95, 14, 4).blit(sack(20, 21), cx + 146, 75); sconce(b, F(cx + 14), 40, li, an, 1.1); sconce(b, F(cx - 112), 34, li, an, 1); sconce(b, F(cx + 112), 38, li, an, 1.1); if (W > 330) { hangLamp(F(cx + 186), 16, li, an, 1.1); hangLamp(F(cx - 186), 16, li, an, 1.1); li.push({ x: cx - 190, y: 84, r: 60, i: .6, c: 1 }, { x: cx + 196, y: 84, r: 60, i: .6, c: 1 }); } }
    else { sconce(b, F(cx - 8), 38, li, an, 1.2); b.contact(16, 93, 22, 4).blit(chest(32, 25, 1), 1, 69); }
    li.push({ x: cx - 16, y: 84, r: 90, i: 1, c: 1, ky: 1.6 }, { x: cx - 112, y: 80, r: 70, i: .8, c: 1, ky: 1.4 }, { x: cx + 122, y: 80, r: 70, i: .8, c: 1, ky: 1.4 }); }); },
  library: function (W, o) { return band(W, o, { bw: .8, fl: 86, wall: texPlank(12, .4), floor: floorPlanks, amb: .26 }, function (b, cx, li, an) {
    var k, X, n = Math.ceil(W / 100) + 1; // nook in the middle, cases on both sides
    b.obj(); b.rect(cx - 24, 0, 48, 86, STONE, .5); var t = texStone(12, 8, .56); for (var y = 0; y < 86; y++) for (var x = -24; x < 24; x++) b.set(cx + x, y, STONE, t(x + 90, y, 1, 1));
    b.obj(); for (y = 8; y < 52; y++) for (x = -13; x <= 13; x++) { var d = y < 21 ? Math.sqrt(x * x + (y - 21) * (y - 21)) : A(x); if (d < 13.4) { if (d > 10.6 || y > 49) b.set(cx + x, y, STONE, .9 - (d > 12.6 ? .3 : 0)); else { var pane = x === 0 || (y + 2) % 9 === 0 || A(x) === 6; var ni = phase(o.hour) === 'night'; b.set(cx + x, y, pane ? IRON : FLAT, pane ? .2 : (y > 40 - A(x - 3) * .7 ? (ni ? 2 : 31) : h(x + 40, y, 3) < .04 ? 7 : (y / 50 > bay(F(cx + x), y) ? (ni ? 4 : 33) : (ni ? 3 : 32)))); } } }
    for (k = -n; k <= n; k++) { if (!k) continue; X = F(cx + (k > 0 ? 24 + (k - 1) * 58 : -24 + k * 58)); if (X > W || X < -60) continue; b.blit(shelf(58, 88, 5, function (g, x2, y2, w, hh, r) { h(k, r, 77) < .14 ? jars(g, x2, y2, w, k * 9 + r) : books(g, x2, y2, w, hh, k * 17 + r + 50); }), X, 0); }
    b.contact(cx, 88, W, 5, .5);
    // ladder on a rail
    b.obj(); b.rect(0, 5, W, 2, GOLD, .56); b.rect(0, 5, W, 1, GOLD, .8);
    var lx = F(W < 250 ? cx + 44 : cx + 74); b.obj(); b.line(lx, 4, lx - 9, 91, WOOD, .8, 2); b.line(lx + 13, 4, lx + 8, 91, WOOD, .66, 2); for (y = 12; y < 90; y += 9) { var q = (y - 4) / 87; b.rect(lx - R(9 * q) + 2, y, 12 + R(4 * q), 2, WOOD, .86); b.rect(lx - R(9 * q) + 2, y + 1, 12 + R(4 * q), 1, WOOD, .44); }
    // lectern with an open book
    b.obj(); b.contact(cx, 92, 22, 4); b.poly([[cx - 3, 66], [cx + 3, 66], [cx + 4, 90], [cx - 4, 90]], WOOD, .6); b.board(cx - 10, 89, 20, 4, .66); b.obj(); b.poly([[cx - 16, 66], [cx - 13, 58], [cx + 13, 58], [cx + 16, 66]], WOOD, .56); b.obj(); b.poly([[cx - 14, 64], [cx - 11, 56], [cx - 1, 58], [cx - 1, 66]], PAPER, .86); b.poly([[cx + 1, 66], [cx + 1, 58], [cx + 11, 56], [cx + 14, 64]], PAPER, .74); for (k = 0; k < 3; k++) { b.rect(cx - 10, 59 + k * 2, 7, 1, PAPER, .5); b.rect(cx + 4, 59 + k * 2, 6, 1, PAPER, .46); }
    // candle stands and floor books
    var cs = W < 250 ? [-28, 22] : [-30, 30, -146, 146, -204, 204]; cs.forEach(function (p, i) { var x3 = F(cx + p); if (x3 < 6 || x3 > W - 6) return; b.obj(); b.contact(x3, 93, 9, 3); b.rect(x3, 58, 2, 34, IRON, .66); b.rect(x3 - 4, 92, 10, 2, IRON, .6); b.rect(x3 - 7, 58, 16, 2, IRON, .8); b.obj(); [[-7, 5], [0, 8], [6, 4]].forEach(function (c) { b.rect(x3 + c[0], 58 - c[1], 2, c[1], PAPER, .9); an.push(flame(x3 + c[0] + 1, 57 - c[1], i + c[0])); }); an.push(glow(x3 + 1, 48, 28, 1, i)); li.push({ x: x3, y: 48, r: 80, i: 1.15, c: 1 }); });
    [[-60, 3], [104, 4], [-176, 5]].forEach(function (p) { b.obj(); for (var i = 0; i < p[1]; i++) b.bev(F(cx + p[0]) + (i * 5) % 3, 92 - i * 4, 17 - (i & 1) * 2, 4, [RED, HIDE, TEAL, WOOD][i & 3], .62); });
    li.push({ x: cx, y: 60, r: 70, i: .6, c: 1 }, { x: cx, y: 96, r: 90, i: .6, c: 1, ky: 2 }); if (W > 250) { hangLamp(F(cx - 88), 10, li, an, .85); hangLamp(F(cx + 90), 10, li, an, .85); } }); },
  maproom: function (W, o) { return band(W, o, { bw: .46, wall: function (u, v, a, c) { return v > 56 ? (v < 59 ? (tm = WOOD, .72) : texPlank(16, .48)(u + 300, v, a, c)) : texPlank(9, .36, 1)(u + 300, v, a, c); }, floor: floorPlanks, amb: .3 }, function (b, cx, li, an) {
    var sm = W < 250, x, y, i, sx = cx, r = 29; // star chart
    b.obj(); b.bev(cx - 44, 5, 88, 50, GOLD, .56, .2); b.obj(); b.rect(cx - 42, 7, 84, 46, TEAL, .4); b.shade(cx - 42, 7, 84, 2, .6);
    var q = function (R1, k, v) { for (var a = 0; a < 6.283; a += .02) { var X = Math.cos(a) * R1, Y = Math.sin(a) * R1 * k; if (A(X) < 41 && A(Y) < 22) b.set(sx + X, 30 + Y, GOLD, v); } }; q(21, 1, .74); q(14, 1, .5); q(38, .56, .5); q(7, 1, .74);
    for (i = 0; i < 12; i++) { var an2 = i * .5236; b.line(sx + Math.cos(an2) * 8, 30 + Math.sin(an2) * 8, sx + Math.cos(an2) * 20, 30 + Math.sin(an2) * 20, GOLD, .36); } b.ell(sx, 30, 3, 3, GOLD, .95, .2);
    var st = [[-36, 14], [-30, 20], [-33, 28], [-24, 33], [-27, 44], [25, 13], [32, 18], [28, 27], [35, 34], [30, 45], [36, 47]]; st.forEach(function (p, j) { if (j && j !== 5) b.line(sx + st[j - 1][0], st[j - 1][1], sx + p[0], p[1], TEAL, .75); }); st.forEach(function (p) { b.set(sx + p[0], p[1], PAPER, 1.1); b.set(sx + p[0] + 1, p[1], PAPER, .8); b.set(sx + p[0], p[1] + 1, PAPER, .8); });
    // hanging maps left and right
    [[-104, 1], [104, 2], [-178, 3], [178, 4], [252, 5], [-252, 6]].forEach(function (p) { var X = F(cx + p[0]), w = 44, hh = 38; if (X < -30 || X > W + 30) return; b.obj(); b.line(X, 4, X - 18, 11, HIDE, .6); b.line(X, 4, X + 18, 11, HIDE, .6); b.rect(X - w / 2, 12, w, hh, PAPER, .74); for (y = 0; y < hh - 4; y++) for (x = 3; x < w - 3; x++) { var e = (vn(x * .09 + p[1] * 9, y * .1, 3) * 1.1 + vn(x * .25 + p[1] * 7, y * .27, 4) * .45 + vn(x * .6, y * .6, p[1]) * .16) * 1.95 - .72; if (e > .75) b.set(X - w / 2 + x, 14 + y, e < .95 ? WOOD : GREEN, e < .95 ? .42 : .74 + (e > 1.6 ? .16 : 0)); else if (e > .55) b.set(X - w / 2 + x, 14 + y, TEAL, .8); } for (i = 0; i < 6; i++) b.set(X - 12 + i * 4, 40 - F(Math.sin(i) * 3) - i * 2, RED, .9); b.board(X - w / 2 - 2, 10, w + 4, 3, .7); b.board(X - w / 2 - 2, 12 + hh, w + 4, 3, .66); b.shade(X - w / 2, 15 + hh, w, 2, .6); });
    // scroll racks at the far sides
    if (!sm) [-1, 1].forEach(function (s) { var X = F(cx + s * (W * .5 - 24)); b.contact(X, 86, 28, 4).blit(spr(46, 32, function (g) { g.rect(0, 0, 46, 32, WOOD, .16); for (var j = 0; j < 3; j++) for (var i2 = 0; i2 < 6; i2++) if (h(i2, j, s + 4) > .12) { g.rect(4 + i2 * 7, 4 + j * 10, 4, 5, PAPER, .7); g.rect(3 + i2 * 7, 5 + j * 10, 6, 3, PAPER, .8); g.rect(5 + i2 * 7, 6 + j * 10, 2, 1, PAPER, .3); } g.obj(); for (j = 0; j < 4; j++) g.rect(0, j * 10, 46, 2, WOOD, .66); for (i2 = 0; i2 < 4; i2++) g.rect(i2 * 15, 0, 2, 32, WOOD, .6); }), X - 23, 54); });
    // the table
    var tw = sm ? 100 : 178, tx = F(cx - tw / 2), ty = 70; b.contact(cx, 97, tw / 2 + 6, 6, .4); b.obj(); [[6, 0], [tw - 14, 0]].forEach(function (p) { b.board(tx + p[0], ty + 6, 8, 22, .56, 1); b.board(tx + p[0] - 2, ty + 26, 12, 4, .6); }); b.board(tx + 12, ty + 20, tw - 24, 4, .4); b.obj(); b.poly([[tx + 5, ty - 5], [tx + tw - 5, ty - 5], [tx + tw, ty + 3], [tx, ty + 3]], WOOD, function (X, Y) { return .7 - (Y === ty - 1 ? .12 : 0) - (h(X >> 3, Y, 2) < .2 ? .08 : 0); }); b.obj(); b.rect(tx, ty + 3, tw, 1, WOOD, 1); b.rect(tx, ty + 4, tw, 4, WOOD, .6); b.rect(tx, ty + 8, tw, 1, WOOD, .22);
    b.obj(); b.poly([[cx - 34, ty - 4], [cx + 18, ty - 4], [cx + 22, ty + 2], [cx - 38, ty + 2]], PAPER, .86); b.poly([[cx - 26, ty - 3], [cx - 10, ty - 3], [cx - 6, ty], [cx - 22, ty + 1]], GREEN, .8); b.poly([[cx + 2, ty - 2], [cx + 12, ty - 3], [cx + 14, ty], [cx + 4, ty + 1]], GREEN, .7); b.line(cx - 14, ty - 1, cx + 8, ty - 2, RED, .9); b.rect(cx - 38, ty + 3, 60, 3, PAPER, .6);
    b.obj(); scroll(b, tx + 8, ty - 5, 20, 0); b.obj(); scroll(b, tx + 12, ty - 9, 17, 1); if (!sm) { b.obj(); scroll(b, tx + tw - 70, ty - 7, 18, 1); }
    var ar = armillary(sm ? 13 : 17); b.blit(ar, tx + tw - ar.w - (sm ? 0 : 8), ty - ar.h + 1); b.obj(); candle(b, F(cx) - 30, ty - 3, 9); an.push(glow(cx - 29, ty - 14, 26, 1, 3), flame(F(cx) - 29, ty - 12, 4)); li.push({ x: cx - 28, y: ty - 14, r: 80, i: .9, c: 1 }, { x: cx - W * .5 + 24, y: 60, r: 60, i: .5, c: 1 }, { x: cx + W * .5 - 24, y: 60, r: 60, i: .5, c: 1 });
    hangLamp(F(cx - (sm ? 54 : 72)), 8, li, an, .95); if (!sm) hangLamp(F(cx + 72), 8, li, an, 1); li.push({ x: cx + 40, y: 74, r: 70, i: .6, c: 1 }, { x: cx, y: 98, r: 110, i: .8, c: 1, ky: 2.2 }); if (W > 400) { hangLamp(F(cx - 141), 10, li, an, .9); hangLamp(F(cx + 141), 10, li, an, .9); } li.push({ x: cx, y: 30, r: 74, i: .5, c: 1 }); }); },
  smithy: function (W, o) { return band(W, o, { bw: .45, wall: texStone(18, 9, .5), amb: .26 }, function (b, cx, li, an) {
    var sm = W < 250, x, y, i, fx = F(cx - (sm ? 26 : 34)), ax = F(cx + (sm ? 8 : 18)), t = texStone(13, 8, .66);
    // beam with chains and tools
    b.obj(); b.board(0, 3, W, 7, .56); b.shade(0, 10, W, 3, .6);
    // tool rail right of the forge
    b.obj(); b.board(ax + 2, 24, 86, 3, .66); [[6, 0], [16, 1], [28, 2], [38, 0], [50, 1], [62, 2], [74, 1]].forEach(function (p) { var X = ax + 4 + p[0]; b.obj(); if (p[1] === 0) { b.rect(X, 26, 2, 17, WOOD, .8); b.bev(X - 4, 40, 10, 6, IRON, .76, .2); } else if (p[1] === 1) { b.line(X, 26, X + 4, 42, IRON, .9); b.line(X + 4, 26, X, 42, IRON, .7); b.rect(X - 1, 42, 2, 5, IRON, .8); b.rect(X + 4, 42, 2, 5, IRON, .7); } else { b.ring(X + 3, 34, 6, 2, IRON, .8); b.rect(X + 1, 38, 5, 3, STONE, .5); } });
    if (!sm) for (i = 0; i < 4; i++) { b.obj(); sword(b, F(cx + 122 + i * 11), 24, 28 + (i & 1) * 5, .6); } b.obj(); if (!sm) b.board(F(cx + 114), 18, 50, 3, .66);
    // forge: hood, firebed, brick base
    b.obj(); for (y = 0; y < 34; y++) { var hwid = y < 12 ? 15 : 15 + (y - 12) * 1.0; for (x = -F(hwid); x <= hwid; x++) b.set(fx + x, y, STONE, t(x + 60, y, 1, 1) + (x / hwid) * .06 - .02); } b.obj(); b.bev(fx - 39, 33, 78, 5, IRON, .6, .2); for (x = -36; x < 38; x += 8) b.set(fx + x, 35, IRON, 1);
    b.obj(); b.rect(fx - 33, 38, 66, 24, STONE, .3); for (y = 38; y < 62; y += 6) b.rect(fx - 33, y, 66, 1, STONE, .2); b.obj(); b.rect(fx - 38, 38, 7, 26, STONE, .7); b.rect(fx + 32, 38, 7, 26, STONE, .66); [44, 50, 56].forEach(function (Y) { b.rect(fx - 38, Y, 7, 1, STONE, .42); b.rect(fx + 32, Y, 7, 1, STONE, .42); });
    b.contact(fx, 93, 50, 5, .4); b.obj(); for (y = 62; y < 93; y++) for (x = -43; x <= 43; x++) b.set(fx + x, y, STONE, y < 66 ? (y === 62 ? .95 : .8) - ((x + 60) % 15 === 0 ? .2 : 0) : t(x + 77, y, 1, 1)); b.obj(); b.poly([[fx - 9, 93], [fx - 9, 79], [fx - 5, 74], [fx + 5, 74], [fx + 9, 79], [fx + 9, 93]], STONE, .1);
    for (x = -26; x < 27; x++) { var H = 2 + F(h(x >> 1, 2, 2) * 3); for (y = 0; y < H; y++) b.set(fx + x, 61 - y, FLAT, y === H - 1 ? (h(x, 3, 3) < .5 ? 20 : 19) : h(x, y, 5) < .4 ? 18 : 17); }
    // bellows to the left
    var bx = fx - (sm ? 74 : 84); b.contact(bx + 18, 94, 26, 4); b.obj(); b.board(bx + 2, 78, 5, 16, .56, 1); b.board(bx + 27, 78, 5, 16, .56, 1); b.board(bx, 76, 36, 4, .6); b.obj(); b.poly([[bx, 56], [bx + 28, 60], [bx + 40, 66], [bx + 40, 69], [bx + 28, 74], [bx, 76]], HIDE, function (X, Y) { return .62 - ((X - bx) % 6 < 1 ? .24 : 0) - (Y - 60) * .012; }); b.line(bx - 6, 53, bx + 28, 59, WOOD, .8, 3); b.line(bx, 76, bx + 28, 74, WOOD, .6, 2); b.obj(); b.rect(bx + 38, 66, 8, 3, IRON, .8);
    // quench barrel, coal, anvil
    var an3 = anvil(); if (!sm) { b.contact(cx + 100, 95, 16, 4).blit(barrel(26, 30), cx + 87, 66); b.obj(); b.ell(F(cx) + 99, 68, 9, 1.4, TEAL, .9); b.obj(); b.line(cx + 104, 48, cx + 98, 67, IRON, .9, 2); b.contact(cx - 160, 95, 24, 4).blit(crate(26, 24), cx - 172, 72).blit(barrel(22, 28), cx - 194, 68); if (W > 430) { b.blit(weaponRack(50, 54), cx + 172, 38); b.contact(cx + 196, 94, 28, 4).blit(shelf(50, 50, 3, function (g, a, c, w, hh, r) { jars(g, a, c, w, r + 90); }), cx - 248, 36); } }
    b.contact(ax + 24, 101, 28, 5, .4).blit(an3, ax, 57); b.obj(); b.line(ax + 18, 63, ax + 40, 61, FLAT, 19); b.line(ax + 24, 63, ax + 40, 62, FLAT, 20); b.line(ax + 2, 64, ax + 18, 63, IRON, .7);
    b.obj(); b.rect(ax + 28, 56, 8, 5, IRON, .5); b.rect(ax + 28, 56, 8, 1, IRON, .85); b.line(ax + 36, 58, ax + 52, 53, WOOD, .8, 2);
    li.push({ x: fx, y: 54, r: 130, i: 1.7, c: 1 }, { x: fx, y: 90, r: 80, i: .7, c: 1, ky: 2 }, { x: ax + 30, y: 60, r: 46, i: .7, c: 1 }); if (!sm) hangLamp(F(cx + 136), 12, li, an, 1.05); if (!sm) { hangLamp(F(cx - 158), 14, li, an, 1.05); li.push({ x: ax + 50, y: 40, r: 80, i: .6, c: 1 }, { x: cx - 160, y: 84, r: 60, i: .5, c: 1 }); } if (W > 480) hangLamp(F(cx + 226), 14, li, an, .95);
    an.push(glow(fx, 52, 50, 1, 2), fire(fx, 59, 46, 21, 6), embers(fx, 44, 40, 34, 7, 3), glow(ax + 30, 60, 18, .9, 8), sparks(ax + 30, 61, 5, 12, 60, 17)); }); }
};
/* ---- frames ---- */
var FR = {}, FS = 3;
function up(c, k) { var q = mk(c.width * k, c.height * k), g = q.getContext('2d'); g.imageSmoothingEnabled = false; g.drawImage(c, 0, 0, q.width, q.height); return q; }
function frame(name) {
  if (FR[name]) return FR[name]; var n = 40, s = 8, W = n, H = n, b, warm = .5, T, x, y, li = [{ x: 0, y: 0, r: 9999, i: .5, c: 1 }], rep = 'round';
  if (name === 'parchment') { n = W = H = 72; b = new Buf(n, n); for (y = 0; y < n; y++) for (x = 0; x < n; x++) { var e = Math.min(x, y, n - 1 - x, n - 1 - y), k = (x < y === x < n - 1 - y) ? y : x, tear = F(vn(k * .28, (x < y ? 1 : 2) + (x < n - 1 - y ? 0 : 4), 4) * 2.3 + h(k, x < y, 6) * .7); if (e < tear + 1) { if (e >= tear) b.set(x, y, WOOD, .28); continue; } b.set(x, y, PAPER, e === tear + 1 ? .72 : e < 4 ? .84 - (e === 3 ? 0 : .06) : .93 - (vn(x * .16, y * .2, 5) > .72 ? .13 : 0)); } }
  else if (name === 'slate') { b = new Buf(n, n); for (y = 0; y < n; y++) for (x = 0; x < n; x++) { e = Math.min(x, y, n - 1 - x, n - 1 - y); var tl = Math.min(x, y) === e; b.set(x, y, STONE, e === 0 ? .1 : e === 1 ? (tl ? .8 : .46) : e < 5 ? .6 + (tl ? .05 : -.06) : e === 5 ? (tl ? .14 : .7) : .3 + (h(x >> 2, y >> 1, 2) < .06 ? .06 : 0)); } [[2, 2], [n - 5, 2], [2, n - 5], [n - 5, n - 5]].forEach(function (p) { b.rect(p[0], p[1], 3, 3, GOLD, .74); b.set(p[0], p[1], GOLD, 1); b.set(p[0] + 2, p[1] + 2, GOLD, .4); }); li = [{ x: 0, y: 0, r: 9999, i: .4, c: 0 }]; }
  else if (name === 'wood') { b = new Buf(n, n); b.rect(0, 0, n, n, WOOD, .3); for (y = 6; y < n - 6; y++) for (x = 0; x < n; x++) b.set(x, y, WOOD, (y - 6) % 7 === 6 ? .2 : .36 - (h(x >> 2, y, 3) < .16 ? .05 : 0)); b.board(0, 0, n, 6, .7); b.board(0, n - 6, n, 6, .6); b.board(0, 0, 6, n, .68, 1); b.board(n - 6, 0, 6, n, .58, 1); b.rect(6, 6, n - 12, 1, WOOD, .1); b.rect(6, 6, 1, n - 12, WOOD, .14); [[0, 0], [n - 7, 0], [0, n - 7], [n - 7, n - 7]].forEach(function (p) { b.bev(p[0], p[1], 7, 7, IRON, .62, .22); b.set(p[0] + 3, p[1] + 3, IRON, 1.1); b.set(p[0] + 4, p[1] + 4, IRON, .2); }); }
  else if (name === 'iron') { b = new Buf(n, n); for (y = 0; y < n; y++) for (x = 0; x < n; x++) { e = Math.min(x, y, n - 1 - x, n - 1 - y); tl = Math.min(x, y) === e; b.set(x, y, IRON, e === 0 ? .06 : e === 1 ? (tl ? .95 : .4) : e < 6 ? .56 : e === 6 ? (tl ? .1 : .66) : .27); } for (x = 0; x < n; x += 1) if (x % 8 === 3) [[x, 3], [x, n - 5], [3, x], [n - 5, x]].forEach(function (p) { b.set(p[0], p[1], IRON, 1); b.set(p[0] + 1, p[1], IRON, .8); b.set(p[0], p[1] + 1, IRON, .7); b.set(p[0] + 1, p[1] + 1, IRON, .25); }); li = [{ x: 0, y: 0, r: 9999, i: .4, c: 0 }]; }
  else if (name.indexOf('button') === 0) { H = 24; s = 7; b = new Buf(n, H); var dn = /down|pressed|active/.test(name), hv = /hover/.test(name), v = dn ? .4 : hv ? .84 : .64; for (y = 0; y < H; y++) for (x = 0; x < n; x++) { e = Math.min(x, y, n - 1 - x, H - 1 - y); if ((x === 0 || x === n - 1) && (y === 0 || y === H - 1)) continue; b.set(x, y, e < 1 ? WOOD : e < 3 ? GOLD : RED, e < 1 ? .1 : e < 3 ? (e === 1 ? ((x === 1 || y === 1) !== dn ? .92 : .5) : .6) * (hv ? 1.15 : dn ? .8 : 1) : e === 3 ? ((x === 3 || y === 3) !== dn ? v + .2 : v - .22) : v); } }
  else { W = 12; H = 24; s = 5; b = new Buf(W, H); for (y = 0; y < H; y++) for (x = 0; x < W; x++) { e = Math.min(x, y, W - 1 - x, H - 1 - y); if (e === 0 && (x === 0 || x === W - 1) && (y === 0 || y === H - 1)) continue; b.set(x, y, e < 1 ? WOOD : GOLD, e < 1 ? .1 : e === 1 ? (x === 1 || y === 1 ? .95 : .45) : .64); } for (y = 9; y < 15; y += 2) { b.rect(4, y, 4, 1, GOLD, .3); } rep = 'stretch'; }
  var url = up(light(b, .5, li, { amp: 0, flatLight: 1 }), FS).toDataURL(), w = s * FS;
  return FR[name] = { url: url, slice: s * FS, width: w, css: 'border:' + w + 'px solid transparent;border-image:url(' + url + ') ' + s * FS + ' fill / ' + w + 'px / 0 ' + rep + ';image-rendering:pixelated' };
}

/* ---- the ground a room goes on with under its panels: dark, quiet, tiled ---- */
function tile(kind) {
  var stone = kind === 'stone', w = 96, hh = stone ? 48 : 56, c = mk(w, hh), g = c.getContext('2d'), x, y; function dot(X, Y, i) { g.fillStyle = P[i]; g.fillRect(X, Y, 1, 1); }
  for (y = 0; y < hh; y++) for (x = 0; x < w; x++) { var i;
    if (stone) { var r = y >> 3 << 0, row = F(y / 12), X = (x + (row & 1) * 12) % w, col = F(X / 24), lx = X % 24, ly = y % 12, k = h(col, row, 51); i = ly === 11 || lx === 23 ? 0 : ly === 0 && h(x >> 2, row, 5) < .6 ? 2 : k > .55 ? 1 : (bay(x, y) < .4 ? 0 : 1); if (i === 1 && h(x >> 1, y, 52) < .03) i = 2; }
    else { row = F(y / 8); ly = y % 8; var off = F(h(row, 1, 61) * 96), xx = (x + off) % w; i = ly === 7 || xx === 0 ? 0 : ly === 0 ? 10 : 9; if (i === 10 && h(x >> 3, row, 62) < .45) i = 9; if (i === 9 && ly > 1 && h((x + row * 7) >> 3, y, 63) < .2) i = h(row, y, 64) < .5 ? 0 : 1; if (ly === 3 && (xx === 2 || xx === 94)) i = 34; }
    dot(x, y, i); }
  return c;
}
/* a dithered edge from the dark into that ground */
function edge(flip) { var c = mk(8, 28), g = c.getContext('2d'); g.fillStyle = P[0]; for (var y = 0; y < 28; y++) for (var x = 0; x < 8; x++) if (bay(x, y) > y / 28) g.fillRect(x, flip ? 27 - y : y, 1, 1); return c; }

/* ---- public ---- */
var LAY = { hall: [['outside', .25, outside], ['hall', .6, hallScene], ['counter', 1, counterScene]] }, last = {};
var LIST = [{ name: 'hall', height: HH }].concat(['wanted', 'vault', 'library', 'maproom', 'smithy'].map(function (n) { return { name: n, height: BH }; }));
function opts(o, cv) { o = o || {}; var sc = o.scale || 3; return { width: o.width || cv && cv.clientWidth || 390, hour: o.hour === undefined ? new Date().getHours() : +o.hour, seed: o.seed || 7, scale: sc, live: !!o.live, green: !!o.green }; }
function fit(cv, W, H, sc) { cv.width = W; cv.height = H; cv.style.width = W * sc + 'px'; cv.style.height = H * sc + 'px'; cv.style.imageRendering = 'pixelated'; }
function paintLayers(name, cv, o, only) {
  o = opts(o, cv); var W = Math.max(96, Math.ceil(o.width / o.scale)), H = name === 'hall' ? HH : BH, g; fit(cv, W, H, o.scale); g = cv.getContext('2d');
  var rec = last[name]; if (!rec || rec.W !== W || rec.key !== o.hour + ':' + o.seed + ':' + o.scale) rec = last[name] = { W: W, H: H, scale: o.scale, key: o.hour + ':' + o.seed + ':' + o.scale, an: {}, live: o.live }; rec.live = o.live;
  (LAY[name] || [[name, 1, ROOM[name]]]).forEach(function (l) { if (only && l[0] !== only) return; var s = l[2](W, o); g.drawImage(s.c, 0, 0); rec.an[l[0]] = s.anims; if (!o.live) s.anims.forEach(function (f) { f(g, 0, false); }); });
  var info = { width: W, height: H, scale: o.scale, floor: P[0] };
  if (name === 'hall') { info.spots = { left: { x: R(W / 3), y: 168 }, right: { x: R(W * 2 / 3), y: 168 } }; info.counterTop = 164; info.plan = hallPlan(W); } else if (name === 'vault') info.spots = { heap: { x: R(W >= 250 ? W / 2 - 20 : W / 2 + 6), y: 100, w: W >= 250 ? 96 : 60 } };
  return info;
}
function animate(name, cv, t, layer) {
  var rec = last[name]; if (!rec) return false; t = +t || 0; var f = F(t * 12), key = name + layer + f + ':' + rec.W + rec.key; if (cv._rk === key && cv.width === rec.W) return true; cv._rk = key;
  if (cv.width !== rec.W || cv.height !== rec.H) fit(cv, rec.W, rec.H, rec.scale); var g = cv.getContext('2d'); g.clearRect(0, 0, rec.W, rec.H);
  for (var k in rec.an) if (!layer || layer === k) rec.an[k].forEach(function (a) { a(g, f / 12, rec.live); }); return true;
}
window.Rooms = { tile: tile, edge: edge, palette: P, floor: P[0], list: LIST, animate: animate, frame: frame,
  frames: ['parchment', 'slate', 'wood', 'iron', 'button', 'button-hover', 'button-down', 'thumb'],
  paint: function (name, cv, o) { return paintLayers(name, cv, o); },
  layers: function (name) { return (LAY[name] || [[name, 1]]).map(function (l) { return { name: l[0], depth: l[1], paint: function (cv, o) { return paintLayers(name, cv, o, l[0]); }, animate: function (cv, t) { return animate(name, cv, t, l[0]); } }; }); } };
})();
