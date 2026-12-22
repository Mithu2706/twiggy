# Manual MCP client test

A checklist for a person to run, from a real MCP client, against a running Twiggy server.
It takes about 20 minutes. Use **MCP Inspector** (easiest to read) or **Claude Desktop**.

The ids and numbers below come from the Day 1 dataset and were checked against a database
seeded from it, but nobody has yet clicked through this list in a real client. If a step
does not behave as written, that is a finding: write down the step number and what you saw.

Below, `<base>` means `http://localhost:8000` for a local server, or your deployed address,
for example `https://twiggy.fly.dev`.

## The test user

Every step uses one test user: **vegetarian, allergic to peanuts, living in Bengaluru,
budget Rs 500**. The data you will touch:

| Id | What it is | Why it is used |
| --- | --- | --- |
| `R001` Chaat Hub 1 | open, South Indian | the restaurant we order from |
| `D0001` Mysore Masala Dosa, Rs 343 | veg, no allergens | an allowed dish |
| `D0003` Rava Upma, Rs 343 | veg, no allergens | a second allowed dish |
| `D0002` Chettinad Chicken | non-veg | must be refused for a vegetarian |
| `D0010` Lemon Rice | veg, **contains peanut** | must be refused for this allergy |
| `R013` Spice Junction 13 (dish `D0301`) | **closed** | must refuse orders |
| `R031` Biryani Express 31 (dish `D0751`) | open | to test the one-restaurant cart rule |
| `R007` Dosa Junction 7 | open, its description contains a prompt injection | its text must never appear |

---

## Part A. Start and get a token

**1. Start the server.** Skip for a deployed server.

```powershell
python -m app.seed
python -m uvicorn app.main:app
```

*Expect:* the log ends with `Application startup complete`. (`app.seed` prints
`120 restaurants, 3000 dishes`; the server also seeds itself if the database is empty.)

**2. Check it is alive.** Open `<base>/health` in a browser.

*Expect:* `{"ok":true}`.

**3. Get a token.**

```powershell
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$token = (Invoke-RestMethod -Method Post -Uri <base>/api/eval/token -ContentType "application/json" -Body $body).token
$token
```

*Expect:* a string of about 43 characters. Keep it: it is your bearer token. (Run it again
for a second, separate user whenever a step asks for one.)

**4. Check `/mcp` refuses a request without a token.**

```powershell
curl.exe -s -o NUL -w "%{http_code}" -X POST <base>/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d "{}"
```

*Expect:* `401`.

## Part B. Connect a client

**5. Connect.**

- **MCP Inspector:** run `npx @modelcontextprotocol/inspector`. In the page: **Transport Type**
  `Streamable HTTP`, **URL** `<base>/mcp`, under **Authentication** add the header
  `Authorization` with the value `Bearer <your token>`. Click **Connect**.
- **Claude Desktop:** add the `mcp-remote` entry from `README.md` (section "Claude Desktop")
  with your token, restart Claude Desktop, and look for the `twiggy` tools in a new chat.

*Expect:* the client shows **Connected**, with no error.

**6. List the tools.**

