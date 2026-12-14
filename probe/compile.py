"""Merge site and API probe results into one verdict per provider.
Usage: python -I compile.py <out_dir>
"""
import csv, json, sys
from collections import Counter
sys.stdout.reconfigure(encoding="utf-8")
out = sys.argv[1]
sites = json.load(open(f"{out}/site_results.json", encoding="utf-8"))
apis = json.load(open(f"{out}/api_results.json", encoding="utf-8"))

# Public APIs that returned GPU data with no key, and what they give.
PUBLIC_API = {
    "Vast.ai": ("console.vast.ai/api/v0/bundles", "price, live availability, host reliability score, location, specs"),
    "RunPod": ("api.runpod.io/graphql (gpuTypes)", "secure/community/spot price, stock status"),
    "Akash Network": ("console-api.akash.network/v1/gpu-prices", "price range, available vs total GPUs per model"),
    "Clore.ai": ("api.clore.ai/v1/marketplace", "price, rented or free state per server, specs"),
    "Shadeform": ("api.shadeform.ai/v1/instances/types", "price and live availability per region for 14 clouds"),
    "Microsoft Azure": ("prices.azure.com/api/retail/prices", "price per SKU and region (no availability)"),
    "AWS": ("pricing.us-east-1.amazonaws.com bulk price files", "on-demand and reserved price per region (spot needs AWS credentials)"),
    "Oracle Cloud": ("apexapps.oracle.com/pls/apex/cetools/api/v1/products", "list price per GPU shape"),
    "Vultr": ("api.vultr.com/v2/plans", "price, regions per plan"),
    "Akamai / Linode": ("api.linode.com/v4/linode/types", "hourly and monthly price, region overrides"),
    "OVHcloud": ("api.ovh.com/1.0/order/catalog/public/cloud", "hourly and monthly price per GPU flavour"),
    "Scaleway": ("api.scaleway.com/product-catalog/v2alpha1/public-catalog/products", "price per product and zone"),
    "Verda (DataCrunch)": ("api.datacrunch.io/v1/instance-types", "on-demand, spot and dynamic price per type (availability needs key)"),
    "Cudo Compute": ("rest.compute.cudo.org/v1/vms/machine-types", "GPU machine types per data center"),
    "Koyeb": ("app.koyeb.com/v1/catalog/instances", "hourly and per-second price per GPU instance"),
    "Exoscale": ("api-*.exoscale.com/v2/instance-type", "instance types per zone (prices on website)"),
}
# Clouds whose price and availability also come through Shadeform's public API.
VIA_SHADEFORM = {"Lambda", "Crusoe", "Denvr Dataworks", "DigitalOcean", "Hyperstack", "Massed Compute",
                 "Scaleway", "Verda (DataCrunch)", "Vultr", "Boost Run"}
KEY_API = {}
for a in apis:
    if a["needs_key"] and a["provider"] not in PUBLIC_API:
        KEY_API[a["provider"]] = a["endpoint"].replace("GET ", "").replace("POST ", "")
GONE = {"TensorDock": "API shut down (HTTP 410: 'TensorDock is now Lightning AI')"}

rows = []
for s in sites:
    n = s["name"]
    ph, phs, gpus = s.get("price_hits", 0) or 0, s.get("price_hits_in_scripts", 0) or 0, s.get("gpus", []) or []
    if s["verdict"] in ("unreachable", "blocked by bot protection"):
        web = s["verdict"]
    elif gpus and ph:
        web = "prices in HTML"
    elif phs and (gpus or s.get("gpus_only_in_scripts")):
        web = "prices in page scripts/JSON"
    elif s.get("embedded_json") or (s.get("text_len", 0) < 1500 and s.get("scripts", 0) > 3):
        web = "rendered by JavaScript, no prices in source"
    elif gpus:
        web = "GPU models named, no prices"
    else:
        web = "no GPU prices on site"
    if n in GONE:
        method = "Scrape (API shut down)" if web.startswith("prices") else "Unavailable (API shut down)"
    elif n in PUBLIC_API:
        method = "Public API, no key"
    elif n in VIA_SHADEFORM:
        method = "Via Shadeform API" + (" + key API" if n in KEY_API else "")
    elif n in KEY_API:
        method = "API with free key"
    elif web == "prices in HTML":
        method = "Scrape HTML"
    elif web == "prices in page scripts/JSON":
        method = "Scrape page JSON"
    elif web == "rendered by JavaScript, no prices in source":
        method = "Needs headless browser (or no public prices)"
    elif web == "unreachable":
        method = "Unreachable"
    else:
        method = "No public prices (sales or quote)"
    data = PUBLIC_API.get(n, ("", ""))[1]
    if n in VIA_SHADEFORM and not data:
        data = "price and live availability per region (Shadeform)"
    if not data and method.startswith("Scrape"):
        data = "list prices only"
    rows.append({"provider": n, "group": s["group"], "method": method, "data_available": data,
                 "api_endpoint": PUBLIC_API.get(n, ("",))[0] or KEY_API.get(n, "") or GONE.get(n, ""),
                 "website_result": web, "pricing_url": s.get("pricing_url", s.get("homepage")),
                 "gpus_seen": " ".join(gpus), "price_sample": " | ".join(s.get("price_sample", [])[:2]),
                 "robots_ok": s.get("robots_ok", ""), "status_page_json": s.get("status_page", ""),
                 "status_now": s.get("status_now", "")})

with open(f"{out}/provider_data_access.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
json.dump(rows, open(f"{out}/provider_data_access.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
c = Counter(r["method"] for r in rows)
for k, v in c.most_common():
    print(f"{v:4}  {k}")
print("status pages:", sum(1 for r in rows if r["status_page_json"]))
for m in ("Unreachable", "Needs headless browser (or no public prices)", "API with free key", "Scrape page JSON"):
    print(f"\n{m}:", ", ".join(r["provider"] for r in rows if r["method"] == m))
