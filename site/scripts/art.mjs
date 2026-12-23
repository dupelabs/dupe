// Draws the site's engraved plates into src/assets/art. Run in the container: docker compose run --rm build node scripts/art.mjs [names]
// Every plate is computed: a picture gives each point a brightness, and lines of varying width carry it, as in a copperplate.
// Black ink is the original, green is its copy, red is a mistake.
import sharp from 'sharp';

const S = 3; // supersampling
const { PI, sin, cos, sqrt, abs, exp, log, floor, atan2, hypot, min, max, asin } = Math;
const cl = (x, a = 0, b = 1) => min(b, max(a, x)), mix = (a, b, t) => a + (b - a) * t, step = (a, b, x) => { x = cl((x - a) / (b - a)); return x * x * (3 - 2 * x); };
const rnd = (x, y = 0) => { const s = sin(x * 127.1 + y * 311.7) * 43758.5453; return s - floor(s); };
const noise = (x, y = 0) => { const i = floor(x), j = floor(y), u = x - i, v = y - j, a = u * u * (3 - 2 * u), b = v * v * (3 - 2 * v); return mix(mix(rnd(i, j), rnd(i + 1, j), a), mix(rnd(i, j + 1), rnd(i + 1, j + 1), a), b) * 2 - 1; };
const fbm = (x, y = 0, n = 4) => { let s = 0, a = 0.5; for (let i = 0; i < n; i++) { s += a * noise(x, y); x = x * 2.03 + 17; y = y * 2.03 + 9; a *= 0.5; } return s; };
const INK = 0, COPY = 1, MISS = 2;
// A plate returns [brightness 0..1, line phase, colour] or null for bare paper.

const ball = (x, y, cx, cy, r, lines, col, tex = 0) => {
  const u = (x - cx) / r, v = (y - cy) / r, q = u * u + v * v;
  if (q > 1) return null;
  const z = sqrt(1 - q), t = 0.42, yy = v * cos(t) + z * sin(t);
  let b = cl(-0.55 * u - 0.5 * v + 0.62 * z) * 1.05;
  if (tex) b += tex * fbm(u * 3 + cx * 9 + z, v * 3 + z, 5);
  b = max(b, 0.16 * step(0.8, 1, q) * step(0, 0.6, u + v)); // light thrown back on the dark edge
  return [cl(b), (asin(cl(yy, -1, 1)) / PI) * lines, col];
};
const shadow = (x, y, cx, cy, w, h) => { const q = hypot((x - cx) / w, (y - cy) / h); return q < 1 ? [0.45 + 0.5 * q, y * 95, INK] : null; };

const shell = (x, y, cx, cy, R, flip, col) => {
  const g = 0.105, tilt = 0.95, X0 = ((x - cx) * flip) / R, Y0 = (y - cy) / R, X = X0 * cos(tilt) + Y0 * sin(tilt), Y = Y0 * cos(tilt) - X0 * sin(tilt), r = hypot(X, Y);
  let th = atan2(Y, X); if (th < 0) th += 2 * PI;
  const t = (log(r + 1e-6) - g * (th - 2 * PI)) / (2 * PI * g);
  if (t > 0) return null;
  const u = t - floor(t), nr = 2 * u - 1, nz = sqrt(max(0, 1 - nr * nr));
  const lx = cos(th + tilt) * flip, ly = sin(th + tilt);
  let b = cl(0.58 * nz + nr * (-0.5 * lx - 0.62 * ly) + 0.14);
  b *= mix(1, 0.62, step(0.1, 0.75, sin(7 * th + 5 * u * u + 2.2 * floor(t)) * step(0.25, 0.75, u) ));
  b *= step(0, 0.07, u) * 0.9 + 0.1;
  return [b, (th / (2 * PI)) * 150 + u * u * 4.2, col];
};

