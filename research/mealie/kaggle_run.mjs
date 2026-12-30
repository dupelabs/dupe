// Runs the Mealie notebook on Kaggle for several arms and seeds, then downloads each run's output.
//   node experiments/mealie-transfer/kaggle_run.mjs repaired:1 first:1 repaired:2 first:2
// Needs a Kaggle API token in ~/.kaggle (kaggle.json or access_token); it is mounted read-only, never printed.
// Safe to stop and start again: runs already pushed are not pushed twice, outputs already downloaded are kept.
// At most MAX_AT_ONCE notebooks run at the same time (Kaggle limits GPU sessions).
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const HERE = path.dirname(new URL(import.meta.url).pathname).replace(/^\/([A-Z]:)/, "$1");
const NOTEBOOK = path.join(HERE, "kaggle_mealie.ipynb");
const WORK = path.join(HERE, "kaggle");             // one folder per run: notebook copy + metadata
const RESULTS = path.join(HERE, "results");
const STATE = path.join(WORK, "state.json");
const TOKEN_DIR = path.join(process.env.USERPROFILE || process.env.HOME, ".kaggle");
const MAX_AT_ONCE = 2;   // Kaggle allows two GPU sessions at once and refuses a third push
const POLL_MINUTES = 5;
const IMAGE = "dupe-kaggle-cli";

const runs = process.argv.slice(2).map((s) => { const [arm, seed] = s.split(":"); return { arm, seed: Number(seed) }; });
if (!runs.length || runs.some((r) => !["repaired", "first", "planted"].includes(r.arm) || !Number.isInteger(r.seed)))
  throw new Error("usage: kaggle_run.mjs repaired:1 first:1 planted:0 ...");

function kaggle(args, mount) {
  const vols = ["-v", `${TOKEN_DIR}:/root/.kaggle:ro`];
  if (mount) vols.push("-v", `${mount}:/x`);
  return execFileSync("docker", ["run", "--rm", ...vols, "-w", "/x", IMAGE, "kaggle", ...args],
    { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], maxBuffer: 512 * 1024 * 1024 });  // downloads print a lot of progress
}

function ensureImage() {
  try { execFileSync("docker", ["image", "inspect", IMAGE], { stdio: "ignore" }); return; } catch {}
  console.log("building the Kaggle CLI image (once)");
  execFileSync("docker", ["build", "-t", IMAGE, "-"], { input: "FROM python:3.12-slim\nRUN pip install -q kaggle==2.2.6\n", stdio: ["pipe", "inherit", "inherit"] });
}

function user() {
  const out = kaggle(["config", "view"]);
  const m = out.match(/username:\s*(\S+)/);
  if (!m) throw new Error("no Kaggle username: is the token in " + TOKEN_DIR + "?");
  return m[1];
}

const state = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, "utf8")) : {};
const save = () => fs.writeFileSync(STATE, JSON.stringify(state, null, 1));
const tag = (r) => `${r.arm}_s${r.seed}`;

function prepare(r, owner) {
  const dir = path.join(WORK, tag(r));
  fs.mkdirSync(dir, { recursive: true });
  const nb = JSON.parse(fs.readFileSync(NOTEBOOK, "utf8"));
  const cell = nb.cells[1];
  let src = [].concat(cell.source).join("");
  src = src.replace(/^ARM = "[a-z]+"/m, `ARM = "${r.arm}"`).replace(/^SEED = \d+/m, `SEED = ${r.seed}`);
  if (!src.includes(`ARM = "${r.arm}"`) || !src.includes(`SEED = ${r.seed}`)) throw new Error("could not set ARM/SEED");
  cell.source = src.split(/(?<=\n)/);
  fs.writeFileSync(path.join(dir, "run.ipynb"), JSON.stringify(nb, null, 1));
  const slug = `dupe-mealie-${r.arm}-s${r.seed}`;
  fs.writeFileSync(path.join(dir, "kernel-metadata.json"), JSON.stringify({
    id: `${owner}/${slug}`, title: slug, code_file: "run.ipynb", language: "python", kernel_type: "notebook",
    is_private: true, enable_gpu: true, enable_internet: true, dataset_sources: [], competition_sources: [], kernel_sources: [],
  }, null, 1));
  return { dir, ref: `${owner}/${slug}` };
}

function status(ref) {
  const out = kaggle(["kernels", "status", ref]);
  const m = out.match(/status "?([A-Za-z_.]+)"?/i) || out.match(/(complete|running|queued|error|cancel\w*)/i);
  return (m ? m[1] : out.trim()).toLowerCase().replace(/^kernelworkerstatus\./, "");
}

function download(r, ref) {
  const out = path.join(RESULTS, tag(r));
  fs.mkdirSync(out, { recursive: true });
  kaggle(["kernels", "output", ref, "-p", "/x", "-q", "--file-pattern", "^[^/]+\\.(jsonl|tgz|log)$"], out);  // the runs and adapters, not the notebook's copy of the repo
  const files = fs.readdirSync(out);
  console.log(`${tag(r)}: downloaded ${files.join(", ")}`);
}

