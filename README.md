# <img src="frontend/favicon.svg" width="36" alt=""> EverydayWash

EverydayWash is a platform for laundry shops. Any laundromat, wash-and-fold or dry cleaner, in any country, signs
up and gets its own private account to run the shop: customers, services and prices, orders with printed
tickets and bag tags, a status board, payments, pickups and deliveries with driver routes, machines and
supplies, invoices for business customers, packages and loyalty, customer texts and emails, reports and staff
hours. The main site is a public map of every approved laundromat, with a page per shop where customers book
pickups, read reviews and track their orders.

![The public map with three laundromats near the customer](docs/img/map.jpg)

**New here?** [Watch the setup guide](https://youtu.be/ir6g0fN0x-Q) or [read it](https://tycj.dev/blog/everydaywash-laundromat-app-guide/).

| | |
| --- | --- |
| ![The status board: received, washing, drying, folding](docs/img/board.jpg) | ![A driver's morning route with numbered stops](docs/img/route.jpg) |

[docs/features.md](docs/features.md) compares EverydayWash with established laundry software (CleanCloud, Curbside
Laundries, Starchup, Enhance POS, SMRT, Laundroworks) feature by feature, and says plainly the two things it
doesn't do: card terminals and coin-op machine payment systems.

## Run it (one command)

You need Docker with Compose.

```sh
git clone https://github.com/tycjdev/everydaywash.git && cd everydaywash
cp .env.example .env        # then set EVERYDAYWASH_DB_PASSWORD and the platform admin
docker compose up -d --build
```

Open http://localhost:8080. Compose starts three containers: the database, the web server, and a worker
that sends customer messages, reminders and repeating pickups.

## Demo

With `EVERYDAYWASH_DEMO=true` (the default in `.env.example`) the first start loads:

- **TYCJdev Laundry**, Seattle: US dollars, 10.35% sales tax added on top, pounds, three branches, about 100 orders over three weeks, plus machines (one broken), supplies (one running
  low), a driver's route for today, an online pickup request, a weekly pickup for a business customer, orders
  on account ready to invoice, reviews, promo codes `WELCOME10` and `SPRING5`, packages, a campaign draft and
  PINs for quick switching (counter 2468, manager 1357).
- **Rinse & Repeat Laundromat**, Austin, Texas: US dollars, 8.25% sales tax added on top, pounds, two branches,
  about 100 orders.
- Nine more laundromats on the map, in Makati, Lisbon, London, Nairobi, Tokyo, Mexico City, Melbourne, Toronto and
  Berlin, each with its own currency, tax, language and opening hours, and one shop in Dubai waiting for
  approval.

Every demo account uses the password **Demo-laundry-1**.

| Where | Sign in at | Email | Role |
|---|---|---|---|
| TYCJdev Laundry | http://localhost:8080/s/tycjdev/ | owner@tycjdev.demo | Owner |
| | | manager@tycjdev.demo | Manager |
| | | counter@tycjdev.demo | Counter staff (Capitol Hill branch only) |
| | | driver@tycjdev.demo | Driver |
| Rinse & Repeat Laundromat | http://localhost:8080/s/rinse-repeat/ | owner@rinserepeat.demo | Owner |
| | | manager@rinserepeat.demo, counter@…, driver@… | Manager, counter staff, driver |
| Platform admin | http://localhost:8080/admin | admin@everydaywash.demo | Approves shops for the map |

The sign-in pages of the two demo shops have buttons that sign you in as each role. Sign in to both shops in the same
browser to see that each one only ever sees its own customers and orders.

For real use, set `EVERYDAYWASH_DEMO=false` before the first start. If you already started with the demo, remove
its data with `docker compose down -v` and start again.

## How it fits together

| Address | What it is |
|---|---|
| `/` | The public map: search by shop, city or place, "near me", filters for services, open now, pickup and delivery, self-service and drop-off |
| `/l/<shop>/<branch>` | A shop's public page: photos, address, opening hours, services and prices, map, contact, order tracking |
| `/t/<code>` | Order tracking for a customer (the QR code on every ticket opens it) |
| `/track` | Track an order with the ticket number and the last 4 digits of the phone number |
| `/pricing` | What laundries get, and the plans |
| `/signup` | A new shop signs up: name and web address, country, currency, tax, map pin, hours, owner account |
| `/s/<shop>/` | The shop's own management app, for its staff |
| `<shop>.your-domain` | The same app on a subdomain, when `EVERYDAYWASH_BASE_DOMAIN` is set |
| the shop's own domain | The same app on a domain the shop sets in Settings and points here by CNAME |
| `/admin` | Platform admin: approve, verify, suspend shops; plans and trials; Stripe accounts; reported reviews |
| `/unsubscribe/<code>` | One-click stop for marketing messages (every campaign message links here) |
| `/api/webhooks/stripe` | Where Stripe reports online payments |
| `/api/webhooks/paddle` | Where Paddle reports shops' subscriptions |
| `/api/docs` | The API, documented |

### Shops sign up, then get approved for the map

A new shop can use its account straight away. Its branches appear on the public map once a platform admin
approves the shop at `/admin` (or set `EVERYDAYWASH_AUTO_APPROVE=true`). Admins can also mark a shop verified,
take it off the map with a note the shop sees, or suspend it, which stops its staff from working in it.

Each branch decides whether it is on the map and whether its phone and email are shown; the shop decides whether
its prices are shown. Services without a price never appear publicly.

### Any country

Nothing about a country is built in. Each shop sets its country, currency (any ISO 4217 currency, with its own
number of decimals, so yen have none and dinars have three), time zone, language and region for dates and
numbers, kilograms or pounds, and its tax: name (VAT, GST, IVA, sales tax…), rate, and whether prices include it.
Phone numbers are checked against the country's rules and stored in international form, so +63 917 555 0101 and
0917 555 0101 are the same customer. Opening hours and due times are worked out in each branch's own time zone.

## Who can do what

| | Owner | Manager | Counter staff | Driver |
|---|---|---|---|---|
| Take orders, customers, print tickets and tags | yes | yes | yes | no: only orders on their own route |
| Pickups and routes, machines, supplies, cash-up | yes | yes | yes | own route only |
| Move orders along the board | yes | yes | yes | delivery orders: out for delivery, completed |
| Take payments | yes | yes | yes | for orders on their own route |
| Discounts, price changes on an order, refunds, cancel, reopen, hand over unpaid | yes | yes | no | no |
| Services and prices, promo codes, packages, branches, people, staff hours | yes | yes | no | no |
| Reports, invoices, customer messages and campaigns, audit log | yes | yes | no | no |
| Shop settings: currency, tax, formats | yes | no | no | no |

Anyone can be limited to some branches, and then can't see or change the others. New staff choose their own
password before they can do anything, and a new password signs their other devices out. The server checks the role and the branch on every request.

## Everyday use

- **New order**: find the customer by name, phone or code (or add them), tap services, type the weight or count.
  Minimum charges, the price list, the express surcharge and tax are worked out as you go, and the due time
  follows the turnaround and the branch's opening hours. Take a deposit or full payment, then create and print.
- **Ticket and tags**: the ticket (80 mm receipt printer) has the ticket number as a barcode and a QR code for
  the customer's tracking page. Each bag gets a label with its own barcode (62 × 40 mm label printer). A full
  page receipt is there for business customers.
- **Status board**: received, washing, drying, folding, ready, out for delivery, completed. Press a card's button
  or drag it to the next column. Late orders are marked red. Marking ready asks for the rack; handing over asks
  for any money still owed and works out the change.
- **Scanning**: any USB or Bluetooth barcode scanner works. Scan a bag tag, a ticket or a ticket's QR code into
  the search box at the top of every page to open the order.
- **On the order page**: photos of stains or damage, split items onto their own ticket, send items to a partner
  plant and back, pay from a package or store credit, or send the customer an online payment link.
- **Pickups & deliveries**: online requests from the public page wait for you to confirm. Put stops on a route,
  give it a driver and press "Best order". Drivers see their own day under "My route", with a link to
  directions, the customer's number, any money to collect, and a Done button that records who received it.
- **Machines**: start a load with the order's ticket (it moves to washing or drying), finish it, or report a
  machine broken with a note.
- **Closing**: count the drawer under Cash-up; EverydayWash works out the cash you should have from the day's
  payments.
- **Business customers**: hand their orders over "on account", then create the month's invoices in one go.
- **Messages**: turn on texts or emails per event, change the wording, and see every message in the outbox.
  Campaigns go only to customers who agreed to marketing, with an unsubscribe link.
- **Counter PIN**: each person can set a PIN under My account; "Switch" at the top hands a signed-in counter to
  a colleague without signing out.

## Isolation between shops

Every table that holds a shop's data carries the shop's id and is protected by Postgres row-level security,
forced even for the table owner. The app connects, then switches to a database role (`everydaywash_app`) that can't
bypass those rules, and every transaction is told which shop it works for. A query that forgets to say which
shop sees nothing at all. The public map and the platform admin work across shops on purpose, and pick each
field they show by hand.

The tests check this from both ends: through the API (one shop's staff can't read, change or price against
another shop's records, and a session cookie only works at its own shop) and in the database (with one shop's
scope, every shop table hides the other shop's rows, and inserting into another shop is refused).

## Maps and place search

The map uses [Leaflet](https://leafletjs.com/) with OpenStreetMap tiles, and place search uses OpenStreetMap's
Nominatim. Both are free but have usage policies: the public servers are for light use, need the attribution
shown on the map, and may block heavy traffic ([tile policy](https://operations.osmfoundation.org/policies/tiles/),
[Nominatim policy](https://operations.osmfoundation.org/policies/nominatim/)). For a real launch, point
`EVERYDAYWASH_TILE_URL` at a tile provider (MapTiler, Stadia, Thunderforest and others have free tiers) or your own
tile server, and `EVERYDAYWASH_GEOCODER_URL` at a geocoder with a Nominatim-style API, or leave it empty to turn
place search off. The page's security policy follows these settings automatically.

## Customer messages

Shops choose which events send a message and what it says. The platform supplies the senders:

- **Email**: set `EVERYDAYWASH_SMTP_URL` (for example `smtps://user:password@smtp.example.com:465`) and
  `EVERYDAYWASH_MAIL_FROM`. Password reset and email-check links use the same server. Without it, those links are
  written to the web server's log so a self-hosted install can still recover an account.
- **Text messages**: `EVERYDAYWASH_SMS_PROVIDER=twilio` with the account SID, auth token and sending number, or
  `webhook` to POST `{"to", "from", "body"}` as JSON to your own SMS gateway (useful in countries Twilio doesn't
  serve well).

Messages queue in the database and the worker sends them within a minute, retrying three times. Without a
sender set up they show as "not sent" in the shop's outbox, so nothing is lost silently.

## Online payments

Customers can pay on their tracking page, and staff can send a payment link for an order or an invoice. This
uses [Stripe Connect](https://stripe.com/connect): each shop has its own Stripe account connected to the
platform's, and the money goes to the shop.

1. Set `EVERYDAYWASH_STRIPE_SECRET_KEY` to the platform's secret key.
2. In Stripe, add a webhook to `https://<your domain>/api/webhooks/stripe` for `checkout.session.completed`
   and set `EVERYDAYWASH_STRIPE_WEBHOOK_SECRET` to its signing secret.
3. Connect each shop's Stripe account in your Stripe dashboard, then enter its account ID (`acct_…`) for the
   shop under `/admin` → Plan. Shops can't set this themselves, so a shop can't point payments at someone
   else's account.

Payments are recorded only from Stripe's signed webhook, once, even when Stripe sends it again. When the amount owed
changes, the old link is closed. If a customer pays a link after also paying in cash, or after the order was
cancelled, the money becomes their store credit instead of getting lost.

## Plans for shops

`/pricing` shows laundries the plans; signing up starts a free trial with no card. Under `/admin` → Plans, set each
plan's price, trial and limits on branches and staff accounts, and pick the default plan. The owner subscribes,
changes plan, cancels and opens receipts under **Billing** in the shop app.

When a trial or paid period ends, the owner is emailed and sees a banner. Seven days later the shop can't take new
orders until it pays or moves to a free plan. Nothing is deleted, and orders already taken can still be finished.

Payments go through [Paddle](https://www.paddle.com/), which sells on your behalf, handles sales tax and works for
sellers in countries Stripe doesn't support. `EVERYDAYWASH_BILLING` picks the mode:

| Mode | What happens |
|---|---|
| `off` | No online payment. Bill shops yourself and record "paid up to" on each shop under `/admin` |
| `test` | A pretend checkout inside the app: no card, no money, no Paddle account. Never use it for real shops |
| `sandbox` | Paddle's sandbox with its test cards |
| `live` | Real payments |

For `sandbox` or `live`:

1. In Paddle, create a product with one monthly price per plan, and paste each price ID (`pri_…`) into its plan
   under `/admin` → Plans. The price shown here must match the price in Paddle.
2. Set `EVERYDAYWASH_PADDLE_API_KEY` and `EVERYDAYWASH_PADDLE_CLIENT_TOKEN` (Paddle → Developer tools → Authentication),
   and set your site as the default payment link under Checkout settings.
3. Add a notification destination for `https://<your domain>/api/webhooks/paddle` with all `subscription.*` events and
   `transaction.completed`, and put its secret in `EVERYDAYWASH_PADDLE_WEBHOOK_SECRET`.

A plan is switched on only by what Paddle says, in a signed message or an answer from its API, never by the browser.

## Custom domains

A shop can enter its own domain (for example `laundry.yourname.com`) under Settings and point it here with a
CNAME record. Your web server needs a certificate for it. With Caddy, on-demand TLS does this; set its `ask`
URL to `https://<your domain>/api/public/domain-check`, which answers only for domains a shop has registered:

```
{
  on_demand_tls {
    ask https://everydaywash.example/api/public/domain-check
  }
}
https:// {
  tls { on_demand }
  reverse_proxy web:8080
}
```

## Your data

The database lives in the `db-data` Docker volume. Back it up regularly:

```sh
docker compose exec db pg_dump -U everydaywash -Fc everydaywash > everydaywash-$(date +%F).dump
```

Restore into an empty database with `pg_restore -U everydaywash -d everydaywash --clean everydaywash-YYYY-MM-DD.dump`.
Branch and order photos are stored in the database, so the dump has everything.

Add another platform admin with `docker compose exec web python -m everydaywash.cli create-admin EMAIL NAME`.

## Production checklist

- Serve it over HTTPS behind a reverse proxy and set `EVERYDAYWASH_COOKIE_SECURE=true`, `EVERYDAYWASH_PUBLIC_URL` to
  the real address and `EVERYDAYWASH_TRUSTED_PROXIES` to the proxy's address.
- For shop subdomains, add a wildcard DNS record and certificate for `*.your-domain` and set
  `EVERYDAYWASH_BASE_DOMAIN=your-domain`.
- Use your own map tiles and geocoder (see above).
- The Compose file's database user is a superuser, which the app only uses to run migrations and then drops
  for the restricted role. On a managed database, give EverydayWash a login that owns the schema and can create
  roles instead of a superuser.
- Set up email (needed for password reset) and, if you want them, SMS and Stripe (see above).
- Keep the worker container running: it sends messages and reminders and creates repeating pickups.
- Sign-in, sign-up, PIN switching, password reset, pickup booking, reviews and tracking lookups are rate-limited
  per server process.

## Development

```sh
cd backend
python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
# a Postgres 16 with a superuser everydaywash/everydaywash and databases everydaywash and everydaywash_test
alembic upgrade head && python -m everydaywash.demo
EVERYDAYWASH_STATIC_DIR=../frontend uvicorn everydaywash.main:app --reload --port 8080
python -m everydaywash.cli worker   # in another terminal, to send messages
pytest                       # 62 server tests, including the isolation tests
```

The web pages are plain JavaScript modules with no build step. `tests-e2e/` has three walk-throughs that run
the real pages in a simulated browser against a server with the demo data: the public site (map, filters, shop
pages, sign-up with the map pin, platform approval), a shop's app (an order from counter to handover, tickets,
tags, board, payments, customers, prices, people, roles and isolation), and everything added since (promo
codes, photos, split, partners, packages, machines, supplies, pickups and routes, the driver's day, cash-up,
invoices, reports, messages, campaigns, reviews, PIN switching, the time clock, plans, password reset, public
booking, reviews and unsubscribe). See `tests-e2e/README.md`.

## Project layout

```
backend/everydaywash/        FastAPI app: models, row-level security scope (db.py), routes, pricing, hours, barcodes,
                         notify.py (messages), online_payments.py (Stripe), worker.py (background jobs)
backend/migrations/      Alembic migrations, including the security policies
backend/tests/           Server tests (pytest, against Postgres)
frontend/                Public site (index.html) and shop app (app.html); Leaflet is vendored
tests-e2e/               Simulated-browser walk-throughs
docs/features.md         Feature checklist against industry software
```

## Licence

EverydayWash is free to use and change under the [MIT licence](LICENSE).

Leaflet is BSD-2-Clause (see `frontend/vendor/leaflet/LICENSE`). Map data © OpenStreetMap contributors.
