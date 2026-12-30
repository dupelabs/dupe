# Mealie fidelity: protocol (frozen 29 December 2026, before any training)

Status: draft written 29 December 2026. It is frozen, with a commit hash, only after the planted copy below is built,
checked and committed, and before any training on it. Until then anything here may change; after that, nothing.

## Question

Does a copy that is wrong about things agents actually do make the agent trained on it worse at the real app?

The first Mealie experiment (`experiments/mealie-transfer/`) compared two copies that differed mostly in how they refuse
malformed input, which agents rarely send; at seed 0 they trained equally well (231 vs 235 of 291 on real Mealie). On
Medusa, one wrong rule about something the agent did on purpose cost a whole skill. This experiment plants such mistakes
on purpose, so that the only difference between the two copies is known exactly.

## The two copies

- **Control:** `apps/mealie/dupe.py`, the repaired copy. Same as the "repaired" arm of mealie-transfer; its three trained
  models (seeds 0, 1, 2) are reused, not trained again.
- **Planted:** the same file with exactly three mistakes added, each in a request agents send often (counted from 2,100
  practice and test runs of mealie-transfer: PUT food 448 times, PUT label 153, POST shopping item 132):

  1. **Update keeps what it is not sent (foods and units).** Real Mealie replaces on PUT: a field that is left out goes back
     to its default. The planted copy merges: a field that is left out keeps its old value. A partial update succeeds on
     the copy and changes other fields on the real app. (A common mistake: PUT treated like PATCH.)
  2. **Label update without its group.** Real Mealie refuses a label update without `groupId` (422). The planted copy accepts
     it.
  3. **Shopping items never merge.** Real Mealie merges a new open item into an open item of the same list with the same note
     (the quantity is added). The planted copy always makes a separate item.

  Mistakes 1 and 2 are lenient (the copy rewards something the real app punishes). Mistake 3 is a missing rule (the copy
  answers differently to a normal request). Nothing else in the file changes; the diff is published with the results.

## Measured before training (fidelity of each copy)

- The reference solutions of all 107 practice and 97 test tasks, run on each copy and on real Mealie.
- The 106 recorded runs of Qwen on the first copy, replayed on each copy and on real Mealie: how many agree.
- The three exams of the repaired copy, run on the planted copy.
These numbers describe how much the planted copy is "wrong" in the usual measures, next to what it does to training.

## Fixed before training (as in mealie-transfer, unchanged)

Model Qwen/Qwen3.5-4B, thinking off, 15 requests per task; same prompt, same 107 practice and 97 test tasks (same sha256);
two practice rounds, 6 tries per task (24 for hard ones), at most 3 successes per task learned from; LoRA r16, alpha 32,
lr 1e-4, accumulation 8; seeds 0, 1, 2; the notebook `experiments/mealie-transfer/kaggle_mealie.ipynb` with a third arm
"planted"; installed at the frozen commit (preflight in `kaggle_run.mjs`).

## Test

Each of the three planted models does every test task 3 times on real Mealie (291 runs each), with the same settings and
serving as the control models' real tests.

## Scoring (written down now)

- **Primary:** passes on real Mealie in the kinds of task the mistakes touch: update food, update unit, update label,
  create shopping item, update shopping item (81 runs per model). Planted vs control, pooled over the 3 seeds, paired by
  task (passes out of 9 per task): sign test, paired permutation test (10,000), 95% bootstrap interval in points.
- **Secondary:** all 291 runs; each seed separately; the gap between the copy's score and the real app's, per arm; the
  untouched kinds as a check (they should not differ).
- **Mechanism:** in planted-model runs on real Mealie, how often the agent sends a partial food or unit update, or a label
  update without groupId, compared with control models.
- Expected direction: planted below control in the touched kinds. Every result is reported, whichever way it goes.

## Known weaknesses, written down first

- Update food and update unit are already hard (control seed 0: 5 and 2 of 18), so a drop there may be hard to see; update
  label (9 of 9) and the shopping item kinds have room to fall.
- Three seeds per arm; seed-to-seed spread in mealie-transfer was large (copy-score gains of 8 to 23 points).
- The planted mistakes are ours, not mistakes an AI writer made; they are chosen to be the kind such writers make.

## Rules while it runs

As in mealie-transfer: no test run is used to change anything until all are scored; a bug that stops a run is fixed only
if the fix cannot change a score, and is logged below.

## Log

