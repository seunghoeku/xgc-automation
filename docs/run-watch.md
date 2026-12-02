# Run watch: a bot that hears only about jobs that need judgement

`queue_watch` (docs/queue-watch.md) already records, for nothing, which jobs
left each machine's queue and how. Run watch is the layer above it: decide by
rule which departures matter, gather bounded evidence for the failures, and
wake an Orca bot only when a judgement is actually needed. A quiet ten-minute
tick costs no model tokens, and a bot run reads one digest of a few
kilobytes instead of exploring logs.

```
launchd, 10 min (queue_watch)  ->  <catalog>/.cache/queue-watch/<machine>.json
                                              |
Orca automation, 10 min                       v
  --precheck "xgc-run-watch precheck"     detect departures, fetch log
      exit 0 only if urgent work          evidence, classify by rule
                                              |
  bot run (fresh chat)                        v
      xgc-run-watch show  ->  judge  ->  xgc-run-watch ack <batch> [--note]
```

## Tiers

Decided in `tools/run_watch.py:classify`, from the scheduler's final state,
the job name (simulation id, `dryrun`) and the queue as it stands.

| Tier | When | What happens |
|---|---|---|
| quiet | dryrun passed; completed or timed out with the chained restart already queued; first seen more than 24 h after leaving the queue | recorded, nobody hears |
| digest | completed or interrupted at the wall clock with nothing queued after it (`interrupted`, restart to continue: never `failed`); cancelled; left the queue with no job log; dev or hand-named job failed | weekday morning summary |
| urgent | production (`n`-series) job failed while running, or its dryrun failed; outcome still unknown after 2 h | bot run within ten minutes |

An urgent event the bot does not acknowledge after two runs drops to the
digest, so a broken bot cannot fire every ten minutes.

Wall-clock kills are recognised from the scheduler's own messages
(`PBS: job killed: walltime ... exceeded`, `DUE TO TIME LIMIT`), not from the
word "walltime": an XGC `.out` echoes the input, comments included
(n717au, 2026-12-02, `-max_walltime 700` in a comment beside a namelist read
failure).

## Evidence

For failed and unknown outcomes the precheck runs one bounded command over the
existing ssh session (`tools/ssh.py`, read-only): in the job's working
directory, up to four files whose name carries the job number as a token
(`slurm-<id>.out`, `<name>.o<id>`, `pbs-<id>....err`), and for each the
distinct lines of a keyword grep over its last 2 MB and its last 40 lines.
At most six jobs per tick; the rest are marked deferred. An unreachable
machine is noted and the event is still classified (a production failure
stays urgent).

The digest also carries the catalog status and the first 600 characters of
the simulation's `ai_note`, which is where manual changes before a restart
are recorded.

## Commands

```bash
xgc-run-watch precheck [--tier urgent|digest]   # scan; exit 0 if that tier has pending events
xgc-run-watch show --tier urgent|digest         # one batch, rendered for the bot
xgc-run-watch ack <batch> [--note n717au="..."] # mark handled; append to ai_note
xgc-run-watch status                            # recent events, tiers, states
```

`ack --note` appends one dated line under a `RUN-WATCH:` heading at the end
of the simulation's `ai_note` (catalog write, synced like every other).
State is `<catalog>/.cache/run-watch/state.json` (gitignored); deleting it
starts over, and events older than 24 h are then filed quiet.

## Orca setup

The bot's standing instructions are `templates/orca/run-watch-bot.md`.
Two automations, each starting a fresh chat so context never accumulates.
Replace `<checkout>` with the absolute path of this checkout:

```bash
orca automations create --bot run-watch --name "run-watch urgent" \
  --trigger "*/10 * * * *" --runs-in new --results-to chat \
  --agent claude --model sonnet --effort low \
  --precheck "<checkout>/.venv/bin/xgc-run-watch precheck --tier urgent" \
  --precheck-timeout 300 \
  --prompt "Urgent run. RW=<checkout>/.venv/bin/xgc-run-watch. Follow templates/orca/run-watch-bot.md in <checkout>."

orca automations create --bot run-watch --name "run-watch digest" \
  --trigger weekdays --time 08:30 --runs-in new --results-to chat \
  --agent claude --model haiku --effort low \
  --precheck "<checkout>/.venv/bin/xgc-run-watch precheck --tier digest" \
  --precheck-timeout 300 \
  --prompt "Digest run. RW=<checkout>/.venv/bin/xgc-run-watch. Follow templates/orca/run-watch-bot.md in <checkout>."
```

"Run now" in Orca bypasses the precheck; `show` then prints "nothing pending"
and the bot stops.

## Cost

A precheck that finds nothing is a local file read (plus ssh only when a new
failure appeared). A bot run is dominated by the agent harness's fixed
overhead, so events found in one tick are batched into one run. An urgent
digest is roughly 1-2 k tokens per job.

## Not yet

- Stalled jobs (running, but the step count has not advanced for hours) need
  a remote progress check per running job; not done.
- Results to a Slack channel: `--results-to channel:<channel>` once the bot
  has Slack.
