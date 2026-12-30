<p align="center">
  <img src="assets/banner.png" alt="Dupe Labs: a mountain range at night above its reflection in green" width="100%">
</p>

<h1 align="center">Dupe</h1>

<p align="center">
  <b>Fast, verified simulations of real software for training and evaluating AI agents.</b>
</p>

<p align="center">
  <a href="https://dupelabs.dev"><img src="https://img.shields.io/badge/website-dupelabs.dev-16161a" alt="Website: dupelabs.dev"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-187a4f" alt="License: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-16161a" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/interface-Gymnasium-16161a" alt="Gymnasium interface">
  <img src="https://img.shields.io/badge/status-early%20development-5b5c62" alt="Status: early development">
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#results">Results</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#limitations">Limitations</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

---

AI agents now issue refunds, change orders and update accounts. They need to practice thousands of times before they
touch a live system, and a simulation that is *slightly* wrong teaches the wrong habits.

Dupe builds an in-memory copy (a "dupe") of a real application and **measures how closely it matches the original**,
using the real application as the judge.

- **Verified.** In a 1,050-trajectory test, a frozen dupe gave the same pass/fail verdict as the real app 99.9% of the time.
- **Fast.** About 1,900 steps per second in one process, with resets in about 0.1 ms. On the same episodes that is roughly
  300x faster than the real app.
- **Built by an AI.** An AI model wrote dupes of three real apps from recordings alone. On stores it had never seen, all 1,300
  answers were identical to the real app's. [Check it yourself](#dupes-written-by-an-ai).
- **Realistic.** Responses are full Medusa objects, not stubs: 98.9% of bodies matched the real app in every value on
  recordings the dupe had never seen.
- **Reproducible.** Every episode starts from the same state, and the same seed gives the same IDs and timestamps.
- **Standard interface.** Gymnasium `reset` / `step`, or HTTP for any agent in any language.
- **Ready to use.** 176 tasks with rewards checked against the final state, not against a model's opinion.

Dupe is developed by **Dupe Labs**, an AI lab working on environments that agents can be trusted to learn from.

## Why fidelity matters

