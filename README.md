# Twiggy Genie

A food-ordering commerce API with an MCP server, built for India AI Open Round 2.
Day 1 covers the API, the MCP tools and the order confirmation flow.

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
pip install -r requirements.txt
```

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If PowerShell refuses to run `Activate.ps1`, skip it and use `.\.venv\Scripts\python.exe`
wherever this README says `python`.

**2. Configure.** Copy `.env.example` to `.env`, then edit `.env`:

- `DATASET_DIR`: full path to the extracted dataset folder.
- `DB_PATH`: where to create the SQLite file (default `./twiggy.db`).
- `TOKEN_SECRET`: any long random string.
  `python -c "import secrets; print(secrets.token_hex(32))"` makes one.

**3. Load the data.** Safe to run again.

```powershell
python -m app.seed
```

It should report 120 restaurants and 3000 dishes.

**4. Start the server.**

```powershell
python -m uvicorn app.main:app --reload
```

The REST API is at http://localhost:8000 (interactive docs at `/docs`) and the MCP
server is at http://localhost:8000/mcp.

**5. Run the tests.**

```powershell
python -m pytest
```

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
| `POST /api/eval/token` | none | Test users for evaluation (see above) |
| `POST /api/dev/tick/{order_id}` | bearer | **Dev only.** Advance your order one step, standing in for the kitchen and rider |

## MCP

Eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`,
`preview_order`, `place_order`, `track_order`, `cancel_order`. Every request needs
the header `Authorization: Bearer <token>`.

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

## Evals

_Placeholder: the eval script over `intents.json` arrives on Day 2._

## Not built yet (Day 2)

Guardrail enforcement (diet, allergens, budget), the Genie agent, the web page,
evals and deployment. The code marks where each plugs in with `TODO(Day 2)`.

One limitation to know when testing: a cart holds one restaurant and cannot be
emptied, so to order elsewhere, place that order first or use a new token.
See `ARCHITECTURE.md` for the other open points.
