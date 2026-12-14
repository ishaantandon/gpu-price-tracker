# GPU Price Monitoring: Technical Design

Dec 9, 2026 · @ishaan · [Live doc](https://claude.ai/artifact/BivPuJAq78oxU3aF9CAV5U)

## Goal and scope

The aggregator collects GPU rental prices from about 90 providers, turns them into one common format, stores every price change, and shows each price with how recently it was checked. Marketplace prices (Vast.ai, RunPod Community, TensorDock) are checked every 5–15 minutes. Fixed price lists from GPU clouds and hyperscalers are checked every 6–24 hours.

Each record is one **offer**: a provider selling a GPU model in a configuration, at a price, in a region, under a pricing type, with an availability state.

| Field | Examples |
| --- | --- |
| GPU model and variant | H100 SXM 80GB, H100 PCIe, A100 80GB, RTX 4090 |
| GPU count per instance | 1, 2, 4, 8 |
| Pricing type | On-demand, spot or interruptible, reserved (1 month, 1 year) |
| Price | Per GPU-hour, in the original currency and in USD |
| Region and country | Frankfurt (DE), Singapore (SG), US-East |
| Bundled resources | vCPU, RAM, disk, network speed |
| Availability | Available, limited, sold out, unknown |
| Host trust (marketplaces) | Reliability score, verified or datacenter flag |

Not in the first version: storage and egress pricing, inference prices per token, and placing orders on a provider for the user.

## Data sources

Each provider is assigned the most reliable source it offers. An official API beats a JSON endpoint behind its website, which beats scraping HTML. Under 10% of providers should need hand-entered data.

| Tier | Method | Example providers | Check interval | Breaks how often |
| --- | --- | --- | --- | --- |
| 1. Official pricing API | Documented REST or GraphQL API, sometimes with a free API key | Vast.ai offer search, RunPod GraphQL, Lambda instance types, AWS Price List and spot price history, Azure Retail Prices, Google Cloud Billing Catalog | 5–15 min (marketplaces), 6–24 h (price lists) | Rarely; APIs are versioned |
| 2. Undocumented JSON | The JSON endpoint the provider's own pricing page loads, found in the browser's network tab | Many neoclouds and EU hosting companies | 1–6 h | Sometimes, after a site redesign |
| 3. HTML scraping | Fetch the pricing page and read the table; use a headless browser only when the page is built by JavaScript | Smaller hosting companies, Southeast Asian providers | 6–24 h | Often; needs breakage alerts |
| 4. Manual or partner feed | Prices entered by hand from a sales quote, or a CSV or feed the provider sends | Sovereign clouds and neoclouds that sell through sales teams | Weekly, plus a staleness flag | Not applicable |
| 5. Decentralized networks | Network or console APIs, or on-chain bid data | Akash, io.net | 15–60 min | Varies by network |

For every provider, record its source tier, endpoint, authentication, terms-of-service notes and the date it was last checked. Keep this in a provider registry table (see Database design), not in code.

The API names above come from memory. Confirm each endpoint and its rate limits when building that provider's adapter.

## Collection architecture

A scheduler puts one job per provider on a queue at that provider's check interval. Workers run the provider's adapter, save the raw response, and pass the offers to a single normalize-and-check step that writes to the database. Write it in Python, since httpx, Playwright, Pydantic and the scraping tools all work well there.

```mermaid
flowchart LR
    P[["Provider APIs and pages (external)"]]
    S["Scheduler<br/>per-provider interval, 5 min to 24 h"] --> Q["Job queue<br/>Redis + arq or Celery, retries, rate limits"]
    Q --> W["Adapter workers<br/>one adapter each: API, JSON or HTML"]
    W -- fetch --> P
    W --> R["Raw response store<br/>R2 or B2, gzipped, kept for reparsing"]
    W --> N["Normalize + check<br/>GPU aliases, USD, range and jump checks"]
    N --> D["TimescaleDB<br/>offers, price changes, hourly summaries"]
    N --> E["Price events<br/>confirmed changes, sent to a queue"]
    D --> A["API + CDN<br/>FastAPI, cached 60 s to 1 h"]
    A --> U["Website and users<br/>prices, history, public API with keys"]
    E --> L["User alerts<br/>email or webhook, provider changelog"]
```

A failed or suspect run stops at the check step. The website keeps showing the last good data, marked with how old it is.

Every provider implements the same small interface, so adding a provider means writing one file and adding one registry row:

```python
class Adapter(Protocol):
    provider: str               # matches providers.slug
    async def fetch(self) -> RawResponse: ...          # API call, JSON request or page fetch
    def parse(self, raw: RawResponse) -> list[Offer]: ...  # pure function, tested on stored pages
```

Keep `fetch` and `parse` separate. Then a parser fix can be run again over stored raw responses without contacting the provider. Limit how many jobs run at once for each domain in the queue (for example 1 per domain), so one slow provider cannot block the rest.

## Scraping practices

Scraping is the fallback. Do it politely, keep the raw page, and treat a sudden drop in the number of offers as a broken scraper, not a market change.

- **Fetching:** use plain HTTP (httpx) first. Use Playwright only for pages built by JavaScript. Most such pages call a JSON endpoint you can request directly, which is a tier 2 source.
- **Politeness:** make at most one request every few seconds per domain, follow robots.txt, send a clear user agent naming the aggregator with a contact URL, and cache responses using ETag and Last-Modified headers.
- **Terms of service:** before scraping a provider, read its terms and record the result in the registry. If a provider forbids scraping, ask it for a feed or an affiliate or partner API instead. Many providers want to be listed.
- **Keep the raw response:** save every raw response (gzipped JSON or HTML) to object storage, keyed by provider and timestamp. When the parser is fixed, the history can be parsed again, and every displayed price can be traced back to its source.
- **Parsers:** write one parser per provider and test it against stored real pages. A parser change must pass those tests before it is deployed.
- **Detecting breakage:** a run is suspect if it returns zero offers, if the offer count falls more than 50% from the 7-day median, if the page structure's hash changes, or if prices fall outside a plausible range (for example, an H100 below $0.50 or above $15 per GPU-hour). A suspect run is quarantined: the provider's last good data is kept, marked stale, and an alert is raised.
- **Blocking and CAPTCHAs:** do not try to bypass them. Slow down, and if the provider still blocks, move it to manual or partner data.

## Normalization

Every adapter returns the same offer object, so the rest of the system never handles provider-specific formats. The two hardest parts are matching GPU names and making prices comparable.

**Matching GPU names.** Keep a `gpu_models` catalog with one row per real GPU (for example `h100-sxm-80gb`) and an alias table that maps provider labels to it: "H100 80GB HBM3", "NVIDIA H100 SXM5", "h100_sxm". Each adapter looks up the provider's label in the alias table. An unknown label goes to a review queue and is never guessed, because PCIe versus SXM changes the price by 20–40%.

**Making prices comparable.**

1. Convert every price to per GPU-hour. Divide the price of an 8-GPU node by 8, and convert monthly prices at 730 hours per month.
2. Keep the original amount and currency, and also store USD converted with that day's exchange rate. EUR, GBP, SGD and INR are common. Save the rate that was used.
3. Record whether the price includes CPU, RAM and disk. On marketplaces they are often billed extra, so also store an estimated total price for a typical bundle.
4. Record the billing increment (per second, minute or hour) and the minimum commitment, if any.
5. Map regions to a country code, plus a city where it is known. This feeds the Europe and Southeast Asia filters.

The offer object (a Pydantic model or similar):

```json
{
  "provider": "runpod",
  "external_id": "community:NVIDIA H100 PCIe:EU-RO-1",
  "gpu_model": "h100-pcie-80gb",
  "gpu_count": 1,
  "pricing_type": "on_demand",
  "price_original": 1.99,
  "currency": "USD",
  "price_usd_per_gpu_hour": 1.99,
  "includes": {"vcpu": 16, "ram_gb": 188, "disk_gb": 0},
  "region": "EU-RO-1",
  "country": "RO",
  "availability": "available",
  "host_reliability": null,
  "observed_at": "2026-12-09T10:15:00Z",
  "source_tier": 1,
  "raw_ref": "s3://raw/runpod/2026-12-09T10-15-00Z.json.gz"
}
```

The values in this example are for illustration only.

## Database design

Use PostgreSQL with the TimescaleDB extension. Store a price only when it changes, not on every check, and keep hourly summaries for charts. Raw responses stay in object storage (S3, Cloudflare R2 or Backblaze B2), not in the database.

| Table | What a row holds | Main columns | Size and retention |
| --- | --- | --- | --- |
| `providers` | One provider and how it is collected | slug, name, type (marketplace, neocloud, hyperscaler, decentralized), HQ country, source tier, endpoint, auth, ToS notes, check interval, enabled | About 100 rows |
| `gpu_models` | One real GPU | slug, vendor, family, variant (SXM or PCIe), VRAM GB, launch year | About 60 rows |
| `gpu_aliases` | A provider's label for a GPU | provider_id, raw_label, gpu_model_id | Grows slowly |
| `regions` | A provider's region | provider_id, raw_region, country, city, continent | Hundreds of rows |
| `offers` | One thing you can rent | provider_id, external_id, gpu_model_id, gpu_count, pricing_type, region_id, included vCPU, RAM and disk, first_seen, last_seen, is_active | Tens of thousands; kept |
| `price_changes` (hypertable) | A price or availability that held from one time to another | offer_id, price_original, currency, price_usd_per_gpu_hour, availability, valid_from, valid_to (null while current) | Kept indefinitely; compressed after 30 days |
| `price_hourly` (continuous aggregate) | Summary per GPU, provider, country and hour | min, 25th percentile, median, max, offer count | Kept indefinitely |
| `scrape_runs` | One run of a provider's collector | provider_id, started_at, duration, status, offers_seen, offers_changed, error, raw_ref | 90 days |
| `fx_rates` | A daily exchange rate | date, currency, usd_rate | Kept indefinitely |

**Write path.** For each offer in a run, look up its current `price_changes` row. If the price and availability are unchanged, update only `offers.last_seen`. If either changed, set `valid_to` on the current row and insert a new one. Offers not seen for 3 runs in a row are marked inactive and their current row is closed.

**Why store changes only:** a marketplace with 5,000 offers checked every 10 minutes would add about 720,000 snapshot rows a day. Most of those would repeat the previous price, and the hourly summary already answers the charting questions.

**Indexes:** `(gpu_model_id, pricing_type, price_usd_per_gpu_hour)` on current rows, to find the cheapest offers. `(offer_id, valid_from DESC)` for an offer's price history. `(provider_id, started_at DESC)` on `scrape_runs`.

For the cheapest-H100-by-country page, use a materialized view of current offers refreshed after each run. Keep it in Redis if the database becomes the bottleneck.

## Change detection and data quality

Every price change goes through checks before it is shown. Real changes become events that users can subscribe to.

**Checks on each run, before writing:**

- **Plausible range:** the price falls within a range set for that GPU model, for example $0.50–$15 per GPU-hour for an H100. Prices outside it are quarantined.
- **Large jumps:** a change of more than 40% from the offer's last price on a fixed-price provider is held for a second run to confirm it. Marketplaces skip this rule because their prices really do swing.
- **Run size:** the offer count is compared with the provider's 7-day median, as described under Scraping practices.
- **Unknown labels:** offers with an unknown GPU label or region are stored but hidden until they are mapped.
- **Cross-checks:** a weekly job compares each provider's cheapest H100 with a spot-checked value from its website and flags differences over 10%.

**Events:** when a price change is confirmed, write a `price_events` row (offer, old price, new price, percent change, time) and publish it to a queue. Consumers:

- Price alerts for users, for example "H100 under $2.00/hr in the EU", sent by email, webhook or Telegram.
- A public changelog per provider, for example "RunPod Secure H100 SXM: $3.99 → $4.39".
- Cache invalidation for the API.

**Freshness:** every offer has an `observed_at` time. The site greys out offers older than three times their provider's check interval, and removes them after 7 days without being seen.

## Serving

A read-only API (FastAPI) sits behind a CDN cache. The website and any outside users of the API read only from it, never from the scrapers.

| Endpoint | Returns | Cache time |
| --- | --- | --- |
| `GET /v1/offers?gpu=h100-sxm-80gb&region=eu&pricing=on_demand&sort=price` | Current offers, filtered and paged | 60 s |
| `GET /v1/gpus/{gpu}/summary?region=sea` | Cheapest, median and offer count per provider | 5 min |
| `GET /v1/gpus/{gpu}/history?interval=1d&from=...` | Price history from `price_hourly` | 1 h |
| `GET /v1/providers/{slug}` | Provider details, data source, last successful run, changelog | 5 min |
| `GET /v1/status` | Freshness of each provider's data, for the public status page | 60 s |

On the website, every price shows when it was checked (for example "checked 4 min ago") and a link to the provider. Marketplace offers also show the host's reliability score and whether it is a datacenter or community host. Provide a public API with an API key and a rate limit; it can later become a paid tier.

## Operations

The system can start on one or two small servers for roughly $50–150 a month. The main operational work is noticing a broken scraper within an hour.

**Monitoring the scrapers.**

- **Freshness target:** each provider has a target for how long since its last good run, for example 30 minutes for marketplaces and 36 hours for price lists. A missed target pages the on-call person (to start with, you).
- **Per-run metrics:** duration, HTTP errors, offers seen, offers changed and quarantined changes, exported to Prometheus and Grafana or to a hosted service such as Grafana Cloud or Better Stack.
- **Errors:** exceptions go to Sentry with the provider and run ID attached.
- **Daily digest:** providers that are stale, new unknown GPU labels, quarantined prices, and the largest price changes.

**Hosting (approximate monthly costs, check current prices):**

| Component | Option | Approx. cost |
| --- | --- | --- |
| Workers and scheduler | One VPS with 4 vCPU and 8–16 GB RAM (Hetzner, OVHcloud or similar); Playwright needs the RAM | $15–40 |
| Database | Postgres with TimescaleDB, on the same VPS at first, later managed (Timescale Cloud, Neon or Supabase) | $0–50 |
| Raw response storage | Cloudflare R2 or Backblaze B2 | Under $5 |
| API and website | Cloudflare in front, API on the same VPS or a small container host | $0–20 |
| Monitoring and errors | Grafana Cloud, Better Stack and Sentry free tiers | $0–30 |
| Proxies (only if a provider needs them and allows it) | Datacenter proxy pool | $0–50 |

**Deployment:** Docker Compose on the VPS at first, with GitHub Actions running parser tests against stored real pages on every push.

## Build plan and open questions

Build in four phases. Start with the 10 providers that have APIs, so the pipeline works end to end before any scraping.

1. **Phase 1, foundation:** database schema, GPU catalog and aliases, adapter interface, and the scheduler. Adapters for Vast.ai, RunPod, Lambda, TensorDock, AWS, Azure and Google Cloud. A basic offers API and table page.
2. **Phase 2, coverage:** tier 2 and 3 adapters for about 30 providers in Europe and Southeast Asia, starting with Hetzner, Scaleway, OVHcloud, Verda, Hyperstack, Nebius, Vultr and Alibaba. Keep raw responses, run the quality checks, and add the freshness status page.
3. **Phase 3, history and alerts:** hourly summaries, price history charts, price events, user alerts and the per-provider changelog.
4. **Phase 4, scale and partners:** the remaining providers, manual and partner feeds, the public API with keys, and adding managed services as load grows.

**Open questions**

- [ ] Main currency on the site: USD only, or EUR and INR shown too?
- [ ] Show spot and interruptible prices next to on-demand, or on a separate tab?
- [ ] Which providers should be asked for an affiliate or partner feed instead of being scraped?
- [ ] How to compare marketplace prices that exclude CPU, RAM and disk with all-inclusive prices: an estimated total price, or a filter?
- [ ] Legal review of scraping terms for EU providers, and GDPR for stored user alert emails.