In [Medusa](https://github.com/medusajs/medusa), an open-source commerce platform, cancelling a paid order **refunds
the customer automatically**. A simulation that misses this teaches the agent to refund manually as well, so in
production the customer is refunded twice.

| Where agents practice | Behaves like the real app? | Fast to reset? | Easy to run in parallel? |
|---|---|---|---|
| Staging environment | Yes | No | No |
| Hand-written mocks | Unchecked | Yes | Yes |
| LLM-generated tool responses | Unchecked | Yes | Yes |
| **Dupe** | **Measured** | **Yes** | **Yes** |

## Quickstart

You need Docker and git. The simulation runs on its own; the real application is not required.

```bash
git clone https://github.com/dupelabs/dupe && cd dupe
docker compose -f docker-compose.dev.yml run --rm dev uv run --extra dev python
```

```python
import json
from dupe.envs import DupeEnv

env = DupeEnv("refund_damaged_item")
obs, info = env.reset(seed=0)
print(json.loads(obs)["task"])          # the goal, in plain English

obs, reward, terminated, truncated, info = env.step(json.dumps(
    {"method": "POST", "path": "/admin/payments/{p1}/capture", "body": {}}))
print(json.loads(obs)["last_response"]) # {'status': 200, ...}

obs, reward, terminated, truncated, info = env.step('{"done": true}')
print(reward)                           # 0.0: the refund and the return are still missing
```

Serve episodes over HTTP instead:

```bash
docker compose -f docker-compose.dev.yml run --rm -p 8765:8765 dev uv run --extra dev dupe serve-env
```

```bash
curl -X POST localhost:8765/episodes -d '{"task": "refund_damaged_item"}'
```

<details>
<summary><b>Reproduce the checks against the real application</b></summary>

<br>

This boots Medusa 2.24.1 from zero, builds a seed state through real checkouts and runs the end-to-end checks.

```bash
git clone https://github.com/medusajs/dtc-starter apps/medusa/store
git -C apps/medusa/store checkout dc969e21f053bd373ded1628b06f10cb7ffbbb3f
bash scripts/e2e_medusa.sh --fresh
```

</details>

## Results

### Dupes written by an AI

**First round, written by Claude.** The `dupe` builder records a real app, choosing the requests that teach the most. The AI gets those recordings,
the starting data and the test results, and writes the dupe from an empty file. It was told to use nothing outside that folder, and its
commands were checked afterwards. It has no access to the app, its source code or its documentation.

The exam is a new store with other data, recorded from the real app, never shown to the writer and opened once:

| App | What it is | Full answers identical | Strict tests passed | Same exam before the repair round |
|---|---|---|---|---|
| [listmonk](https://github.com/knadh/listmonk) 6.2.0 | Newsletters | **400/400** | 188/188 | no repair needed |
| [Vikunja](https://github.com/go-vikunja/vikunja) 2.9.1 | To-do lists | **400/400** | 225/225 | 174/225 |
| [Medusa](https://github.com/medusajs/medusa) 2.24.1 | Online shop | **500/500** | 340/353 | 64/362 |

| App | Recorded requests it learned from | Lines of code | Writing time | Tokens, about |
|---|---|---|---|---|
| listmonk | 1,500 | 408 | 3 min | 175,000 |
| Vikunja | 2,550 | 420 | 7 min | 211,000 |
| Medusa | 5,260 | 837 | 17 min | 256,000 |

*An answer is identical when every value matches, apart from generated times and random IDs. A strict test also compares the
status, the error and the changed database rows.*

**Second round, written by Codex (GPT-6.3 Astra)** with the new `dupe build` command, from new recordings. Medusa got a repair round; the other
two did not need one. A second exam on the same unseen stores also showed that the perfect scores above were too kind:

| Strict tests passed | Claude's dupe, first exam | Claude's dupe, second exam | Codex's dupe, first exam | Codex's dupe, second exam |
|---|---|---|---|---|
| listmonk | 188/188 | **158/182** | 188/188 | **182/182** |
| Vikunja | 225/225 | **195/215** | 222/225 | **212/215** |
| Medusa | 340/353 | **273/289** and **249/285** | 337/353 | **285/289** and **285/285** |

- **This does not compare the two models.** Each learned from its own recordings, and Codex's were better: our recorder had meanwhile
  learned to send lists with two entries.
- **listmonk, Claude:** all 24 misses are one rule. Adding people to lists fails when the same person or list is named twice. Neither its
  recordings nor its first exam had a list with two entries.
- **Vikunja, Claude:** all 20 misses are one rule. After a task is moved to another project, the dupe gives its number out again; the
  real app does not.
- **Vikunja, Codex:** all 3 misses are one rule. A deleted project inside an archived one cannot be restored, which its recordings never showed.
- **Medusa, first exam:** it was recorded with the fault in our database reader described below. The 16 tests Codex's dupe misses there come from
  two recordings. Recorded again with the reader fixed, both pass completely. Medusa therefore got two new exams.
- **Medusa, Claude:** 50 of the 52 misses in the new exams are in the database rows, around the deleted rows that Medusa leaves behind; its
  recordings showed those inconsistently. Of its full answers, 799 of 800 are right.
- **Medusa, Codex:** 798 of 800 full answers are right. One of the two wrong ones names the wrong product in an error. The other cannot be
  predicted: sent 15 times from the same start, real Medusa gave one error 10 times and another 5 times.
- `dupe build` therefore now gives every dupe two exams.

Run the exams yourself. They replay recordings, so no real app is needed:

```bash
docker compose -f docker-compose.dev.yml run --rm dev uv run --extra dev dupe exam vikunja   # or listmonk, medusa
# the ones by Codex: add  --dupe apps/vikunja/dupe_codex.py
```

- **Medusa's fourth exam** (`exam4.jsonl.gz`) checks captures of part of a payment, too much, or a word instead of a number. Practice on the
  dupe found that gap: Codex's first dupe ignored the amount (152 of 283 strict tests); repaired with `dupe build-more`, it passes 275
  (`apps/medusa/dupe_codex_more.py`). What practising on the repaired dupe did on real Medusa: https://dupelabs.dev/research/practice-on-a-copy/

- **A perfect score on familiar data means little.** Vikunja and Medusa first passed every hidden test on the stores they were
  trained on, then failed on a new one: Vikunja's dupe had to guess who a project is shared with, and Medusa's had never seen
  a decimal price. Each got recordings of that failure and one more round, and was then examined on yet another store.
- **Medusa's 13 missed tests** are one case. Medusa leaves a deleted row beside the live one, and our database reader picked the
  deleted one. On the real app the live row agrees with the dupe, but we count the tests as scored. Nine more tests were set
  aside because shortening the recording broke them; the dupe is right in the full recording.
- **What this does not show.** The dupes cover the 16 to 18 kinds of request we recorded, not whole apps. All three apps are open
  source, so the model may know them from training.

### Build one yourself

One command records the app, lets an AI write the dupe, tests it, has it repaired and examines it on a store the AI never saw.
With [Codex](https://developers.openai.com/codex/cli) as the writer it runs on your own Codex login, without an API key
(on Windows, use Git Bash):

```bash
bash apps/listmonk/setup.sh                # a fresh listmonk test copy; wipes an earlier one
DUPE="docker compose -f docker-compose.dev.yml run --rm dupe"
$DUPE app-base listmonk
for s in s1 s2 s3; do $DUPE seed-build listmonk $s; done
bash scripts/build_with_agent.sh codex listmonk  # records for about 20 minutes, then Codex writes; or: claude listmonk
```

If it stops, run the last line again and it goes on where it was. The result is in `builds/listmonk/`. Codex and Claude Code run on your own login; Claude Code is started without its built-in tools, settings or memory.

- **Only use test copies.** Recording wipes the app's database again and again. Apps that are not on your machine are refused.
- **Recordings go to the AI provider**, so fill the stores with made-up data.
- **The writer sees only its own folder.** The agent runs without shell, web search and plugins. The code it writes is tested in a container
  without network or keys.
- **Other writers:** `$DUPE build listmonk --model claude-opus-5-5` (or a Gemini model) uses your API key and stops at a cost limit.
  Any other coding agent can connect to `dupe build-tools`, an MCP server; switch off its shell and web access yourself.
- **Building the stores again changes `apps/listmonk/seeds/`**, and the published exam needs the original files. Bring them back with
  `git checkout apps/listmonk/seeds` when you are done.
- **Found a gap later?** Add the missing request to `apps/<app>/app.toml`, then `$DUPE build-more listmonk` and run the last line again:
  it records anew, repairs the dupe if the new recordings show a mistake, and adds an exam on the new requests.

### Your own app

A short guide is also on the website: [Try Dupe on your own app](https://dupelabs.dev/try/). If you get stuck, please
[open an issue](https://github.com/dupelabs/dupe/issues/new?template=onboarding.yml); every report so far has led to a fix.

Your app needs a JSON API with an OpenAPI (3.x) or Swagger (2.0) description. Dupe then works in one of two ways: with a
Postgres database it can reach and a test copy you run yourself (the most thorough), or, when it cannot reach the
database, through the app's own API alone (see *Without access to the database* below).
`dupe init` writes the app file from the description, the database and the app's own answers; `dupe app-stores` makes
the starting stores through your app's API and finds which tables change.

**Before you start: a test copy of your app.** Run it in Docker on this machine (see `apps/mealie/docker-compose.yml` for an
example), then check:

1. **It is a fresh install** you can wipe. Dupe restores its database over and over.
2. **Its Postgres is reachable** with a user that may create databases (the image's default `POSTGRES_USER` can).
3. **You can log in through the API**: a login request that returns a token, or a fixed API token made for an admin user.
4. **Its state is in Postgres**, or what it keeps elsewhere (Git repositories, uploads) can be cleared with one command. Then add
   a `[reset]` table to the app file right after `dupe init`, before `app-check` (see *State outside the database* below).

From the repository root (Git Bash on Windows):

```bash
DUPE="docker compose -f docker-compose.dev.yml run --rm dupe"
export MSYS_NO_PATHCONV=1                  # Git Bash on Windows: keep /paths as they are
# a fixed token: put DUPE_APP_TOKEN=... in ./.env (git-ignored); it stays out of app.toml
$DUPE init myapp --spec http://host.docker.internal:8080/openapi.json --url http://host.docker.internal:8080 \
  --dsn postgresql://user:pass@host.docker.internal:5432/postgres --db myapp \
  --include /orders --include /customers \
  --login-path /api/login --login-body '{"username": "test", "password": "test"}'   # or: --token-env DUPE_APP_TOKEN
$DUPE app-check myapp                      # does the running app agree with the file?
$DUPE app-base myapp                       # save the fresh install; every store starts from it
$DUPE app-stores myapp                     # 4 stores and the tables to watch (about a minute per request); READY or NOT READY
bash scripts/build_with_agent.sh claude myapp
```

- **`--spec` takes a URL or a file**, JSON or YAML. If your app does not serve its description, download it into `apps/` and pass the path.
- **Logins other than `Authorization: Bearer`:** `--header X-Api-Key --value '{token}'` sends the token in another header.
- **`--include` keeps the paths you care about**: paths that start with it (after a common prefix such as `/api/v1`).
  A large API has hundreds of requests; 15 to 30 is a good start, so add `--exclude` for parts such as `/git/` or `/avatar`.
  End it with `$` for that one path only: `--include '/repos/{owner}/{repo}$'`.
- **`app-stores` ends with READY or NOT READY**, and exits with 1 when not ready (pipe it through `tee` and the exit code is
  `tee`'s). NOT READY lists what the stores lack: a kind that could not be created, a request that was refused or changed
  nothing. Fix those before a build, which would otherwise learn nothing about them.
- **Read the lines marked GUESS** in `apps/myapp/app.toml`: values the description did not give, such as which kinds of a thing exist.
- **When the app refuses a store**, `app-stores` prints its answer (status and error text). Fix the example value in `[values]`
  and run it again. Values are made unique per store (`"Example name 2.3"`); a refused name is tried again without spaces
  (`"example-name-2.3"`). Fields that must stay as written, such as a branch name, go in `[stores] exact = ["default_branch"]`.
- **Docker inside the command:** `$DUPE` also starts the judge container that later tests run in; that is expected.

#### Without access to the database

For an app that is hosted elsewhere or keeps its data in another database, pass `--no-database` and leave out `--dsn` and
`--db`. Dupe then sees the app only through its own GET requests: it reads the lists the app offers before and after every
request and compares what they show.

```bash
$DUPE init myapp --no-database --spec https://myapp.test/openapi.json --url https://myapp.test \
  --include /orders --include /customers --token-env DUPE_APP_TOKEN
$DUPE app-check myapp
$DUPE app-base myapp                       # saves nothing; it says so
$DUPE app-stores myapp
```

- **Nothing is wiped.** Dupe writes down everything it creates (in `apps/myapp/.created.json`, git-ignored) and, to start
  again, deletes exactly those things through the app's own DELETE requests, newest first. A test account may hold other
  data. Each kind the app file creates needs a DELETE operation (a path ending in `/{id}`).
- **It checks only what the API shows.** A request that changed nothing the lists show is reported as unverified, never as
  matched, unless the lists show every field the request sent. On Mealie, checking through the API agreed with checking
  through the database on all 147 recorded sequences we compared.
- **Fill in real values where NOT READY asks for them.** Without a database, `dupe init` cannot look up the ID of your
  account's group or user; put one in `[values]` when the app's requests need it.
- **Least tested:** we have set up, made stores for and recorded Mealie this way, but no AI has yet written a whole copy of
  an app set up without its database.

#### The app file

`dupe init` writes `apps/<app>/app.toml`; these are the parts you are most likely to change by hand:

```toml
[http]
base_url = "http://host.docker.internal:8080"
ready = { path = "/api/v1/tags" }          # a GET that answers 200 when the app is up

[[operations]]
name = "create_tag"
method = "POST"
path = "/api/v1/tags"
body = { name = "{name}", color = "{color}" }               # {name} takes a value from [values]
creates = { entity = "tag", symbol = "tag_new", path = "id" }  # where the new thing's ID (or name, or code) is in the answer

[values]
name = ["Example name", ""]               # the first is used to make stores; the others are tried while recording
color = ["#1973ff", "not-a-color"]

[stores]
exact = ["color"]                          # a value (or the body field that uses it) that must be sent exactly as written
```

A request may need a field that `init` left out: add it to its `body`, then run `app-stores` again.

#### State outside the database

Some apps keep part of their state on disk: Git repositories, uploaded files. Restoring the database does not undo those, so
the second store fails ("already exists"). Tell Dupe how to clear them, and it runs that command in your app's container
after every database restore:

```toml
[reset]
container = "myapp-app-1"                 # as `docker ps` names it
run = "rm -rf /data/git/repositories/*"   # a shell command, run inside that container
```

Apps that keep database connections open after a restore (some PHP and Java servers) can hang or time out on the next
request. Add `restart = true` to `[reset]` (with or without `run`) and Dupe restarts the container after every restore.

The `dupe` service reaches Docker through its socket for this; the judge, which runs AI-written code, never gets it. Run
`app-base` on a fresh install: anything on disk at that point is cleared on the next reset. Requests that need the files
themselves (a repository's Git contents) will not work on the stores; leave them out with `--exclude`.
- **Tried on an app we had never set up:** Mealie 3.33 (recipes; shopping lists, labels, tags, foods, units), with nothing written by
  hand. Claude Code's copy passed 201 of 210 strict tests on a store it never saw (`apps/mealie/`). Vikunja from its description alone: 462 of 462.
- **What it finds by itself:** the login, the form of IDs, where errors keep their text, values that must name something real
  (a username, from the database), which tables change, and columns that change by themselves (random tokens), which are left out.

### Practice on your own app

Once your app has a copy, agents can practise on it. The tasks come from the same recordings, so nobody writes them:
every request the real app accepted and that changed its tables becomes a goal, and the check is the change the real app made.

```bash
$DUPE tasks myapp                          # practice tasks from the stores the copy learned from, test tasks from the exam store
$DUPE practice myapp                       # check the tasks: each one solved on the copy by the request the real app was sent
$DUPE practice myapp --model qwen --url http://host.docker.internal:8000/v1   # an agent on the copy; every run is kept
$DUPE practice-replay myapp                # play those runs on the real app: where did the copy tell the agent something false?
$DUPE build-more myapp --requests 0        # repair the copy from the real app's recordings of those runs
```

- **A task starts where its request started** (the store, then the recorded requests before it), says the change in words
  ("Delete tag "Weekly""), and passes only when the app's tables change in exactly that way.
- **Mealie:** 107 practice tasks and 83 test tasks of 18 kinds. All 107 are solved on the copy by the real app's own request,
  and replayed on real Mealie they agree.
- **A real agent on Mealie** (Qwen3.5-4B, untrained, one try per task): 73 of 106 tasks passed on the copy, 80 of 106 on real
  Mealie. Replayed on the real app, 89 of its 106 runs on the copy went the same way. The 17 that did not show what the copy
  lacks: Mealie refuses malformed input with 422 (an ID without braces, a missing field), where the copy said 404 or accepted
  it. Requests from a recorder are tidy; an agent's are not, so practice finds what an exam cannot.
- **Then the copy was repaired from those 17 runs** (`dupe build-more mealie --requests 0`, Claude Code as the writer): the same
  106 runs now go the same way on the copy and on real Mealie, all of them. The exams held (103/111, 98/99) and a new one,
  `apps/mealie/exam3.jsonl.gz`, gives 88/92; what is left is one known mistake, the order of a list's items.
- **The replay is the safety net.** A copy that answers "deleted" without deleting is caught at the first such request, with
  the agent's run passing on the copy and failing on the real app.

### DupeBench: which model rebuilds an app best?

Every model gets the same recordings of the three apps, the same six tools and the same rules. It writes each dupe with its own coding
agent and is examined on two recordings of a store that is not published, so no model can have seen it. The score is the share of strict
tests passed, averaged over the apps.

| Model (agent) | Score | listmonk | Vikunja | Medusa | Full answers equal | First version handed in, known tests passed |
|---|---|---|---|---|---|---|
| GPT-6.3 Astra (Codex) | **99.5%** | 353/353 | 435/437 | 546/552 | 2,394/2,398 | 100%, 100%, 100% |
| GPT-6.2 Sol (Codex) | **97.9%** | 353/353 | 431/437 | 528/555 | 2,391/2,400 | 100%, 100%, 100% |
| Claude Haiku 5.5 (Claude Code) | **97.0%** | 353/353 | 427/437 | 518/555 | 2,333/2,350 | 100%, 100%, 13% |
| GPT-6 Luna (Codex) | **64.1%** | 340/353 | 404/437 | 20/555 | 1,772/1,973 | 81%, 7%, 3% |

- **Small models stop too early.** Luna's first Medusa version passed 3% of the tests it could see, and it called that done. The builder
  now sends a version back while fewer than 95% of the known tests pass (three times at most, the same rule for every model). That took
  Luna from 37.2% to 64.1%, and Haiku's Medusa from 13% to an accepted dupe. Astra and Sol never needed it.
- **Related work.** [ProgramBench Pro](https://arxiv.org/abs/2612.33947) (37 apps, agents explore the running app for up to eight hours, USD 38 to 580
  per app) and [SWE-Recreation](https://arxiv.org/abs/2611.26311) (54 websites and Android apps, judged on screen) measure the same question at a
  much larger scale. DupeBench is not a rival leaderboard: its writers never touch the running app, only recordings, and a dupe costs a few
  dollars and minutes. What we care about is the next step, whether agents that practise on such a copy get better at the real app.
- **Medusa separates the models**; listmonk does not. The three best models are within 2.5 points, so a harder round is needed to rank them.
- **Limits.** One run per model, at high effort. The agent counts too: Codex and Claude Code add their own instructions. Writing times
  include waiting for the tests. On every exam store the real app was replayed once more: listmonk and Vikunja answered all 1,600 requests
  the same way, Medusa 791 of 800 (it decides at random which of two errors it reports).

Run a model yourself; the recordings and private exams are not in the repository, so for now this works on our machine only:

```bash
bash scripts/dupebench.sh codex gpt-6.2-sol          # or: claude claude-haiku-5-5
```

### The reference dupe

The sections below are about dupe v4, the default for training and evaluating agents. It was written by hand and repaired
against the real app. It covers Medusa 2.24.1: order, payment and return workflows. Every verdict is graded by the **real application**.

### Fidelity

Does the simulation judge an agent the same way the real app does? We generate trajectories without any LLM calls:
correct solutions, known traps, and seeded mutations of both (dropped, duplicated, reordered, retargeted or extra
steps, changed amounts). Each one runs on the real app and on each simulation.

**1,050 trajectories over 150 generated tasks, with dupe v3 frozen beforehand** (real pass rate 41%):

| Simulation | Agrees with real app | False pass | False fail | Crashes | Cohen's κ |
|---|---|---|---|---|---|
| Hand-written simulation | 93.0% (977/1050) | 34 | 39 | 17 | 0.86 |
| Dupe v2 (after the repair loop) | 94.6% (993/1050) | 52 | 5 | 17 | 0.89 |
| **Dupe v3 (frozen before this test)** | **99.9% (1049/1050)** | **0** | **1** | **0** | **1.00** |

*False pass: the simulation says the agent succeeded and the real app says it failed. McNemar exact test on the same
trajectories: v3 vs hand-written p = 4×10⁻²², v3 vs v2 p = 3×10⁻¹⁷.*

- **What was new to v3:** the mutated trajectories and all real-app verdicts. The task templates were written by the
  same author as v3, and each task's reference solution had been run on v3 offline (all passed) before the test.
- **What the one miss taught us:** while an order change is active (such as receiving a return), total refunds may not
  exceed the value of the confirmed return requests. Direct probes confirmed it: 20 is allowed, 21 is rejected.
- **Dupe v4, the default,** adds that rule and agrees on all 1,440 stored trajectories (these 1,050 plus 390 on the 26
  core tasks). That includes the case it was fixed on, so v3's 99.9% remains the fair headline.

### Response bodies

Do the dupe's answers look like the real app's? Every value in a response is compared: keys, amounts, statuses, texts, and
whether IDs point to the same things. A body counts only if all of it matches.

| Recordings from the real app | Bodies matching in every value |
|---|---|
| **18 sequences recorded after the code was frozen** | **98.9% (264/267)** |
| The recordings used to build and fix it | 100% |

The three misses had one cause (a partly received return), since fixed. Covered: the order, payment and return actions, plus
`GET` for orders, order previews, payments, returns and stock locations. `GET` query options such as `fields` are not modelled
and return an explicit 501.

**What this turned up.** If a paid order has an open return, Medusa 2.24.1 rejects `cancel` with a 400 error, but it has
already refunded the customer in full, and the order's own totals do not show the refund. An agent that believes the error
acts on a wrong picture of the order. The dupe reproduces this.

### Real agents

Claude Haiku, Sonnet and Opus played 20 episodes of 10 hard tasks on dupe v4, told only that they were operating a store's API.
Every episode was then replayed, action for action, on the real app.

| | Verdict agrees with real app | Wrongly failed | Wrongly passed |
|---|---|---|---|
| Hand-written simulation | 13/20 | 7 | 0 |
| **Dupe v4** | **20/20** | **0** | **0** |

Of the 187 responses the agents received, 182 matched the real app in every value; the other five shared one wrong field, since
fixed. All 20 episodes were correct on the real app, so this round shows that v4 does not fail good agents, but says little
about catching bad ones. The trajectory benchmark above covers that.

### Speed

The same 26 correct episodes, run one at a time through the same interface, all earning full reward on both systems:

| | Real app | Dupe v4 | Ratio |
|---|---|---|---|
| **Steps per second, full episodes** | **5.8** | **1,900** | **~330x** |
| Steps per second, app calls only | 9.7 | 3,224 | ~330x |
| One call, median | 85 ms | 0.38 ms | ~225x |
| One reset, median | 258 ms | 0.12 ms | ~2,250x |

Dupes also run side by side: 8 processes reached about 8,900 steps per second in total.

*Measured on one laptop. Full episodes include resets and reward checks, and leave out the time our harness waits for
the real app's background work (with it, the real app does 1.9 steps per second). The real app's speed varied between
3.3 and 5.8 steps per second across runs; the table uses its fastest run. The dupe runs inside the caller's process while
the real app is called over HTTP and in development mode, which may be slower than production. Reproduce with `dupe speed-bench`.*


<details>
<summary><b>Earlier results: the repair loop and LLM agents on v2</b></summary>

<br>

- **Repair loop.** A carefully hand-written simulation disagreed with the real app in 12 distinct ways, and 0 of 20
  random test sequences matched all the way through. After 3 repair rounds, on 20 held-out sequences, full matches went
  from **0% to 50%** and steps before the first difference from **32% to 78%**. A blind repairer that saw only
  per-round counterexamples reproduced the same 0% to 50%.
- **LLM agents on earlier versions** (Claude Haiku, Sonnet and Opus), every episode replayed on the real app. On 40 standard
  episodes the hand-written simulation got 2 verdicts wrong and dupe v2 none; on 36 hard episodes, 4 and 3. All of v2's
  wrong verdicts came from one rule, which v3 models.

</details>

## How it works

```mermaid
flowchart LR
    A[Action sequences] --> R[Real app<br>isolated instance]
    A --> D[Dupe<br>in memory]
    R --> C{Compare status, errors<br>and database changes}
    D --> C
    C -- differs --> S[Shrink to the<br>smallest example]
    S --> F[Repair the rules]
    F --> D
    C -- matches --> M[Fidelity score<br>on held-out tests]
```

1. **Run** the same actions on the real app, in an isolated test instance, and on the dupe.
2. **Compare** status codes, errors and changes to the tracked database tables, step by step.
3. **Shrink** each difference to the smallest sequence that reproduces it.
4. **Repair** the dupe's rules and check that nothing else broke.
5. **Score** the result on sequences the repair never saw.

### Commands

**Set up an app**

| Command | What it does |
|---|---|
| `dupe init` | Write the app file of a new app from its OpenAPI description, its database and its answers |
| `dupe app-check` | Check that the running app agrees with its app file: login, readiness, every watched table |
| `dupe app-base` | Save the freshly installed app; every store starts from it |
| `dupe app-stores` | Make starting stores through the app's own API, and find the tables and answer fields to compare |
| `dupe seed-build`, `seed-facts` | Build one store from its plan file, or save what a dupe may know about it |
| `dupe record` | Record the real app, choosing requests where most can be learned |

**Build and examine a dupe**

| Command | What it does |
|---|---|
| `dupe build` | Build a dupe from start to finish: record, write, test, repair, examine |
| `dupe build-init`, `build-check`, `build-submit` | The same in single steps |
| `dupe build-more` | Give a finished build one more round: record again with the app file as it is now, repair, examine |
| `dupe exam` | Score a dupe on a store its writer never saw |
| `dupe dupebench-prepare`, `dupebench-table` | Set up DupeBench for a model, and compare all models |

**Practice: agents on a dupe**

| Command | What it does |
|---|---|
| `dupe tasks` | Make practice and test tasks for any app from its recordings, each checked by the change the real app made |
| `dupe practice` | Let an agent (any OpenAI-compatible server) do those tasks on the copy or the real app, and keep every run |
| `dupe practice-replay` | Play runs made on the copy on the real app, and keep the real app's recordings where they disagree |
| `dupe practice-run` | Medusa's hand-written tasks: a model on a dupe or the real app |
| `dupe serve-env` | Serve episodes over HTTP |

The earlier Medusa experiments (`conform`, `shrink`, `repair`, `mutate-bench`, `rescore`, `speed-bench` and others) are
listed last in `dupe --help`.

Run `dupe --help` inside the dev container for the full list.

### Repository layout

```
src/dupe/
  adapters/   connection to the real application
  replica/    the simulations (v4 is the default)
  onboard/    a new app: its app file from an OpenAPI description (init), its stores and what to watch (app-stores)
  build/      the dupe builder: the loop, the writer's folder and tools, tests, acceptance, exam
  explore/    recorder that picks the next request
  conform/    comparing a dupe with recordings; the earlier Medusa benchmarks
  practice/   agents practising on a dupe
  envs/       tasks, Gymnasium environment, HTTP server
  synth/      the earlier model repair loop
  cli/        the `dupe` command
apps/<app>/   medusa, listmonk, vikunja, mealie, vikunjaauto: setup, stores, dupes and their exams
tests/        unit tests and recorded golden sequences
site/         the Dupe Labs website (Astro, static)
```

## Limitations

- Three applications and a scoped set of requests in each. Tasks with rewards exist for Medusa only.
- The v4 results are from one store. On a second store that v4 was never adjusted for (other prices, quantities and stock,
  an order with two products), 82% of 542 responses matched in every value. The causes are few, such as a missing
  "not enough stock" rule. The AI-built Medusa dupe does not have this gap.
- `GET` query options (`fields`, filters, paging) and other routes are not modelled, so an agent that explores beyond the
  covered workflows can tell a dupe from the real app.
- `dupe init` needs an OpenAPI description, and you still choose which paths to include. Without a Postgres database it
  reaches, Dupe checks only what the app's API shows, and a whole build of such an app has not been tried yet.
- Training on a dupe improving an agent on the real app is shown for two apps and one small model so far (Qwen3.5-4B;
  Medusa: 126 to 161 of 237 test runs, [write-up](https://dupelabs.dev/research/practice-on-a-copy/); Mealie: 189 to
  216-236 of 291 over six training runs, [write-up](https://dupelabs.dev/research/practice-on-mealie/)). On Mealie, a more
  faithful copy did not measurably train better.

## Roadmap

- [x] Real-app harness with sub-second resets
- [x] Differential testing, minimal counterexamples and a repair loop
- [x] Gymnasium environment and HTTP episode server
- [x] 176 tasks and 1,440 trajectories graded by the real app
- [x] Realistic, reproducible IDs
- [x] Speed benchmark
- [x] Full response bodies, compared value by value
- [ ] `GET` query options
- [x] Two applications outside commerce
- [x] Dupes written by an AI from recordings
- [x] An app file and starting stores without hand work (`dupe init`, `dupe app-stores`)
- [ ] Apps without an OpenAPI description
- [ ] Tasks and rewards for the AI-built dupes
- [x] DupeBench: the same recordings and private exams for every model (first results)
- [ ] A harder DupeBench round, with exams others can run
- [x] Evidence that training on a dupe transfers to the real app (Medusa, one model)
- [x] The same on a second app (Mealie, six training runs)
- [x] Apps whose database Dupe cannot reach (`--no-database`)

## Contributing

Issues and pull requests are welcome. Useful places to start are a behaviour the dupe gets wrong (include the action
sequence) and suggestions for the next application. Run the tests before opening a pull request:

```bash
docker compose -f docker-compose.dev.yml run --rm dev uv run --extra dev pytest
```

## Citation

```bibtex
@software{dupe2026,
  title  = {Dupe: Verified Simulations of Real Software for AI Agents},
  author = {{Dupe Labs}},
  year   = {2026},
  url    = {https://github.com/dupelabs/dupe}
}
```

## License

[Apache 2.0](LICENSE). Medusa, listmonk, Vikunja and Mealie are separate projects with their own licenses; Dupe is not affiliated with them.
