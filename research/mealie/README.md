# The Mealie studies: protocols, notebook and every run

This folder holds what we need to check the two Mealie studies on [dupelabs.dev](https://dupelabs.dev/research/practice-on-mealie):
the protocols as they were frozen before training, the notebook that trained every model, and every practice and test run,
one JSON line per run.

The first study asks whether a model that practises on an AI-written copy of Mealie gets better at the real Mealie, and
whether a more faithful copy trains it better. Its protocol is `transfer-protocol.md`, frozen at commit 6d950c3 before any
training. The second asks whether a copy that is wrong about things agents actually do makes training worse. We planted three
mistakes in the repaired copy on purpose (`apps/mealie/dupe_planted.py`); its protocol is `fidelity-protocol.md`, frozen at
commit d30b7a2. Each protocol ends with a dated log of everything that happened while it ran, failures included.

Training ran on Kaggle with `kaggle_mealie.ipynb`; `kaggle_run.mjs` pushed one notebook per copy and seed, after a preflight
that installs the frozen commit the notebook's way and runs one practice task on each copy. The notebook installs the frozen
commit, not the latest code.

`runs/<copy>_s<seed>/` has, for each model, both practice rounds on its copy (`played_r1`, `played_r2`) and the test on its
copy before and after practice (`test_before`, `test_after`). These copy tests are not the result: a copy grades by its own
rules. `real/` has the test that counts, each model on the real Mealie (v3.33.0), 97 test tasks three times each, with
`test_real_base` for the untrained model. `real/paired.js` gives the paired statistics in the protocols:

    node research/mealie/real/paired.js <(gunzip -c research/mealie/real/test_real_first_s0.jsonl.gz) <(gunzip -c research/mealie/real/test_real_base.jsonl.gz)

`fidelity/` has the reference solutions of every practice and test task played on the planted copy, and `score.js`, which recomputes the planted-mistakes result from `real/` (run it from the repository root after unzipping the runs). The trained LoRA
adapters are not here (about 120 MB each); ask us if you want them.
