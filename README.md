# Yahoo Fantasy Agent

A [LangGraph](https://langchain-ai.github.io/langgraph/) agent that monitors your
Yahoo Fantasy teams and helps you win: it reviews matchups, injuries, and news,
optimizes your **daily starting lineup**, and surfaces **hot free-agent pickups** —
with a **human-in-the-loop approval gate** on every roster-altering move
(lineup changes, adds, drops).

Works with **any OpenAI-compatible LLM endpoint** (OpenAI, Ollama, vLLM, LM Studio,
OpenRouter, Together, Groq, …).

---

## Does this need Yahoo OAuth / a developer account?

**Yes — and it's unavoidable, but free and quick.** Yahoo's Fantasy Sports API has
no public, unauthenticated tier; *every* request needs OAuth 2.0 with a Consumer
Key + Secret that only come from registering an app. The flow here is the
**out-of-band (OOB)** variant, so you **don't need to host a redirect server** — you
log in once in the browser, paste a short code, and a long-lived refresh token is
cached to `oauth2.json` and reused/refreshed automatically forever after.

### One-time setup (~2 min)

1. Go to <https://developer.yahoo.com/apps/create/>.
2. Fill in:
   - **Application Type:** Confidential Client (Web Application).
   - **Redirect URI(s):** `https://localhost:8000` (any HTTPS URL works; the OOB
     flow never actually calls it).
   - **API Permissions:** check **Fantasy Sports → Read/Write**.
3. Create the app and copy the **Client ID** (Consumer Key) and **Client Secret**.
4. Put them in your `.env` (see below).

---

## Install

```bash
uv venv && source .venv/bin/activate     # or: python -m venv .venv && source .venv/bin/activate
uv pip install -e ".[dev]"               # or: pip install -e ".[dev]"
cp .env.example .env                      # then edit .env
```

## Configure

Edit `.env`:

```ini
YAHOO_CONSUMER_KEY=...
YAHOO_CONSUMER_SECRET=...

OPENAI_BASE_URL=https://api.openai.com/v1   # or http://localhost:11434/v1 for Ollama
OPENAI_API_KEY=sk-...                        # any value if your endpoint ignores it
LLM_MODEL=gpt-4o-mini

YFA_SPORTS=nfl,nba          # which sports to scan
YFA_REQUIRE_APPROVAL=true   # gate all roster moves behind human approval
```

## Usage

```bash
yfa login                 # one-time Yahoo OAuth (OOB) login
yfa config-show           # verify config + token status
yfa leagues               # list your leagues + ids + team keys
yfa roster <league_id>    # print a roster

yfa daily                 # full daily routine: lineups + pickup suggestions
yfa run "optimize my lineup in league 423.l.12345 for today"
yfa chat                  # interactive conversation with the agent
```

When the agent wants to change a lineup or add/drop a player it **pauses** and shows
you the exact proposed move; approve or reject it right in the terminal. State is
checkpointed to SQLite, so an interrupted approval survives restarts (resume with the
same `--thread`).

### Automating the daily run

The agent itself is human-in-the-loop, so full unattended automation isn't the
default. To get a daily *report + queued approvals*, schedule:

```bash
# crontab -e  — every day at 9am
0 9 * * * cd /path/to/yahoo-fantasy-agent && .venv/bin/yfa daily --thread daily-$(date +\%F)
```

---

## Architecture

```
src/yfa/
├── config.py          # env-driven settings (pydantic-settings)
├── llm.py             # OpenAI-compatible ChatOpenAI factory
├── yahoo/
│   ├── auth.py        # OAuth2 OOB flow + token caching
│   └── client.py      # read/write wrapper over yahoo_fantasy_api
├── data/news.py       # ESPN key-less news + injury signals
├── analysis.py        # roster valuation + trade-target matching (pure fns)
├── snipe.py           # one-shot waiver snipe scheduling (at / crontab)
├── tools.py           # LangChain tools (read = free, write = approval-gated)
├── agent.py           # create_react_agent graph + SQLite checkpointer
└── cli.py             # typer CLI (login/leagues/roster/run/chat/daily/snipe)
```

### Tools available to the agent

| Read (no approval) | Write (human-in-the-loop) |
| --- | --- |
| `list_leagues`, `get_roster`, `get_roster_positions`, `list_free_agents`, `get_player_details`, `get_matchup`, `get_injuries`, `get_news`, `get_player_news`, `evaluate_roster`, `evaluate_player_value`, `find_trade_targets`, `list_snipes` | `set_lineup`, `add_drop_player`, `schedule_snipe`, `cancel_snipe` |

### Trade analysis

`evaluate_roster` grades a team's depth by position (need/ok/surplus),
`evaluate_player_value` flags a player as over-/under-valued vs. replacement-level
free agents, and `find_trade_targets` scans every opposing roster for mutually
beneficial swaps — e.g. an opponent stacked at WR but thin at RB becomes a target
for *their* WR if you're deep at RB and weak at WR. Value uses Yahoo
`percent_owned` (league-wide ownership) as a market proxy, optionally blended with
season points. Trades are surfaced as concrete give/receive proposals; executing a
trade stays a manual step.

### Waiver "snipe"

`schedule_snipe` queues a **one-shot** autonomous add (and optional drop) for the
minute *after* the next waiver run, so you grab a clearing player before other
managers. You approve it once, up front; it then fires unattended via a one-shot
OS job (`at`, with a self-clearing `crontab` fallback) that runs
`yfa run-snipe <id>`. Specify timing either explicitly (`--at 2026-06-18T03:01`) or
as the recurring waiver run (`--weekday wednesday --waiver-time 03:00`, +1 min).

```bash
yfa snipe 423.l.12345 --add-player-id 31010 --drop-player-id 28990 \
    --weekday wednesday --waiver-time 03:00
yfa snipes              # list scheduled/fired snipes
yfa snipe-cancel <id>   # cancel one
```

> Requires the `at` daemon (`sudo apt install at && sudo systemctl enable --now atd`)
> or a writable user `crontab`. The snipe runs unattended, so it bypasses the
> approval prompt at fire time — consent is captured when you schedule it.

## Notes & limits

- ESPN news/injury endpoints are unofficial and best-effort; failures degrade to
  empty results rather than crashing.
- Write operations hit your **real** Yahoo team. Keep `YFA_REQUIRE_APPROVAL=true`
  until you trust it.
- This project is unaffiliated with Yahoo.

## License

MIT
