// Planted vs control on real Mealie, as PROTOCOL.md scores it. Primary: the five kinds the planted mistakes touch,
// pooled over seeds, paired by task (passes out of 3 x seeds): sign test, permutation (10,000), bootstrap 95% interval.
//   node experiments/mealie-fidelity/score.js
const fs = require("fs");
const R = "experiments/mealie-transfer/results/real/";
const kind = {}; fs.readFileSync("apps/mealie/practice/tasks-test.jsonl", "utf8").trim().split("\n").map(JSON.parse).forEach((t) => kind[t.id] = t.reference.label);
const TOUCHED = new Set(["update_food", "update_unit", "update_label", "create_item", "update_item"]);
const load = (tag) => fs.readFileSync(R + `test_real_${tag}.jsonl`, "utf8").trim().split("\n").map(JSON.parse);
const per = (runs, keep) => { const m = {}; runs.forEach((r) => { if (keep(kind[r.task])) m[r.task] = (m[r.task] || 0) + (r.passed ? 1 : 0); }); return m; };
let s; const rnd = () => (s = (s * 1103515245 + 12345) % 2147483648) / 2147483648;
function compare(name, seeds, keep) {
  const A = {}, B = {};
  for (const k of seeds) { const a = per(load(`planted_s${k}`), keep), b = per(load(`repaired_s${k}`), keep); for (const t in a) { A[t] = (A[t] || 0) + a[t]; B[t] = (B[t] || 0) + (b[t] || 0); } }
  const T = Object.keys(A), d = T.map((t) => A[t] - B[t]), n = T.length, sum = d.reduce((x, y) => x + y, 0), tries = 3 * seeds.length;
  const up = d.filter((x) => x > 0).length, dn = d.filter((x) => x < 0).length, m = up + dn;
  const C = (n, k) => { let r = 1; for (let i = 1; i <= k; i++) r = r * (n - k + i) / i; return r; };
  let tail = 0; for (let k = 0; k <= Math.min(up, dn); k++) tail += C(m, k); const sign = m ? Math.min(1, 2 * tail / 2 ** m) : 1;
  s = 12345; let ex = 0; for (let i = 0; i < 10000; i++) { let t = 0; for (const x of d) t += rnd() < .5 ? x : -x; if (Math.abs(t) >= Math.abs(sum)) ex++; }
  const bs = []; for (let i = 0; i < 10000; i++) { let t = 0; for (let j = 0; j < n; j++) t += d[Math.floor(rnd() * n)]; bs.push(100 * t / (tries * n)); } bs.sort((a, b) => a - b);
  const pa = T.reduce((x, t) => x + A[t], 0), pb = T.reduce((x, t) => x + B[t], 0);
  console.log(`${name.padEnd(16)} planted ${pa} vs control ${pb} of ${tries * n}; worse on ${dn} tasks, better on ${up}; ` +
    `${(100 * sum / (tries * n)).toFixed(1)} points (95% ${bs[250].toFixed(1)} to ${bs[9749].toFixed(1)}); sign p ${sign.toPrecision(2)}, permutation p ${((ex + 1) / 10001).toPrecision(2)}`);
}
const sets = [["TOUCHED kinds (primary)", (k) => TOUCHED.has(k)], ["untouched kinds (check)", (k) => !TOUCHED.has(k)], ["all 97 tasks", () => true]];
for (const [label, keep] of sets) {
  console.log("\n== " + label);
  for (const k of [0, 1, 2]) compare(`  seed ${k}`, [k], keep);
  compare("  3 seeds pooled", [0, 1, 2], keep);
}
console.log("\n== per touched kind, passes: planted s0 s1 s2 | control s0 s1 s2 | untrained  (of 18, update label of 9)");
for (const k of TOUCHED) {
  const c = (tag) => load(tag).filter((r) => kind[r.task] === k && r.passed).length;
  console.log(`  ${k.padEnd(12)} ${[0, 1, 2].map((i) => c(`planted_s${i}`)).join(" ")} | ${[0, 1, 2].map((i) => c(`repaired_s${i}`)).join(" ")} | ${c("base")}`);
}