// Before anything goes to a GPU: the notebook must install the frozen commit (not the latest code), and that install must
// run one real practice task. A broken install then fails here in minutes, not on Kaggle overnight (28 Dec: it did).
function preflight() {
  const nb = JSON.parse(fs.readFileSync(NOTEBOOK, "utf8"));
  const commit = [].concat(nb.cells[1].source).join("").match(/^COMMIT = "([0-9a-f]{40})"/m)?.[1];
  const setup = [].concat(nb.cells[2].source).join("");
  const order = [setup.indexOf("checkout -q " + commit), setup.indexOf("pip install -q -e .")];
  if (!commit || order[0] < 0 || order[1] < 0 || order[0] > order[1])
    throw new Error("preflight: the notebook must check out COMMIT before `pip install -e .`; nothing was pushed");
  // the planted arm (experiments/mealie-fidelity) takes one file from a later commit; the notebook must fetch it before installing
  const planted = setup.match(/^git -C \/kaggle\/working\/dupe (show [0-9a-f]{40}:apps\/mealie\/dupe_planted\.py) > \S+/m);
  if (!planted || setup.indexOf(planted[0]) > order[1]) throw new Error("preflight: the notebook must fetch dupe_planted.py before installing; nothing was pushed");
  console.log("preflight: installing commit", commit.slice(0, 7), "the notebook's way and running one practice task on each copy...");
  const script = [
    "set -e", "git clone -q https://github.com/dupelabs/dupe /w", `git -C /w checkout -q ${commit}`,
    `git -C /w ${planted[1]} > /w/apps/mealie/dupe_planted.py`,
    "pip install -q -e /w >/dev/null 2>&1", "cd /w", "dupe --help >/dev/null",
    ...["dupe", "dupe_first", "dupe_planted"].map((c) => `dupe practice mealie --part practice --limit 1 --copy apps/mealie/${c}.py --out /tmp/${c}.jsonl | tail -2`),
  ].join(" && ");
  const out = execFileSync("docker", ["run", "--rm", "-v", "dupe_preflight_pip:/root/.cache/pip", "python:3.12", "bash", "-c", script],
    { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], maxBuffer: 64 * 1024 * 1024 });
  if ((out.match(/1 of 1 passed/g) || []).length !== 3) throw new Error("preflight: a practice task did not pass:\n" + out);
  console.log("preflight passed on all three copies");
}

function why(r, ref) {  // a failed run: fetch its log and show the error, so nobody has to go looking
  const out = path.join(RESULTS, tag(r));
  fs.mkdirSync(out, { recursive: true });
  try { kaggle(["kernels", "output", ref, "-p", "/x", "-q", "--file-pattern", "^[^/]+\\.log$"], out); } catch {}
  const log = fs.readdirSync(out).filter((n) => n.startsWith("dupe-mealie")).map((n) => fs.readFileSync(path.join(out, n), "utf8")).join("");
  let text = log; try { text = JSON.parse(log).map((x) => x.data || "").join(""); } catch {}
  const errors = text.split("\n").filter((l) => /Error:|Exception:|Traceback/.test(l)).slice(-3);
  console.log(`${tag(r)} error, from its log:\n  ${errors.join("\n  ") || "(no error line found; see " + out + ")"}`);
}

ensureImage();
const owner = process.env.KAGGLE_USER || user();
console.log("Kaggle user", owner, "| runs:", runs.map(tag).join(", "));

let checked = false;
for (;;) {
  for (const r of runs) {
    const s = (state[tag(r)] ??= { phase: "waiting" });
    if (s.phase === "running") {
      let st;
      try { st = status(s.ref); } catch (e) { console.log(tag(r), "status check failed, will retry:", e.message.split("\n")[0]); continue; }
      if (st !== s.last) console.log(new Date().toISOString().slice(11, 16), tag(r), st);
      s.last = st;
      if (st === "complete") { download(r, s.ref); s.phase = "done"; }
      else if (st.startsWith("cancel") && (s.tries ?? 1) < 3) { s.phase = "waiting"; s.tries = (s.tries ?? 1) + 1; console.log(`${tag(r)} was cancelled by Kaggle; it will be pushed again`); }
      else if (st === "error" || st.startsWith("cancel")) {
        s.phase = "failed"; console.log(`${tag(r)} FAILED: https://www.kaggle.com/code/${s.ref}`);
        if (st === "error") why(r, s.ref);
      }
      save();
    }
  }
  for (const r of runs) {
    const s = state[tag(r)];
    if (s.phase !== "waiting" || runs.filter((x) => state[tag(x)].phase === "running").length >= MAX_AT_ONCE) continue;
    if (!checked) { preflight(); checked = true; }
    const { dir, ref } = prepare(r, owner);
    console.log(new Date().toISOString().slice(11, 16), "pushing", ref);
    let out;
    try { out = kaggle(["kernels", "push", "-p", "/x", "--accelerator", "NvidiaTeslaT4"], dir); }
    catch (e) { console.log(tag(r), "push refused, will try again:", String(e.stderr || e.message).trim().split("\n").pop()); continue; }
    console.log(out.trim().split("\n").slice(-1)[0]);
    Object.assign(s, { phase: "running", ref, pushed: new Date().toISOString() });
    save();
  }
  if (runs.every((r) => ["done", "failed"].includes(state[tag(r)].phase))) break;
  await new Promise((ok) => setTimeout(ok, POLL_MINUTES * 60_000));
}
console.log("all runs finished:", runs.map((r) => `${tag(r)} ${state[tag(r)].phase}`).join(", "));
