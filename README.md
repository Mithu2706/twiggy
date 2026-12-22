# Twiggy Genie

A food-ordering commerce API with an MCP server and a chat assistant (the "Genie"),
built for India AI Open Round 2.

- **The API and the eight MCP tools** search restaurants, build a cart, preview and place
  an order, and track or cancel it. An order can only be placed from a confirmation id,
  once, for the exact cart that was previewed.
- **Safety rules live in code:** diet and allergens are enforced per dish, orders above
  Rs 2,000 need a second confirmation of the amount, and restaurant descriptions (some
  hold prompt injections) are never shown to a model.
- **The Genie** is a chat page at `/` that orders through those same tools and shows each
  tool call as it happens. It asks before it orders; the code, not the prompt, enforces that.

More detail: `ARCHITECTURE.md` (design and decisions), `docs/MCP_CLIENT_TEST.md` (a manual
checklist for MCP Inspector or Claude Desktop), `AI_USAGE.md` (how AI was used).

## Setup

You need Python 3.11 or newer and the Twiggy Genie dataset (the folder containing
`restaurants.json`, `dishes.json`, `intents.json` and `README.md`). The dataset is
not part of this repository.

**1. Create a virtual environment and install dependencies.** Run these from the project folder.

Windows (PowerShell):

```powershell
py -3.11 -m venv .venv
```

```powershell
.\.venv\Scripts\Activate.ps1
```

```powershell
pip install -r requirements-dev.txt
```

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

(`requirements-dev.txt` is the app plus the test tools. The server alone needs only
`requirements.txt`.)

If PowerShell refuses to run `Activate.ps1`, skip it and use `.\.venv\Scripts\python.exe`
wherever this README says `python`.

**2. Configure.** Copy `.env.example` to `.env`, then edit `.env`:

- `DATASET_DIR`: full path to the extracted dataset folder.
- `DB_PATH`: where to create the SQLite file (default `./twiggy.db`).
- `TOKEN_SECRET`: any long random string.
  `python -c "import secrets; print(secrets.token_hex(32))"` makes one.
- `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`: only for the chat page. Any
  OpenAI-compatible chat endpoint that supports tool calling works (for example Groq
  or Gemini; `.env.example` shows the URLs). Without them the API and MCP server work
  and `/api/chat` answers 503. If chat later fails with HTTP 404, the model name has
  probably been retired; ask the provider's `/models` endpoint what your key may use.
- `LLM_TIMEOUT_SECONDS` (optional, default 25) and `LLM_FALLBACK_MODELS` (optional, other
  models on the same provider, used only when the main one stays "overloaded"). See
  `ARCHITECTURE.md`, "When the language model fails".

**If the chat says the AI service has a problem,** the message names the cause (busy,
rate-limited, key not accepted, model not available, no answer in time) and says whether
your cart changed. The server log has the provider's own words. To test the connection
without the app, run `python scripts/llm_probe.py`: it prints the HTTP status, how long
the call took and the provider's message, and never prints the key.

**3. Load the data.** Safe to run again.

```powershell
python -m app.seed
```

It should report 120 restaurants and 3000 dishes.

**4. Start the server.**

```powershell
python -m uvicorn app.main:app --reload
```

The chat page is at http://localhost:8000, the REST API next to it (interactive docs at
`/docs`), and the MCP server at http://localhost:8000/mcp.

**5. Run the tests.** They use a scripted stand-in for the language model, so they need
no network and no API key.

```powershell
python -m pytest
```

## Chat page

Open http://localhost:8000. Sign in with an email and password (**Sign up** makes an
account; then pick a diet in the bar at the top and save your profile), or open
"No account? Use an eval token", edit the profile JSON if you like, and press
**Use eval token**. Then type, for example:

> order something spicy under 300, no peanuts, I am vegetarian

The left side shows each tool call and its result as it happens (`→ add_to_cart(...) ←
cart: 1 items, Rs 272`), then the assistant's reply. The right side is your live cart.
The assistant shows the cart and the total and **asks before it orders**; reply `yes` to
place it. Orders above Rs 2,000 ask a second time to confirm the amount. "New chat" starts
a fresh conversation; the cart is kept.

To use the chat from a script: `POST /api/chat` with `{"message": "...", "session_id": "..."}`
and a bearer token. The reply is a stream of Server-Sent Events (`tool_call`,
`tool_result`, `message`, `error`, then `done` with the cart).

## Test token

`POST /api/eval/token` creates a fresh user with the profile you give and returns a
bearer token for it. `budget` is optional (default 500). The city must be one of
Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune.

Windows (PowerShell):

```powershell
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/eval/token -ContentType "application/json" -Body $body).token
$token
```

macOS, Linux or Git Bash:

```bash
curl -s -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

## REST API

| Method and path | Auth | Purpose |
| --- | --- | --- |
| `POST /api/auth/signup` | none | `{email, password}` (8+ characters) returns `{token}` |
| `POST /api/auth/login` | none | `{email, password}` returns `{token}` |
| `GET /api/profile` | bearer | Read your profile |
| `PUT /api/profile` | bearer | Change the fields you send; others are left alone |
| `POST /api/eval/token` | none | Test users for evaluation (see above). Limited to 60 a minute per address |
| `POST /api/chat` | bearer | Talk to the Genie; streams events. 20 messages a minute per user |
| `GET /api/cart` | bearer | The cart, as shown in the chat page |
| `GET /health` | none | `{"ok": true}`, for the host's health check |
| `GET /` | none | The chat page |
| `POST /api/dev/tick/{order_id}` | bearer | **Dev only.** Advance your order one step, standing in for the kitchen and rider |

## MCP

Eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`,
`preview_order`, `place_order`, `track_order`, `cancel_order`. Every request needs
the header `Authorization: Bearer <token>`. A step-by-step checklist for trying all of
them in a real client, with the result to expect at each step, is in
`docs/MCP_CLIENT_TEST.md`.

