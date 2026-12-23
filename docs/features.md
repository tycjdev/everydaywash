# EverydayWash feature checklist

EverydayWash is a multi-tenant platform for laundry shops: each shop signs up and runs its own private account,
and the public home page is a map of every approved laundromat. This checklist compares EverydayWash with what
established laundry and dry-cleaning software offers (CleanCloud, Curbside Laundries, Starchup, Enhance POS,
SMRT, Laundroworks and similar), and says what EverydayWash covers.

● built and tested · ◐ partly · ✕ not built, with the reason

## Platform and tenants

| Feature | | Notes |
|---|---|---|
| Shop sign-up that creates a private account (tenant) | ● | Shop name, web address (slug), country, currency, time zone, owner account, first branch with a map pin |
| Tenant isolation on every query | ● | Postgres row-level security on every shop table (40 tables), forced for the app's database role; tests walk every table |
| Management app per shop under its own path, subdomain or custom domain | ● | `/s/<shop>/`; `<shop>.your-domain` with `EVERYDAYWASH_BASE_DOMAIN`; the shop's own domain by CNAME, with a check endpoint for on-demand certificates |
| Platform admin: approve, verify, suspend shops; moderate reported reviews | ● | Only approved, active shops appear on the public map |
| Plans, free trials and limits (branches, staff) | ● | Default plan and trial for new shops; limits enforced; trial and payment-due banners |
| Charging shops for their plan automatically | ✕ | The platform records "paid up to"; invoicing shops is done outside EverydayWash (by invoice or the platform's own card processor) |
| Any country: currency, tax, date, number and phone formats per shop | ● | ISO 4217 currencies with their decimals, locale-based dates and numbers, phone numbers stored in E.164 |
| Multiple branches per shop | ● | Each branch has its own pin, hours, services and public page |
| Email check for new shops, password reset by email (staff and platform admins) | ● | One-time links, hashed, expiring; reset ends every session |

## Public directory (the main domain)

| Feature | | Notes |
|---|---|---|
| Interactive map of registered laundromats | ● | Leaflet with OpenStreetMap tiles by default; tile provider is a setting |
| Search by shop name, city or place; "near me" | ● | Place search uses a configurable geocoder (Nominatim by default, can be turned off) |
| Filters: services, open now, pickup and delivery, self-service, drop-off | ● | "Open now" is worked out in each branch's own time zone |
| Public page per branch: address, hours, services and prices, photos, contact | ● | Shops choose what is public (prices, phone, email) |
| Customer order tracking (link or ticket number + phone) | ● | QR code on every ticket opens the tracking page |
| Online booking of pickups from the public page | ● | Lands as a request the shop confirms; the customer gets a confirmation message |
| Reviews and ratings | ● | Only from the tracking link of a completed order, so every review is from a real customer; shops reply and can report, the platform decides; ratings on the map and the shop page |
| Pay online from the tracking page | ● | Stripe Checkout on the shop's connected Stripe account |

## Shop staff and security

| Feature | | Notes |
|---|---|---|
| Roles: owner, manager, counter staff, driver | ● | Checked by the server on every request |
| Limit staff to some branches | ● | |
| Audit log of every change | ● | |
| Session security: HttpOnly cookies, CSRF tokens, sign-in throttling, Argon2 passwords | ● | |
| Clock in/out, staff hours, CSV for payroll | ● | Clock button on every page; managers correct entries (recorded) |
| PIN quick-switch at the counter | ● | Works only from a browser already signed in to that shop; throttled |

## Customers

| Feature | | Notes |
|---|---|---|
| Customer records: name, phone, email, address, notes, preferences | ● | Detergent, fold style, starch, hangers, and free-text notes |
| Search by name, phone, email, customer code | ● | |
| Order history per customer | ● | |
| Business accounts with monthly invoicing | ● | Orders handed over "on account"; one invoice per customer for a period; payments spread over its orders; printable |
| Several addresses per customer | ● | Used for pickups and deliveries |
| Marketing consent per channel, one-click unsubscribe | ● | |
| Store credit, loyalty points, prepaid packages | ● | Wallet on the customer page |

## Services and pricing

| Feature | | Notes |
|---|---|---|
| Services by category: wash & fold, dry cleaning, ironing, self-service, add-ons | ● | |
| Pricing per kg, per lb, per item, per load, per pair, per set | ● | |
| Minimum charges (for example minimum 3 kg) | ● | |
| Turnaround options with express surcharges (percent or fixed) | ● | |
| Price lists for customer groups or branches | ● | Overrides a service's base price |
| Tax: name, rate, prices including or excluding tax | ● | |
| Several tax rates per shop | ● | Each service can have its own rate; totals show tax per rate |
| Promo codes | ● | Percentage or amount; dates, minimum order, total uses, once per customer |

## Orders and production

| Feature | | Notes |
|---|---|---|
| Fast order entry at the counter | ● | Due date worked out from turnaround and opening hours |
| Bags and items tagged with barcode labels | ● | Code 128 tags, one per bag, "2 of 3" |
| Printable ticket and receipt (80 mm thermal or A4) with QR code | ● | |
| Status workflow and status board | ● | Received, washing, drying, folding, ready, out for delivery, completed, cancelled |
| Rack or shelf location; stain and damage notes | ● | |
| Garment photos for condition records | ● | Up to 20 per order, private to the shop |
| Split an order | ● | Items move to a new ticket with their share of the surcharge |
| Sending work out to a partner (dry-cleaning plant, tailor) | ● | Out and back recorded on the order |

## Payments and money

| Feature | | Notes |
|---|---|---|
| Payments and deposits: cash, card, e-wallet, bank transfer, store credit, package, other | ● | |
| Refunds | ● | Managers and owners only |
| Online card payments | ● | Payment links by Stripe Connect, recorded by a signed webhook (paid once even when Stripe retries) |
| Card terminals at the counter | ✕ | Needs a terminal vendor partnership and SDK (for example Stripe Terminal or Adyen); card payments are recorded by hand meanwhile |
| Invoices (monthly batch for business accounts) | ● | Print or save as PDF from the browser |
| End-of-day cash-up | ● | Expected cash from the day's payments, counted cash, difference, history |
| Prepaid packages (kg bundles, store credit) | ● | |
| Loyalty points | ● | Earned on completion, redeemed as store credit |

## Pickup and delivery

| Feature | | Notes |
|---|---|---|
| Pickup and delivery jobs with time windows | ● | From the public page, the customer page or the pickups board |
| Routes per driver and day, "best order" | ● | Nearest next stop from the branch, keeping earlier time windows first; map of the route |
| Driver's own day: stops, navigation link, call, money to collect, proof of delivery | ● | |
| Repeating pickups | ● | Weekly or every few weeks; the next two weeks are created automatically |

## Machines and supplies

| Feature | | Notes |
|---|---|---|
| Washers and dryers per branch, status, loads, breakdowns | ● | Starting a load moves its order to washing or drying |
| Supplies with stock moves and low-stock alerts | ● | Received, used, wasted, stock counts |
| Laundry card and coin-op machine payment integrations | ✕ | Machine payment systems (ESD, Card Concepts, Laundroworks and similar) need vendor agreements and their hardware APIs |

## Notifications

| Feature | | Notes |
|---|---|---|
| Customer messages on received, ready, out for delivery, completed, pickup confirmed | ● | SMS (Twilio or your own gateway by webhook) and email (SMTP); wording per shop; outbox with status |
| Late pickup reminders | ● | Once per order, after the shop's number of days |
| Marketing campaigns | ● | Only to customers who agreed; unsubscribe link in every message |

## Reports

| Feature | | Notes |
|---|---|---|
| Dashboard: today's orders, money taken, orders by status, overdue | ● | |
| Sales by day, service, payment method, branch, staff, customer; CSV | ● | Plus orders and customers CSV exports |

## Data model

Every shop table carries `tenant_id` and is protected by the same row-level security policy.

- Platform (no shop scope): `tenants`, `platform_users`, `sessions`, `auth_tokens`, `plans`
- Shop: `branches`, `branch_photos`, `users`, `counters`, `audit_events`, `time_entries`
- Customers: `customers`, `customer_addresses`, `credit_entries`, `loyalty_entries`, `customer_packages`
- Catalogue: `service_categories`, `services`, `price_lists`, `price_list_items`, `turnaround_options`, `tax_rates`,
  `promo_codes`, `packages`
- Orders: `orders`, `order_lines`, `order_tags`, `order_events`, `order_photos`, `payments`, `payment_links`,
  `partners`, `invoices`, `invoice_lines`, `cash_ups`
- Delivery: `pickups`, `routes`, `recurring_pickups`
- Floor: `machines`, `machine_loads`, `supplies`, `supply_moves`
- Messages: `notifications`, `campaigns`, `reviews`
