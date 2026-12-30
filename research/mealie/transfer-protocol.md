# Mealie transfer: protocol (frozen 27 December 2026, before any training)

## Questions

1. **Transfer.** Does practice on an AI-built copy of Mealie make a small model pass more tasks on real Mealie?
2. **Fidelity.** Does practice on a more faithful copy help more? The main research question:
   *does improving a software copy's fidelity improve the agent trained inside it, when it is deployed against the real software?*

## What is compared

| Arm | Copy practised on | Fidelity, measured before training |
|---|---|---|
| untrained | none | |
| first | `apps/mealie/dupe_first.py`, the copy as first built | exams 103/111, 98/99. Qwen's 106 practice runs replayed on real Mealie: 89 the same |
| repaired | `apps/mealie/dupe.py`, repaired from the 17 runs that disagreed | exams 103/111, 98/99, 88/92. The same 106 runs: 106 the same |

The two copies differ only in what the repair from practice runs changed: input validation (422 for malformed IDs, missing or
wrong-type fields), the list pages for lists and labels, and a list's updated time.

## Fixed before training (no change after this commit)

Code, copies and tasks: commit `6d950c3f4f915396e7ee48eb1b474a0f0bd5d31b` of github.com/dupelabs/dupe.

- **Model:** `Qwen/Qwen3.5-4B`, thinking off (`enable_thinking: false`), max 1,024 tokens per reply.
- **Prompt:** `dupe.practice.env.system_prompt` and `task_prompt` as in this commit. Answers shortened to 2,500 characters.
- **Steps:** 15 replies per task (`--max-steps 15`).
- **Practice tasks:** `apps/mealie/practice/tasks-practice.jsonl`, 107 tasks, 18 kinds, from stores s1–s3.
  sha256 `f27a5c17eaa641396ec20df54b6c6be50e99043a3e32dd932636b61616a68c92`.
- **Test tasks:** `apps/mealie/practice/tasks-test.jsonl`, 97 tasks, 18 kinds, from the three exam recordings of store s4,
  never practised on. sha256 `a5091e40f4655be43bbb1d611eecbd6c75013573acf49423865ab581f65871e6`.
  Reference solutions (the request the real app was sent): 107/107 and 97/97 on each copy; on real Mealie see the log.
- **Copies:** `dupe.py` sha256 `c3c83ef9…0540ff`, `dupe_first.py` sha256 `b44aa56f…84792a67d5ccb3`.
- **Practice (as for Medusa, run 3):** 2 rounds. Each round, 6 attempts per practice task at temperature 1.0; tasks with fewer
  than 2 successes get 24 attempts. At most 3 different successes per task are learned from. LoRA r 16, alpha 32,
  dropout 0.05, all linear layers, 4-bit base, lr 1e-4, accumulation 8, one pass. Round 2 is played by the round-1 model and
  trained on the successes of both rounds, from the base model.
- **Seeds:** 0 for both arms first; 1 and 2 if Kaggle time allows. A seed sets the order of training data and the training
  run's random numbers.
- **Test:** every model (untrained, first, repaired) does each test task 3 times on **real Mealie**, temperature 0.7: 291 runs.
  Also on each copy, as a secondary number.

## Scoring

- **Primary:** passes on real Mealie, of 291, for each arm.
- **Paired by task:** passes out of 3 per task. Arm vs untrained, and repaired vs first: sign test over tasks that differ,
  a paired permutation test (10,000), and a 95% bootstrap interval of the difference in points.
- **Secondary:** gap between pass rate on the copy and on real Mealie, per arm (does the copy predict the real app?);
  results per kind of request.
- Everything is reported, whichever way it goes.

## Rules while it runs

- Test runs are not used to repair a copy, change tasks or tune anything until all arms are scored.
- The copies, tasks, prompt and settings above stay as they are. A bug that stops the run is fixed only if the fix cannot
  change a score, and is written in the log.

## Log