// A mountain: a summit, a wandering crest that divides the lit face from the dark one, and spurs.
const mountain = (x, y, m) => {
  const [px, py, w, base, seed] = m, d = (y - py) / (base - py);
  if (d < 0 || d > 1) return null;
  const edge = (side) => w * (d ** 0.92) * (1 + 0.16 * side) + 0.035 * fbm(d * 7 + seed * 5 + side * 3, seed, 4) * step(0, 0.08, d);
  const l = px - edge(-1), r = px + edge(1);
  if (x < l || x > r) return null;
  const crest = px + 0.17 * w * fbm(d * 5 + seed, 3.3, 5) * 2 * step(0, 0.1, d) + 0.1 * w * d;
  const k = x < crest ? (crest - x) / (crest - l + 1e-6) : (x - crest) / (r - crest + 1e-6);
  const rough = fbm(x * 13 + seed * 3 - y * 6, y * 9 + seed, 5), spur = fbm((x < crest ? -1 : 1) * k * 5 + d * 2.4, seed * 7 + d * 2.2, 4);
  let b = x < crest ? 0.93 - 0.2 * k + 0.95 * min(0, spur + rough * 0.5) : 0.33 + 0.9 * max(0, spur + rough * 0.6) - 0.1 * k;
  b = mix(b, x < crest ? 1 : b + 0.14, step(0.45, 0.05, d + rough * 0.25));
  b = mix(b, 0.95, step(0.72, 1.02, d) * 0.9); // haze at the foot
  return [cl(b, 0.05, 0.98), x < crest ? (x * 0.55 + y) * 100 + rough * 1.2 : (y - x * 0.75) * 100 + rough * 1.2, INK];
};
const range = (x, y, list) => { for (const m of list) { const p = mountain(x, y, m); if (p) return p; } return null; };

const HERO = [[0.98, 0.2, 0.44, 0.63, 2], [1.62, 0.09, 0.56, 0.63, 5], [2.24, 0.25, 0.4, 0.63, 8], [0.42, 0.33, 0.42, 0.63, 11], [2.72, 0.36, 0.42, 0.63, 14], [1.28, 0.34, 0.34, 0.63, 17], [1.98, 0.36, 0.3, 0.63, 21]];
const FOUR = [[0.36, 0.2, 0.36, 1.03, 4], [0.78, 0.24, 0.34, 1.03, 9], [1.17, 0.27, 0.32, 1.03, 12], [1.42, 0.56, 0.22, 1.03, 23]];

// Curves for the specimen: points joined smoothly, and the distance to them.
const curve = (pts, closed, n = 9) => { const out = [], N = pts.length, at = (i) => (closed ? pts[(i + N) % N] : pts[cl(i, 0, N - 1)]);
  for (let i = 0; i < (closed ? N : N - 1); i++) for (let j = 0; j < n; j++) { const t = j / n, [a, b, c, d] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
    out.push([0, 1].map((k) => 0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t ** 3))); }
  out.push(closed ? out[0] : pts[N - 1]); return out; };
