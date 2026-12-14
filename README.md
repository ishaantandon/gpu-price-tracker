# GPU Cloud Price Tracker

Hourly GPU rental prices and availability from GPU clouds and marketplaces. The data comes from public APIs that need no key. The repo also has a survey of how to get data from 182 GPU cloud providers.

**Live site:** https://ishaantandon.github.io/gpu-price-tracker/

## What's in the site

- **All GPU offers.** Every offer the collector found: about 7,700 rows from 21 providers. You can filter by GPU, provider, pricing type, GPU count, maximum price and availability. The rows you've filtered can be downloaded as CSV.
- **Cheapest per GPU.** The lowest and median on-demand price for each GPU model.
- **All 182 providers.** For each provider, how its data can be collected: public API, API with a free key, scraping its website, or no public prices. Also its pricing page, status page and current status.
- **How this works.** Where each number comes from and what to watch out for.

## Sources

| Source | What it gives |
| --- | --- |
| Vast.ai | Each marketplace offer, with price, VRAM, location and host reliability |
| RunPod | Secure, community and spot prices, plus stock level per GPU |
| Akash Network | Median bid price, and how many GPUs of each model are free out of the total |
| Clore.ai | Every server, with price, GPUs, country and whether it's rented or free |
| Shadeform | Price and per-region availability for Lambda, Crusoe, Hyperstack, Massed Compute, Paperspace, Verda, Vultr, DigitalOcean, Denvr and others |
| Verda (DataCrunch) | On-demand and spot price per instance type and location |
| Vultr, Akamai/Linode | GPU plan prices |
| OVHcloud, Scaleway | GPU instance prices in EUR, also converted to USD |
| Microsoft Azure | GPU VM prices per region, on-demand and spot |
| Oracle Cloud | List price per GPU-hour |

## Layout

```
collector/collect.py   pulls every source and writes site/data/*.json (standard-library Python only)
site/                  the static website (index.html, app.js, style.css, data/)
probe/                 the one-off tests of all 182 providers (APIs and websites)
  providers.py         the provider list
  probe_apis.py        tests known pricing APIs
  probe_sites.py       checks each website for GPU names, prices, robots.txt and a status page
  compile.py           merges both into out/provider_data_access.csv / .json
docs/                  technical design for price monitoring, and the Europe/SE Asia provider list
```

## Run it locally

```
python collector/collect.py
cd site && python -m http.server 8000     # then open http://localhost:8000
```

To rerun the provider survey:

```
cd probe
python probe_sites.py out
python probe_apis.py out
python compile.py
```

## Automatic updates

`.github/workflows/collect-and-deploy.yml` runs every day at 06:17 UTC and can also be started from the Actions tab. It collects fresh prices, commits `site/data` to the repo and redeploys the site to GitHub Pages. Over time those daily commits build up a price history in git.

## Limits

- Vast.ai returns at most 64 offers per request. The collector asks for the cheapest 64 offers of each GPU model, once for single-GPU machines and once for multi-GPU machines, so expensive offers may be missing.
- Clore.ai lists prices per day, so they're divided by 24.
- Azure, Oracle, OVHcloud, Scaleway, Linode, Vultr and Verda publish prices but not stock levels.
- Not yet included: AWS (its price files are hundreds of MB per region), Google Cloud and other APIs that need a free key, and the providers whose prices are only on their website. The providers tab says how each one could be added.
