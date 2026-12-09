# agent-ledger

An append-only request ledger for a human working with AI agents: who owns each open task, who is waiting on whom, due times, drift against a markdown request log, and generated status views. Plain files, standard library only, no model, no network.

- `ledger_lib.py`: core. Events in `05_Schedules/ledger/LEDGER-EVENTS.jsonl` (never edited), O_EXCL lock, replay to current state.
- `ledger_add.py`: the only writer (open, update, waiting, hold, done, verify, reopen, drop, promise...). Rules: no open without a row in the request log, no done without evidence, no verify by the doer, no private items.
- `ledger_due.py`: overdue / due soon / late (read only).
- `ledger_views.py`: builds `LEDGER.csv`, `status.txt`, `todo.txt`, `morning.txt` and more from the events.
- `ledger_check.py`, `ledger_backfill.py`: drift check and one-off import from a markdown request log (`INSTRUCTION-LOG.md`, a table with rows like `| I-12 | 22 Nov 10:00 | text | dept | ticket | STATUS |`).

## Install
Python 3.9+, no dependencies. Set the data folder (default: current folder):
```
export AGENT_LEDGER_ROOT=/path/to/workspace   # see .env.example
python ledger_add.py open --id I-1 --type task --project Demo --owner agent --next "Write the spec" --next-check +2h --source chat --words "INSTRUCTION-LOG.md#I-1"
python ledger_due.py
```
The request log must contain a row for `I-1` first, at `<root>/05_Schedules/INSTRUCTION-LOG.md` (root = `AGENT_LEDGER_ROOT`).

## Test
`python -I -X utf8 test_ledger.py` (made-up data in temp folders; 137 checks).

## Honest limits
- The vocabulary and file layout (`05_Schedules`, `07_Logs`, "waiting on owner", the I-number request log) come from this tool's original use case and are baked in. Expect to adapt names.
- Stale-item detection over project folders and post follow-ups are NOT included (too tied to the original workspace); `ledger_due.py` covers overdue and late items only.
- Views are plain text files; there is no UI or CLI wrapper beyond the scripts.
- The `DENY-WORDS` list in `ledger_views.py` hides sensitive labels from the generated views; review it for your own needs.

Built with Claude Code. MIT licensed.