const near = (x, y, line) => { let best = 9, at = 0; for (let i = 0; i < line.length - 1; i++) { const [ax, ay] = line[i], [bx, by] = line[i + 1], dx = bx - ax, dy = by - ay, t = cl(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1)), q = (x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2; if (q < best) { best = q; at = (i + t) / (line.length - 1); } } return [sqrt(best), at]; };
const inside = (x, y, line) => { let on = false; for (let i = 0, j = line.length - 1; i < line.length; j = i++) { const [ax, ay] = line[i], [bx, by] = line[j]; if (ay > y !== by > y && x < ((bx - ax) * (y - ay)) / (by - ay) + ax) on = !on; } return on; };
const FEELER = curve([[0.006, -0.086], [0.03, -0.142], [0.064, -0.2], [0.102, -0.25], [0.14, -0.288]], false);
const wing = (root, pts, from, to, eye, veins, under) => {
  const line = curve(pts, true), margin = line.slice(from * 9, to * 9 + 1), spots = [], xs = line.map((p) => p[0]), ys = line.map((p) => p[1]);
  const n = under ? 11 : 13; // spots sit on the inside of the margin, at even steps
  for (const [inset, r, shift] of [[0.011, 0.0032, 0], [0.0235, 0.0045, 0.5]]) for (let i = 0; i < n; i++) {
    const p = ((i + 0.5 + shift) / (n + 0.5)) * (margin.length - 2), q = floor(p), f = p - q, A = margin[q], B = margin[q + 1], tx = B[0] - A[0], ty = B[1] - A[1], L = hypot(tx, ty);
    spots.push([A[0] + tx * f - (ty / L) * inset, A[1] + ty * f + (tx / L) * inset, r]);
  }
  return { root, line, margin, spots, eye, under, veins: veins.map((v) => curve(v, false, 7)), x1: max(...xs), y0: min(...ys), y1: max(...ys) };
};
const WINGS = [
  wing([0.012, -0.016], [[0.012, -0.034], [0.09, -0.1], [0.2, -0.172], [0.31, -0.222], [0.4, -0.243], [0.446, -0.229], [0.46, -0.185], [0.46, -0.13], [0.456, -0.075], [0.443, -0.025], [0.405, 0], [0.32, 0.004], [0.2, 0.002], [0.1, 0.002], [0.014, 0.008]], 5, 11, [0.34, -0.142, 0.031], [
    [[0.012, -0.024], [0.12, -0.092], [0.225, -0.14]], [[0.012, -0.012], [0.11, -0.046], [0.205, -0.066]], [[0.225, -0.14], [0.23, -0.102], [0.205, -0.066]],
    [[0.225, -0.14], [0.32, -0.2], [0.415, -0.24]], [[0.225, -0.14], [0.34, -0.186], [0.454, -0.212]], [[0.229, -0.122], [0.34, -0.15], [0.46, -0.165]], [[0.229, -0.1], [0.34, -0.112], [0.459, -0.116]],
    [[0.205, -0.066], [0.33, -0.071], [0.454, -0.066]], [[0.17, -0.059], [0.3, -0.036], [0.437, -0.018]], [[0.012, -0.004], [0.16, -0.018], [0.36, 0.003]]], false),
  wing([0.012, 0.012], [[0.012, -0.006], [0.12, -0.02], [0.25, -0.012], [0.335, 0.022], [0.372, 0.08], [0.366, 0.15], [0.33, 0.22], [0.27, 0.28], [0.198, 0.31], [0.135, 0.29], [0.086, 0.225], [0.05, 0.14], [0.018, 0.05]], 3, 10, [0.232, 0.132, 0.034], [
    [[0.012, 0.008], [0.09, 0.03], [0.165, 0.062]], [[0.014, 0.022], [0.065, 0.075], [0.115, 0.122]], [[0.165, 0.062], [0.15, 0.1], [0.115, 0.122]],
    [[0.165, 0.062], [0.26, 0.055], [0.36, 0.058]], [[0.165, 0.062], [0.27, 0.095], [0.372, 0.118]], [[0.158, 0.085], [0.26, 0.14], [0.35, 0.19]], [[0.14, 0.108], [0.22, 0.18], [0.3, 0.252]],
    [[0.115, 0.122], [0.175, 0.21], [0.23, 0.3]], [[0.115, 0.122], [0.14, 0.21], [0.16, 0.302]], [[0.014, 0.03], [0.06, 0.12], [0.1, 0.245]]], true),
];