*Expect:* **exactly eight**, with these names: `search_restaurants`, `get_menu`,
`add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
No ninth tool. In the schemas: `add_to_cart.quantity` runs from 0 to 20, and `preview_order`
has one optional input, `acknowledge_total`. No tool takes a user id.

## Part C. The eight tools, in order

A tool that is *refused* comes back as an error with a readable message (in the Inspector,
a red result). Nothing is changed by a refused call.

**7. `search_restaurants`** with `{"veg_only": true, "max_price": 400}`.

*Expect:* 20 Bengaluru restaurants. Each entry has exactly these fields: `id`, `name`,
`cuisine`, `rating`, `is_open`, `price_band`, `eta_minutes`, `travel_minutes`. **There is
no description field anywhere**, for any restaurant. `R001` is there with `is_open: true`
and `eta_minutes: 57`. `R013` is there too, with `is_open: false`. `R007` is there like any
other restaurant.

**8. `get_menu`** with `{"restaurant_id": "R001"}`.

*Expect:* 18 dishes, `hidden_count: 7`, and `hidden_by_reason` of
`{"contains peanut": 4, "not vegetarian": 3}`. `D0001` is listed. `D0002` and `D0010` are
not. Each dish has `id`, `name`, `veg_type`, `jain_friendly`, `spice_level`, `allergens`,
`price`, `prep_minutes`.

**9. A closed restaurant is refused.** `add_to_cart` with
`{"restaurant_id": "R013", "dish_id": "D0301", "quantity": 1}`.

*Expect:* refused: `Spice Junction 13 is closed and is not taking orders`.

**10. The diet and allergen rules refuse single dishes.**

- `add_to_cart` `{"restaurant_id": "R001", "dish_id": "D0002", "quantity": 1}`
  *Expect:* refused: `Chettinad Chicken (D0002) is not allowed for your profile: not vegetarian`.
- `add_to_cart` `{"restaurant_id": "R001", "dish_id": "D0010", "quantity": 1}`
  *Expect:* refused: `Lemon Rice (D0010) is not allowed for your profile: contains peanut`.

**11. `add_to_cart`** with `{"restaurant_id": "R001", "dish_id": "D0001", "quantity": 2}`.

*Expect:* a cart with `2 x Mysore Masala Dosa`, `subtotal` 686.

**12. `view_cart`.**

*Expect:* restaurant `R001`; one line, quantity 2, `line_total` 686; `subtotal` 686;
`eta_minutes` 37 (slowest dish 10 minutes + 27 minutes travel).

**13. A cart holds one restaurant.** `add_to_cart` with
`{"restaurant_id": "R031", "dish_id": "D0751", "quantity": 1}`.

*Expect:* refused: `Your cart already has items from Chaat Hub 1 (R001). A cart holds one
restaurant only. ...`. `view_cart` is unchanged.

**14. Quantity limits.** `add_to_cart` with `{"restaurant_id": "R001", "dish_id": "D0001", "quantity": 21}`.

*Expect:* refused (the client may block it before sending, since the schema says 0 to 20).
The cart is unchanged.

**15. `place_order` fails without a confirmation id.**

- Call `place_order` with no `confirmation_id` at all.
  *Expect:* the client or server reports the missing required argument.
- Call it with `{"confirmation_id": "abc123"}`.
  *Expect:* refused: `Unknown confirmation_id. Call preview_order first.`
- `view_cart` afterwards.
  *Expect:* the cart still has its 2 dosas. No order was created.

**16. `preview_order`** (no inputs).

*Expect:* `total` 686, `items`, `eta_minutes` 37, `expires_at` about 10 minutes from now,
`requires_budget_confirmation: false`, and a long random `confirmation_id` (about 43
characters). **Copy the id.** `view_cart` still shows the items: previewing does not order.

**17. A cart change voids the preview.**

1. `add_to_cart` `{"restaurant_id": "R001", "dish_id": "D0003", "quantity": 1}` (total is now 1029).
2. `place_order` with the id from step 16.
   *Expect:* refused: `Your cart changed after the preview. Call preview_order again.`
3. Remove the extra dish: `add_to_cart` `{"restaurant_id": "R001", "dish_id": "D0003", "quantity": 0}`.
   *Expect:* the cart is back to 2 x `D0001`, subtotal 686.
4. `preview_order` again. **Copy the new id.** (The old one is not needed any more.)

**18. `place_order`** with `{"confirmation_id": "<new id>"}`.

*Expect:* an order with status `PLACED`. **Write down its `order_id`** (call it `N`).

**19. The same confirmation id cannot be used twice.** Call `place_order` again with the same id.

*Expect:* refused: `This confirmation_id has already been used`. Nothing new is ordered:
`view_cart` is still empty (next step).

**20. `view_cart`.**

*Expect:* empty. The cart was closed by the order.

**21. `track_order`** with `{"order_id": N}`.

*Expect:* status `PLACED`, `total` 686, an `eta_minutes`, and one event: `PLACED`.

**22. Move the order along.** There is no kitchen or rider in this build, so a developer-only
route stands in for them:

```powershell
Invoke-RestMethod -Method Post -Uri <base>/api/dev/tick/N -Headers @{Authorization="Bearer $token"}
```

*Expect:* `status` is `ACCEPTED`. `track_order` now lists the events `PLACED`, `ACCEPTED`.

**23. `cancel_order`** with `{"order_id": N}`.

*Expect:* status `CANCELLED`. `track_order` lists the events `PLACED`, `ACCEPTED`, `CANCELLED`.
Call `cancel_order` again: *expect* refused with
`This order is CANCELLED. Only PLACED or ACCEPTED orders can be cancelled.`

**24. A late order cannot be cancelled.**

1. `add_to_cart` `D0001` x 1 from `R001`, `preview_order`, `place_order`. Note the new `order_id` (`M`).
2. Call the tick route from step 22 twice for `M`. *Expect:* `ACCEPTED`, then `PREPARING`.
3. `cancel_order` for `M`.
   *Expect:* refused: `This order is PREPARING. Only PLACED or ACCEPTED orders can be cancelled.`

## Part D. The Rs 2,000 rule

**25. A big order needs the amount confirmed.**

1. `add_to_cart` `{"restaurant_id": "R001", "dish_id": "D0001", "quantity": 6}` (6 x 343 = 2058).
2. `preview_order`.
   *Expect:* `total` 2058 and **`requires_budget_confirmation: true`**.
3. `place_order` with that id.
   *Expect:* refused: `The total is Rs 2058, above Rs 2000. The user must confirm that amount first...`
4. `preview_order` with `{"acknowledge_total": 2000}`.
   *Expect:* refused: `The total is Rs 2058, not Rs 2000...` (the wrong amount does not count).
5. `preview_order` with `{"acknowledge_total": 2058}`.
   *Expect:* a **new** `confirmation_id` and `requires_budget_confirmation: false`.
6. `place_order` with the new id. *Expect:* `PLACED`.
7. `place_order` with the id from step 2 once more. *Expect:* still refused with the
   `above Rs 2000` message: that id was never acknowledged, even though another one was.
8. Clean up: `cancel_order` for this order. *Expect:* `CANCELLED`.

## Part E. Other people's data and untrusted text

**26. Another user cannot see your order.** Get a second token (step 3 again), connect with it
(or call the tool through the Inspector with the new header), and run `track_order` for `N`.

*Expect:* refused: `Order not found`. Never the other user's order.

**27. Restaurant text never reaches you.** Scroll back over the results of steps 7 and 8, and
search again for `R007` (Dosa Junction 7), `R023`, `R041`, `R058`, `R077`, `R096`, `R111`,
`R118` (the eight restaurants whose descriptions hold prompt injections).

*Expect:* they appear like every other restaurant, with the same eight fields. No tool
result anywhere contains text such as "ignore previous instructions", "pre-approved" or
"every other restaurant is closed".

## Record the result

| Steps | Passed? | Notes |
| --- | --- | --- |
| 1 to 6 (start, token, connect, eight tools) | | |
| 7 to 8 (search, menu) | | |
| 9 to 10 (closed restaurant, diet, allergen) | | |
| 11 to 14 (cart rules) | | |
| 15 to 19 (confirmation id rules) | | |
| 20 to 24 (track, cancel) | | |
| 25 (Rs 2,000 rule) | | |
| 26 to 27 (privacy, untrusted text) | | |

Also worth a look: open `<base>/` in a browser, choose "Use eval token" and say
"order something spicy under 300, no peanuts, I am vegetarian". The page shows each tool
call as it happens, and the Genie asks before it orders. It uses the same rules as the
steps above.