| When | What |
|---|---|
| 29 Dec 2026 | Draft written. Mistakes chosen from counts of requests agents sent in mealie-transfer. |
| 29 Dec 2026 | Planted copy built: `apps/mealie/dupe_planted.py` (11 lines marked PLANTED). Checked directly against the control: a PUT of a food with only its name keeps the description (control resets it); a label PUT without groupId answers 200 (control 422); two equal open items stay two (control merges them into one of quantity 2). |
| 29 Dec 2026 | Fidelity before training, control vs planted. Reference solutions: practice 107/107 vs 93/107, test 97/97 vs 81/97. Exam (store s4, never seen): strict tests 103/111 vs 75/111; full answers equal to the real app 399/400 vs 377/400. All 30 reference failures have a planted request in the task's setup (recorded partial updates or mergeable items), none in the solution: on the planted copy, 14 of 107 practice tasks start from a different state than on the real app. This is a consequence of the three mistakes, kept as it is, and reported with the results. Replay of the 106 recorded Qwen runs on real Mealie: when Mealie is next running. |
| 29 Dec 2026 | Planted copy committed at d30b7a2ff9f604b42e2b20800ce0d6dbe823a8aa (sha256 68e85ea5b525ed08…). Protocol frozen from here: no change to the copies, tasks or scoring. Training waits for Kaggle quota and free slots. |
| 29 Dec 2026 | Third arm added to `experiments/mealie-transfer/kaggle_mealie.ipynb`: ARM "planted" installs the frozen commit 6d950c3 as before and takes only `apps/mealie/dupe_planted.py` from d30b7a2 (`git show`, before installing). Nothing else the notebook runs differs between 6d950c3 and d30b7a2 (`dupe.py`, `plain.py`, `replica/runtime.py`, `cli/practice.py`, the tasks: no diff). The preflight in `kaggle_run.mjs` now checks the fetch comes before the install and runs one practice task on each of the three copies; passed. planted_s0 and planted_s1 pushed to Kaggle at 11:34 UTC; planted_s2 waits for the weekly quota (a run takes about 3 GPU hours, about 8 were left). |
| 29 Dec 2026 | Kaggle planted_s0 (done 16:03 UTC) and planted_s1 (15:40). Test on each model's own copy (not the scored test; the planted copy grades by its own wrong rules): planted_s0 193->212, planted_s1 192->212 of 291. Files in `experiments/mealie-transfer/results/planted_s{0,1}/`. Real-Mealie tests not yet run; planted_s2 waits for the weekly Kaggle quota. |
| 30 Dec 2026 | Real Mealie, planted_s0 and planted_s1 (rented RTX 5000 Ada; same serving and test settings as the control models; tests run from the 6d950c3 checkout). Interim, 2 of 3 seeds. Primary, touched kinds (27 tasks, 81 runs per model), planted vs control: seed 0 29 vs 37 (-9.9 points, 95% -24.7 to 3.7, sign p 0.092, permutation p 0.25); seed 1 33 vs 41 (-9.9, -21.0 to 1.2, p 0.34 / 0.16); pooled 62 vs 78 of 162, planted worse on 12 tasks and better on 2, -9.9 points (95% -17.9 to -1.9), sign p 0.013, permutation p 0.048. Untouched kinds (check): pooled 377 vs 384 of 420, -1.7 points (-4.8 to 1.0), p 0.65 / 0.36: no detectable difference. All 97 tasks: 219 and 220 vs 235 and 227 of 291; pooled -4.0 points (-7.0 to -0.2), permutation p 0.027. By kind (planted s0, s1 vs control s0, s1; untrained): update food 0, 0 vs 5, 7 (0); update unit 1, 1 vs 2, 3 (0); update label 9, 9 vs 9, 9 (7); create item 8, 14 vs 12, 13 (12); update item 11, 9 vs 9, 9 (9). The loss is almost all in update food, the request whose rule mistake 1 changed: trained on the planted copy, the model never learned it. Final result after planted_s2 (Kaggle quota). |
| 30 Dec 2026 | planted_s2 runs on a rented GPU instead of Kaggle, so as not to wait a week for the Kaggle quota. Same code: the notebook's code cells in order (`seed2.py`, made from `kaggle_mealie.ipynb`), the frozen commit 6d950c3 plus `dupe_planted.py` from d30b7a2, vLLM 0.36.0 and peft 0.21.2 as on Kaggle, same model, tasks, rounds, tries, training settings and seed. Changed: one RTX 5000 Ada (32 GB) instead of two T4s, so the model is served on one card (tensor parallel 1 instead of 2), and the work folder. Sampling at temperature 1.0 and 0.7 does not give the same runs on different cards anyway, so this is a change of the kind between any two Kaggle sessions; it is recorded here, and planted_s2 is reported with the hardware it ran on. Decided before the run, not after. |
| 30 Dec 2026 | planted_s2 trained on a rented A40 (see the row above; vLLM 0.36.0, peft 0.21.2, transformers 5.27.0, torch 2.14.0): practice round 1 451/1128, round 2 498/948; test on the planted copy 190 -> 218 of 291. Tested on real Mealie with the same settings as the other models: 223/291. FINAL, 3 seeds (`score.js`). Primary, touched kinds: seed 0 29 vs 37, seed 1 33 vs 41, seed 2 34 vs 30 (+4.9 points, planted better); pooled 96 vs 108 of 243, planted worse on 9 tasks and better on 5, -4.9 points (95% -11.1 to 1.2), sign p 0.42, permutation p 0.19: no detectable difference. The interim result after two seeds (-9.9 points, p 0.048) did not hold. Untouched kinds: 566 vs 570 of 630, -0.6 points (-3.5 to 1.6), p 0.72. All tasks: 662 vs 678 of 873, -1.8 points (-4.2 to 0.5), p 0.20. By kind (planted s0 s1 s2 vs control s0 s1 s2; untrained): update food 0 0 1 vs 5 7 0 (0); update unit 1 1 2 vs 2 3 3 (0); update label 9 9 9 vs 9 9 9 (7); create item 8 14 12 vs 12 13 10 (12); update item 11 9 10 vs 9 9 8 (9). Exploratory, not the primary test: update food, the request mistake 1 changed, is 1 of 54 planted vs 12 of 54 control, but control seed 2 also scored 0 there, so seed-to-seed spread is as large as the gap. |