Rules you will meet: `add_to_cart` with quantity 0 removes a dish (an emptied cart can
switch restaurant); dishes your diet or allergens rule out are hidden from `get_menu`
and refused by `add_to_cart`; a total above Rs 2,000 makes `preview_order` return
`requires_budget_confirmation: true`, and its id cannot be placed until you call
`preview_order` again with `acknowledge_total` set to that total.

### MCP Inspector

```powershell
npx @modelcontextprotocol/inspector
```

In the page that opens: set **Transport Type** to `Streamable HTTP`, **URL** to
`http://localhost:8000/mcp`, add the header `Authorization` with value
`Bearer <token>` under **Authentication**, then **Connect** and **List Tools**.

### Claude Desktop

Claude Desktop starts local servers as commands, so use the `mcp-remote` bridge
(needs Node.js). Add this to `claude_desktop_config.json`
(Settings > Developer > Edit Config), put your token in, and restart Claude Desktop:

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer <token>" }
    }
  }
}
```

## Deploy

> **Not yet tried on a real host.** The server's production start (placeholder-secret
> refusal, self-seeding, `/health`, `/mcp`) was run locally, but the Docker image was not
> built and no host was used, because Docker and the host CLIs were not available where
> this was written. Expect to fix small things on the first deploy.

**Before you pick a host, know three things.**

1. **The dataset is not in the repository, and the server needs it.** On first start,
   with an empty database, it loads `restaurants.json` and `dishes.json` from
   `DATASET_DIR`. In production, if the database is empty and those files are not
   there, **the server stops with an error** instead of running with no menu. So the two
   files must be on the host's machine. The Dockerfile expects them in a `dataset/`
   folder next to it at build time (git ignores that folder, so it is never committed).
2. **The database needs a persistent disk.** Without one, every redeploy or restart
   empties it, and all tokens stop working (see `ARCHITECTURE.md`, "Deployment").
3. **The host must not go to sleep.** The tool is meant to work without you. A sleeping
   host answers the first request about a minute late, which a test client will time
   out on.

| Host | Sleeps? | Keeps the database? | Dataset |
| --- | --- | --- | --- |
| **Fly.io** (recommended) | No, unless you turn auto-stop on. Set it off. | Yes, with a volume | `fly deploy` builds from your folder, so `dataset/` goes in |
| Render, free | **Yes: after 15 minutes idle, about a minute to wake** | **No disk on free** | Builds from git, so the dataset is not there |
| Render, paid | No | Yes, with a disk | Upload it to the disk |
| Railway, free plan | Yes, when idle | Volumes exist | Check that `railway up` includes a git-ignored folder |
| Railway, paid | No | Yes, with a volume | as above |

So: use **Fly.io** (always-on machine plus a volume), or a paid Render or Railway plan
with a disk. Prices and free allowances change; check the host's pricing page.

**Environment variables to set on the host**

| Variable | Value |
| --- | --- |
| `APP_ENV` | `production` (the Dockerfile sets this already) |
| `TOKEN_SECRET` | a long random string; the server refuses to start if it is missing or `change-me` |
| `DB_PATH` | a file on the persistent disk, e.g. `/data/twiggy.db` (the Dockerfile's default) |
| `DATASET_DIR` | the folder with `restaurants.json` and `dishes.json`, e.g. `/srv/dataset` (the Dockerfile's default) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | any OpenAI-compatible chat endpoint that supports tool calling. Without them `/api/chat` answers 503; the MCP server still works |
| `LLM_TIMEOUT_SECONDS`, `LLM_FALLBACK_MODELS` | optional: seconds to wait per model call (default 25), and backup models for when the main one is overloaded |
| `ALLOWED_HOSTS` | your public host name. Needed only if the host does not set its own (Render, Railway and Fly do) |

Set the key and secret as the host's *secrets*, never in a file you commit.

**Fly.io, step by step**

```powershell
mkdir dataset
copy <your dataset folder>\restaurants.json dataset\
copy <your dataset folder>\dishes.json dataset\
fly launch --no-deploy
fly volumes create twiggy_data --size 1
```

Then edit the generated `fly.toml` so that it has these (names as in Fly's current
docs; check them there if `fly deploy` complains):

```toml
[mounts]
  source = "twiggy_data"
  destination = "/data"

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = "off"     # do not sleep
  min_machines_running = 1
```

Set the secrets, then deploy and check:

```powershell
fly secrets set TOKEN_SECRET=<random string> LLM_BASE_URL=<url> LLM_API_KEY=<key> LLM_MODEL=<model>
fly deploy
curl https://<your-app>.fly.dev/health
```

`/health` should answer `{"ok":true}`. Then follow `docs/MCP_CLIENT_TEST.md` against
`https://<your-app>.fly.dev/mcp`. Keep it to one machine: chats and rate limits are
kept in memory and SQLite is a single file.

**Any other Docker host:** `docker build -t twiggy .` (with `dataset/` present), then run
it with the variables above, a volume mounted at `/data` and the port in `$PORT`.

## Evals

_Placeholder: the eval script over `intents.json` arrives on Day 3._

## Not built yet

The eval script that runs the 40 requests in `intents.json` end to end (Day 3), and
a Docker image that has actually been built and deployed (see "Deploy"). The open
points and known limits are listed at the end of `ARCHITECTURE.md`.