| When | What |
|---|---|
| 27 Dec 2026 | Before freezing: the check counted a change to one of two identical rows (twins) as wrong when the other twin was changed; twins now share one name in the check (reference on real Mealie had failed 1 test task for this). Test tasks now also come from the third exam recording of s4 (97, was 83). |
| 27 Dec 2026 | Protocol written and frozen at commit `6d950c3`. Reference solutions: 97/97 test tasks pass on real Mealie. |
| 28 Dec 2026 | Kaggle repaired_s0 done. Practice on copy: round 1 482/1056, round 2 549/840. Test on the copy (not the scored test): before 188/291 (64.6%), after 242/291 (83.2%); per task 31 better, 3 worse, 63 same. Files in `results/repaired_s0/`. |
| 28 Dec 2026 | Real Mealie, repaired_s0 vs untrained (a rented A40; A5000s out of stock; first Community A5000 had CUDA 12.4, deleted unused). Untrained 189/291 (64.9%), repaired_s0 235/291 (80.8%); per task 32 better, 4 worse, 61 same; +15.8 points (95% interval 8.2 to 22.3); sign test p = 1.9e-6, permutation p = 1e-4 (floor). Copy vs real for repaired_s0: 242 vs 235. Untrained served with --gpu-memory-utilization 0.5 --max-num-seqs 16 (0.42 left no KV cache); sampling settings unchanged. Files: `results/real/`, `results/real/paired.js`. |
| 28 Dec 2026 | first_s0 stopped in round-2 training: CUDA out of memory (one run with ~2,700 reply tokens; the loss built all word scores at once, 2.5 GB). Fix that cannot change a score: the same mean loss computed in chunks of 512 reply tokens with recomputation in the backward pass. (A first try also set expandable_segments, which stopped the vLLM server from starting; removed.) Same data, same examples; only float rounding can differ. Applied to the notebook for the first arm and all later runs; repaired_s0 was trained before this fix. |
| 28 Dec 2026 | Real Mealie, first_s0 (a rented A40; same serving settings as repaired_s0): 231/291 (79.4%). first vs untrained: 29 better, 6 worse, +14.4 points (6.9 to 21.0), sign p = 1.2e-4. repaired vs first: 235 vs 231, 10 better, 5 worse, 82 same, +1.4 points (-2.7 to 5.2), sign p = 0.30, permutation p = 0.61: no detectable difference at seed 0. Largest per-kind gap: create_unit 13 vs 17/18. Seeds 1 and 2 pushed to Kaggle by `kaggle_run.mjs`. |
| 29 Dec 2026 | repaired_s1 and first_s2 stopped at their first step: the notebook installed the latest Dupe before checking out the frozen commit, and commit d0159b8 had changed the `dupe` entry point. Fix that cannot change a score: the notebook now checks out 6d950c3 before installing. Both runs pushed again. |
| 29 Dec 2026 | Kaggle done for all seeds (repaired_s1 and first_s2 re-run with the install fix). Test on the copy, before -> after: first_s1 180->213, first_s2 170->227, repaired_s1 188->222, repaired_s2 183->207 (of 291; each arm on its own copy). Real-Mealie tests of these four models still to do. |
| 29 Dec 2026 | Real Mealie, all seeds (tests run from a checkout of 6d950c3; a rented RTX 5000 Ada). Per seed, of 291 (untrained 189): first 231 / 223 / 236, repaired 235 / 227 / 216. Every model beats untrained (first +14.4/+11.7/+16.2; repaired +15.8/+13.1/+9.3 points, all p < 0.02). Repaired vs first per seed: +1.4 (p 0.30), +1.4 (p 1.0), -6.9 points (p 0.0005, repaired worse). Pooled over 3 seeds (passes out of 9 per task): repaired 678 vs first 690 of 873, -1.4 points (95% -4.0 to 0.9), sign p 0.41, permutation p 0.32: no detectable difference. Transfer pooled: repaired +12.7 (5.7 to 18.7), first +14.1 (7.8 to 19.7) points vs untrained, permutation p 0.0001 each. |