const plates = {
  // A range and its reflection.
  lake: { size: [2400, 860], draw(x, y) {
    const shore = 0.63;
    if (y < shore) {
      const p = range(x, y, HERO); if (p) return p;
      const s = hypot(x - 2.42, y - 0.17); if (s < 0.075) return null;
      const c = fbm(x * 1.5 + 4, y * 7, 5), b = 0.8 + 0.2 * step(0.02, 0.3, c) + 0.14 * step(0.3, 0.6, y);
      return b < 0.985 ? [b, y * 88, INK] : null;
    }
    const d = y - shore, w = d * (0.055 + 0.035 * noise(x * 3, y * 60)) * sin(y * 210 + 5 * noise(x * 2.4, y * 9)) + 0.012 * d * noise(x * 9, y * 130);
    const p = range(x + w, shore - d * 1.32, HERO), fade = step(0.37, 0.12, d);
    const b = p ? mix(1, 0.12 + p[0] * 0.8, fade * 0.95 + 0.05) : 0.93 + 0.1 * noise(x * 4, y * 70);
    return [cl(b), y * 96, COPY];
  } },
  // The same range at night, for the foot of every page.
  night: { size: [2400, 600], draw(x, y0) {
    const y = y0 * 0.8 + 0.03, X = x * 0.8 - 0.1, shore = 0.63; // the lake, seen from a little further away
    const p = y < shore ? range(X, y, HERO) : null;
    if (p) return [0.06 + 0.8 * p[0] ** 1.5, p[1], INK];
    if (y < shore) {
      const r = hypot(X - 2.36, y - 0.225) / 0.052; if (r < 1) return [0.95, y * 130, INK];
      const i = floor(X * 26), j = floor(y * 26), s = rnd(i, j + 40); // a few stars
      return s > 0.86 && hypot(X * 26 - i - 0.2 - 0.6 * rnd(i, j), y * 26 - j - 0.2 - 0.6 * rnd(j, i)) < 0.025 + 0.035 * rnd(j, i + 9) ? [1.2, 0.5, INK] : null;
    }
    const d = y - shore, w = d * (0.055 + 0.035 * noise(X * 3, y * 60)) * sin(y * 210 + 5 * noise(X * 2.4, y * 9)) + 0.012 * d * noise(X * 9, y * 130);
    const q = range(X + w, shore - d * 1.32, HERO), moon = step(0.09, 0.02, abs(X - 2.36 + w * 2)) * step(-0.35, 0.4, noise(X * 7, y * 90));
    return [cl(max(q ? 0.12 + 0.72 * q[0] ** 1.6 * step(0.36, 0.05, d) : 0.13, moon * 0.9)), y * 130, COPY];
  } },
  // One animal, twice.
  shells: { draw: (x, y) => shell(x, y, 0.42, 0.49, 0.4, 1, INK) ?? shell(x, y, 1.12, 0.49, 0.4, -1, COPY) },
  // A pinned specimen: two halves that must agree.
  butterfly: { draw(px, py) {
    const k = 1.34, mid = 600 / 780, x = abs(px - mid) / k, y = (py - 0.487) / k, col = px < mid ? INK : COPY, SOLID = -0.2;
    // antennae: a smooth curve that ends in a club
    if (y < -0.07 && x < 0.16) { const [d, t] = near(x, y, FEELER); if (d < 0.0019 + 0.0052 * step(0.86, 0.95, t) * sqrt(max(0, 1 - ((t - 0.95) / 0.055) ** 2) * (t > 0.95 ? 1 : 0) + (t <= 0.95 ? 1 : 0))) return [SOLID, 0, col]; }
    // body: head, thorax, ringed abdomen
    for (const [cy, w, h, rings] of [[-0.074, 0.0155, 0.0165, 0], [-0.012, 0.0235, 0.054, 0], [0.125, 0.0175, 0.1, 1]]) {
      const u = x / w, v = (y - cy) / h, q = u * u + v * v; if (q > 1) continue;
      let l = 0.85 - 0.8 * u * u - 0.25 * step(0.5, 1, q); if (rings) l -= 0.75 * step(0.75, 1, abs(((v * 4.5 + 50) % 1) * 2 - 1));
      return [cl(l, 0.02, 0.9), (y + 0.35 * x * x / w) * 210, col];
    }
    for (const w of WINGS) {
      if (x > w.x1 || y < w.y0 || y > w.y1 || !inside(x, y, w.line)) continue;
      const edge = near(x, y, w.line)[0], rim = near(x, y, w.margin)[0], r = hypot(x - w.root[0], y - w.root[1]);
      if (edge < 0.0022) return [SOLID, 0, col];
      const e = hypot(x - w.eye[0], y - w.eye[1]) / w.eye[2], phase = r * 172;
      if (e < 1) { // eyespot
        if (hypot(x - w.eye[0] + w.eye[2] * 0.14, y - w.eye[1] + w.eye[2] * 0.14) < w.eye[2] * 0.13) return null;
        return e < 0.42 ? [SOLID, 0, col] : e < 0.58 ? null : e < 0.8 ? [0.42, phase, col] : [SOLID, 0, col];
      }
      let v = 1; for (const c of w.veins) v = min(v, near(x, y, c)[0]);
      if (v < 0.0011 + 0.0012 * step(0.3, 0, r) && e > 1.12) return [SOLID, 0, col];
      if (rim < 0.036) { // dark border with two rows of pale spots
        for (const [sx, sy, sr] of w.spots) if (hypot(x - sx, y - sy) < sr) return null;
        return [0.1, phase, col];
      }
      let l = 0.9 - 0.5 * step(0.1, 0, r) - 0.42 * step(0.075, 0.036, rim) - 0.42 * step(0.011, 0.002, v) + 0.05 * sin(r * 60);
      if (w.under) l -= 0.6 * step(0.05, 0.004, near(x, y, WINGS[0].line)[0]); // the front wing's shadow
      if (e < 1.5) l = max(l, 0.94);
      return [cl(l, 0.06, 0.96), phase, col];
    }
    return null;
  } },
  // A leaf: one half drawn, one half copied.
  leaf: { draw(x, y) {
    const c = cos(-0.5), s = sin(-0.5), dx = x - 0.75, dy = y - 0.51, a = (dx * c + dy * s) / 1.12 + 0.5, bend = 0.05 * sin(a * PI), t = -dx * s + dy * c + bend;
    if (a > -0.1 && a <= 0.03 && abs(t) < 0.007) return [0.1, y * 90, INK];
    if (a < 0 || a > 1) return null;
    const side = t < 0 ? 0 : 1, v = abs(t), sp = a * 11 - v * 13 * (1 - 0.35 * a), f = sp - floor(sp);
    const w = 0.27 * sin(PI * a ** 0.74) ** 0.82 * (1 - 0.1 * a) + 0.012 * (f - 0.5) * step(0, 0.1, a);
    if (v > w) return null;
    const q = v / w, mid = step(0.0075, 0.004, v * (1 + a)), vein = min(f, 1 - f);
    let b = 0.42 + 0.62 * f - 0.18 * q + 0.22 * fbm(a * 14, t * 26); if (side) b -= 0.1;
    b = mix(b, 0.99, step(0.055, 0.025, vein) * (1 - 0.6 * q)); b = mix(b, 0.05, step(0.965, 0.99, q)); b = mix(b, 0.99, mid);
    return [cl(b, 0.04, 1), (a * 0.5 + v * 1.1) * 105 + 0.6 * sin(sp * 2 * PI), side ? COPY : INK];
  } },
  // Tree rings with one that does not belong.
  rings: { draw(x, y) {
    const dx = x - 0.8, dy = y - 0.53, a = atan2(dy, dx), r0 = hypot(dx * 0.93, dy), out = 0.445 + 0.022 * fbm(cos(a) * 2 + 5, sin(a) * 2, 4);
    const kx = x - 1.03, ky = y - 0.4, kd = hypot(kx, ky * 1.25);
    let r = r0 * (1 + 0.1 * fbm(cos(a) * 1.4 + 9, sin(a) * 1.4 + r0 * 2, 3)) + 0.034 * exp(-((kd / 0.09) ** 2)) * (r0 > 0.27 ? 1 : -1);
    if (r0 > out) return null;
    if (r0 > out - 0.026) return [0.12 + 0.4 * max(0, noise(a * 40, r0 * 90)), a * 46 + r0 * 30, INK];
    if (kd < 0.036) return [0.15 + 0.5 * step(0.02, 0.036, kd), kd * 190, INK];
    const n = r * 40, i = floor(n), f = n - i, wide = 0.35 + 0.5 * rnd(i, 3);
    let b = 0.95 - 0.75 * step(1 - wide, 1, f) + 0.12 * fbm(a * 9, r * 30); const crack = abs(a - 2.25 + 0.06 * noise(r0 * 22)) * r0;
    if (crack < 0.0055 * step(0.42, 0.1, r0) && r0 > 0.02) b = 0;
    return [cl(b, 0.03, 0.98), r * 120, i === 11 && a > -2.6 && a < -1.15 ? MISS : INK];
  } },
  // Two fingerprints.
  prints: { draw(x, y) {
    for (const [cx, col] of [[0.44, INK], [1.1, COPY]]) {
      const u = (x - cx) / 0.255, v = (y - 0.5) / 0.4, m = hypot(u, v * (v < 0 ? 1 : 0.97)); if (m > 1) continue;
      const wx = u + 0.09 * fbm(u * 2 + 3, v * 2, 3), wy = v + 0.1 * fbm(u * 2, v * 2 + 8, 3);
      const loop = hypot(wx * 1.15, (wy + 0.16) * (wy < -0.16 ? 1.12 : 0.62)), low = 0.55 + 0.75 * (wy - 0.2) + 0.32 * wx * wx - 0.12 * wx, k = step(0.12, 0.62, wy - 0.12 * abs(wx));
      const pore = noise(x * 105, y * 105), b = 0.42 + 0.33 * fbm(x * 13, y * 13, 4) + 0.5 * step(0.35, 0.8, pore) + 0.45 * step(0.84, 1, m + 0.09 * noise(u * 7, v * 7));
      return [cl(b, 0.12, 1), mix(loop, low + 0.25, k) * 15.5, col];
    }
    return null;
  } },
  // Phases that stop short of full.
  moons: { draw(x, y) {
    const R = 0.222;
    for (let i = 0; i < 3; i++) {
      const cx = 0.269 + i * 0.5, u = (x - cx) / R, v = (y - 0.5) / R, q = u * u + v * v; if (q > 1) continue;
      const z = sqrt(1 - q), ph = [2.35, 1.72, 0.62][i], lit = u * sin(ph) + z * cos(ph);
      let sea = fbm(u * 1.7 + 3, v * 1.7 + 6, 4), b = 0.12 + step(-0.03, 0.4, lit) * (0.86 + 0.75 * min(0, sea));
      for (let c = 0; c < 16; c++) { const a = rnd(c, 7) * 6.3, d = sqrt(rnd(c, 9)) * 0.85, rr = 0.045 + 0.1 * rnd(c, 2) ** 3, e = hypot(u - d * cos(a), v - d * sin(a)) / rr; if (e < 1.25) b += lit > 0 ? (e < 1 ? -0.3 * ((u - d * cos(a)) / rr) : 0.12) : 0; }
      return [cl(b, 0.1, 0.96), (asin(cl(v * 0.96 + z * 0.12, -1, 1)) / PI) * 46, i === 2 ? COPY : INK];
    }
    return null;
  } },
  // One slow original, a crowd of quick copies.
  many: { draw(x, y) {
    const big = ball(x, y, 0.42, 0.47, 0.3, 66, INK, 0.1); if (big) return big;
    const p = 0.128, j = floor((y - 0.05) / p); if (x > 0.82 && j >= 0 && j < 7) { const o = j % 2 ? p / 2 : 0, i = floor((x - 0.84 - o) / p); if (i >= 0 && i < 5 - (j % 2)) { const b = ball(x, y, 0.84 + o + (i + 0.5) * p, 0.05 + (j + 0.5) * p, 0.05, 15, COPY, 0); if (b) return b; } }
    return shadow(x, y, 0.5, 0.8, 0.3, 0.05);
  } },
  // Two drops: where the rings meet, they tell on each other.
  ripples: { draw(x, y) {
    const Y = (y - 0.5) * 1.9, r1 = hypot(x - 0.42, Y + 0.12), r2 = hypot(x - 1.14, Y - 0.16), h = (r, k) => cos(r * 62) * exp(-r * 1.7) * step(0, 0.05, r) * k;
    const e = 0.004, f = (X, Z) => h(hypot(X - 0.42, Z + 0.12), 1) + h(hypot(X - 1.14, Z - 0.16), 1), g = (f(x + e, Y + e) - f(x - e, Y - e)) / (2 * e) / 62;
    const line = floor((y + 0.011 * f(x, Y)) * 100), near = r1 * 1 - r2 + 0.32 * (rnd(line, 4) - 0.5);
    return [cl(0.7 - 0.75 * g, 0.03, 0.97), (y + 0.011 * f(x, Y)) * 100, near > 0 ? COPY : INK];
  } },
  // Four summits.
  peaks: { draw(x, y) { const p = range(x, y, FOUR); if (p) return p; const c = fbm(x * 1.6 + 2, y * 6 + 3, 5), b = 0.82 + 0.2 * step(-0.02, 0.25, c); return b < 0.985 ? [b, y * 80, INK] : null; } },
  // Dunes: wind draws the same line again and again.
  dunes: { draw(x, y) {
    if (hypot(x - 1.12, y - 0.24) < 0.1) return [0.6, y * 95, COPY];
    const L = [[0.93, 0.13, 1.25, 5], [0.76, 0.12, 1.5, 3], [0.6, 0.09, 1.9, 2], [0.47, 0.055, 2.5, 1]];
    for (const [base, amp, fr, sd] of L) {
      const ridge = (X) => base - 0.12 + amp * (abs(((X * fr * 0.62 + rnd(sd) + 0.1 * noise(X * 2, sd)) % 1) * 2 - 1) ** 1.25 * 1.7 - 0.9), t = ridge(x); if (y < t) continue;
      const d = y - t, cx = x - 0.75 * d - 0.035 * sin(d * 22 + sd) * step(0, 0.05, d), sl = (ridge(cx + 0.004) - ridge(cx - 0.004)) / 0.008;
      let b = sl > 0 ? 0.2 + 1.7 * d + 0.05 * sd : 0.93 - 0.55 * d; b += 0.12 * fbm(x * 6, y * 14 + sd);
      return [cl(b, 0.08, 0.97), (y + (t - base) * -0.62 + 0.01 * sin(x * 13 + y * 25)) * (62 + sd * 7), INK];
    }
    return null;
  } },
  // Open sea, first light: nobody knows yet.
  sea: { draw(x, y) {
    const hz = 0.56, sx = 0.77, r = hypot(x - sx, y - hz);
    if (y < hz) return r < 0.21 ? [0.96 - 0.5 * ((hz - y) / 0.21) ** 2, y * 90, COPY] : [cl(0.62 * exp(-(r - 0.21) * 2.1)), r * 62, INK];
    const d = y - hz + 0.012, w = noise(x * 1.1 / d ** 0.8 + 9, log(d) * 9) + 0.5 * noise(x * 3 / d ** 0.8, log(d) * 17), path = abs(x - sx) / (0.17 + d * 0.35);
    const gl = step(1.25, 0.2, path + 0.35 * w);
    return [cl(mix(0.2 + 0.16 * w, 0.9 + 0.1 * w, gl), 0.02, 0.97), y * 74 + 0.3 * w * min(1, d * 6), gl > 0.12 ? COPY : INK];
  } },
};

const LIGHT = [[22, 22, 26], [24, 122, 79], [168, 69, 59]], DARK = [[240, 240, 235], [104, 200, 152], [230, 130, 118]];
const ONDARK = new Set(['moons', 'sea', 'night']);

async function render(name) {
  const { size: [W, H] = [1200, 780], draw } = plates[name], dark = ONDARK.has(name), ink = dark ? DARK : LIGHT, out = Buffer.alloc(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let n = 0, R = 0, G = 0, B = 0;
    for (let j = 0; j < S; j++) for (let i = 0; i < S; i++) {
      const p = draw((x + (i + 0.5) / S) / H, (y + (j + 0.5) / S) / H); if (!p) continue;
      const cover = dark ? p[0] ** 1.15 * 0.9 : (1 - p[0]) * 0.92 + 0.03, f = p[1] - floor(p[1]);
      if (abs(f - 0.5) * 2 < cover) { const c = ink[p[2]]; n++; R += c[0]; G += c[1]; B += c[2]; }
    }
    if (n) { const o = (y * W + x) * 4; out[o] = R / n; out[o + 1] = G / n; out[o + 2] = B / n; out[o + 3] = (255 * n) / (S * S); }
  }
  await sharp(out, { raw: { width: W, height: H, channels: 4 } }).png({ compressionLevel: 9 }).toFile(`src/assets/art/${name}.png`);
}
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(plates);
for (const n of names) { const t = Date.now(); await render(n); console.log(n, Date.now() - t, 'ms'); }
