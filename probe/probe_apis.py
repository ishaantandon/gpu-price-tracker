"""Call known public pricing APIs and report what GPU data each returns.

No API keys are used: endpoints that need one are recorded as such.
Usage: python -I probe_apis.py <out_dir>
"""
import gzip, json, re, sys, ssl, zlib, urllib.request, urllib.error
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UA = "Mozilla/5.0 (compatible; GPUPriceProbe/0.1; one-off research check)"
ctx = ssl.create_default_context()


def call(url, data=None, headers=None, max_bytes=20_000_000):
    h = {"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip, deflate"}
    h.update(headers or {})
    body = json.dumps(data).encode() if data is not None else None
    if body:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=40, context=ctx) as r:
            raw = r.read(max_bytes)
            enc = r.headers.get("Content-Encoding", "")
            raw = gzip.decompress(raw) if enc == "gzip" else zlib.decompress(raw) if enc == "deflate" else raw
            txt = raw.decode("utf-8", "replace")
            try:
                return r.status, json.loads(txt)
            except Exception:
                return r.status, txt[:300]
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read(400).decode("utf-8", "replace")
        except Exception:
            return e.code, ""
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:150]}"


def h100(s):
    return bool(re.search(r"h100", json.dumps(s) if not isinstance(s, str) else s, re.I))


results = []


def rec(provider, endpoint, status, works, auth, fields, sample, note=""):
    results.append({"provider": provider, "endpoint": endpoint, "http_status": status, "works_without_key": works,
                    "needs_key": auth, "fields": fields, "sample": sample, "note": note})
    print(f"{provider:22} {str(status):5} works={works} key={auth} | {sample[:150]}")


# 1. Vast.ai offer search (public)
q = {"verified": {"eq": True}, "rentable": {"eq": True}, "gpu_name": {"eq": "H100 SXM"}, "type": "on-demand", "limit": 500}
url = "https://console.vast.ai/api/v0/bundles/?q=" + urllib.request.quote(json.dumps(q))
st, j = call(url)
if isinstance(j, dict) and j.get("offers") is not None:
    offers = j["offers"]
    prices = sorted(o["dph_total"] / max(o["num_gpus"], 1) for o in offers if o.get("dph_total"))
    rel = [o.get("reliability2") or o.get("reliability") for o in offers]
    rel = [r for r in rel if r]
    sample = f"{len(offers)} H100 SXM offers; $/GPU-hr min {prices[0]:.2f}, median {prices[len(prices)//2]:.2f}; reliability median {sorted(rel)[len(rel)//2]:.3f}; countries {len({o.get('geolocation','')[-2:] for o in offers})}" if prices else f"{len(offers)} offers"
    rec("Vast.ai", "GET console.vast.ai/api/v0/bundles", st, True, False,
        "price/hr, GPU count, VRAM, CPU, RAM, disk, bandwidth, reliability score, geolocation, rentable state", sample)
else:
    rec("Vast.ai", "GET console.vast.ai/api/v0/bundles", st, False, None, "", str(j)[:200])

# 2. RunPod GraphQL
gq = {"query": "query { gpuTypes { id displayName memoryInGb secureCloud communityCloud securePrice communityPrice lowestPrice(input:{gpuCount:1}) { minimumBidPrice uninterruptablePrice stockStatus } } }"}
st, j = call("https://api.runpod.io/graphql", gq)
if isinstance(j, dict) and j.get("data", {}) and j["data"].get("gpuTypes"):
    g = j["data"]["gpuTypes"]
    hh = [x for x in g if "H100" in (x.get("displayName") or "")]
    rec("RunPod", "POST api.runpod.io/graphql gpuTypes", st, True, False,
        "secure/community price, spot bid, stock status per GPU type", f"{len(g)} GPU types; H100 rows: " + "; ".join(f"{x['displayName']} sec {x.get('securePrice')} com {x.get('communityPrice')} stock {(x.get('lowestPrice') or {}).get('stockStatus')}" for x in hh[:3]))
else:
    rec("RunPod", "POST api.runpod.io/graphql gpuTypes", st, False, True, "", str(j)[:200])

# 3. TensorDock (v0 marketplace hostnodes)
st, j = call("https://marketplace.tensordock.com/api/v0/client/deploy/hostnodes")
ok = isinstance(j, dict) and j.get("hostnodes")
rec("TensorDock", "GET marketplace.tensordock.com/api/v0/client/deploy/hostnodes", st, bool(ok), not ok,
    "per-host GPU models, counts available, $/hr, location" if ok else "", f"{len(j['hostnodes'])} host nodes" if ok else str(j)[:200])
st, j = call("https://dashboard.tensordock.com/api/v2/hostnodes")
rec("TensorDock", "GET dashboard.tensordock.com/api/v2/hostnodes", st, isinstance(j, (dict, list)) and st == 200, st in (401, 403), "", str(j)[:200])

# 4. Akash console API
for path in ("/v1/gpu-prices", "/v1/gpu"):
    st, j = call("https://console-api.akash.network" + path)
    ok = st == 200 and isinstance(j, (dict, list))
    rec("Akash Network", "GET console-api.akash.network" + path, st, ok, False if ok else None,
        "per-model availability (allocated/total) and bid prices" if ok else "", (json.dumps(j)[:220]) if ok else str(j)[:200])

# 5. Clore.ai marketplace
st, j = call("https://api.clore.ai/v1/marketplace")
ok = isinstance(j, dict) and j.get("servers")
rec("Clore.ai", "GET api.clore.ai/v1/marketplace", st, bool(ok), not ok, "per-server GPUs, price, rented state" if ok else "",
    f"{len(j['servers'])} servers listed" if ok else str(j)[:200])

# 6. Hyperbolic marketplace
st, j = call("https://api.hyperbolic.xyz/v1/marketplace", {"filters": {}})
ok = st == 200 and isinstance(j, dict)
rec("Hyperbolic", "POST api.hyperbolic.xyz/v1/marketplace", st, ok, not ok, "nodes, GPU model, price, availability" if ok else "",
    (f"{len(j.get('instances', []))} instances" if ok else str(j)[:200]))

# 7. Lambda (expect key required)
st, j = call("https://cloud.lambda.ai/api/v1/instance-types")
rec("Lambda", "GET cloud.lambda.ai/api/v1/instance-types", st, st == 200, st in (401, 403), "price_cents_per_hour, regions with capacity (with key)", str(j)[:160])

# 8. Azure Retail Prices (public)
flt = "serviceName eq 'Virtual Machines' and contains(armSkuName,'H100') and priceType eq 'Consumption'"
st, j = call("https://prices.azure.com/api/retail/prices?$filter=" + urllib.request.quote(flt))
if isinstance(j, dict) and "Items" in j:
    it = [x for x in j["Items"] if "Spot" not in x.get("skuName", "") and "Low Priority" not in x.get("skuName", "") and "Windows" not in x.get("productName", "")]
    s = "; ".join(f"{x['armSkuName']} {x['armRegionName']} ${x['retailPrice']}/hr" for x in it[:3])
    rec("Microsoft Azure", "GET prices.azure.com/api/retail/prices", st, True, False, "price per SKU per region, spot and reserved", f"{len(j['Items'])} H100 price rows (page 1): {s}")
else:
    rec("Microsoft Azure", "GET prices.azure.com/api/retail/prices", st, False, None, "", str(j)[:200])

# 9. AWS Price List (public bulk files) + spot history needs credentials
st, j = call("https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/region_index.json")
ok = isinstance(j, dict) and "regions" in j
rec("AWS", "GET pricing.us-east-1.amazonaws.com .../AmazonEC2/current/region_index.json", st, ok, False,
    "on-demand and reserved prices per instance type per region (per-region files are hundreds of MB); spot needs AWS credentials",
    f"{len(j['regions'])} regional price files" if ok else str(j)[:200])

# 10. Google Cloud Billing Catalog (needs API key)
st, j = call("https://cloudbilling.googleapis.com/v1/services/6F81-5844-456A/skus")
rec("Google Cloud", "GET cloudbilling.googleapis.com/v1/services/{compute}/skus", st, st == 200, st in (401, 403), "SKU prices incl. GPUs (with free API key)", str(j)[:160])

# 11. Oracle Cloud price list (public)
st, j = call("https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?currencyCode=USD")
if isinstance(j, dict) and j.get("items"):
    g = [x for x in j["items"] if re.search(r"GPU", x.get("displayName", ""), re.I)]
    s = "; ".join(f"{x['displayName'][:45]} ${x['currencyCodeLocalizations'][0]['prices'][0]['value']}" for x in g[:3] if x.get("currencyCodeLocalizations"))
    rec("Oracle Cloud", "GET apexapps.oracle.com/pls/apex/cetools/api/v1/products", st, True, False, "list price per product incl. GPU shapes", f"{len(g)} GPU products: {s}")
else:
    rec("Oracle Cloud", "GET apexapps.oracle.com/pls/apex/cetools/api/v1/products", st, False, None, "", str(j)[:200])

# 12. Vultr plans (public) + region availability
st, j = call("https://api.vultr.com/v2/plans?type=vcg&per_page=500")
if isinstance(j, dict) and j.get("plans") is not None:
    p = j["plans"]
    hh = [x for x in p if "h100" in json.dumps(x).lower()]
    rec("Vultr", "GET api.vultr.com/v2/plans?type=vcg", st, True, False, "GPU plan, GPU type, VRAM, monthly/hourly cost, regions with the plan",
        f"{len(p)} GPU plans, {len(hh)} with H100; e.g. " + "; ".join(f"{x['id']} ${x.get('hourly_cost', x.get('monthly_cost'))}" for x in hh[:2]))
else:
    rec("Vultr", "GET api.vultr.com/v2/plans?type=vcg", st, False, None, "", str(j)[:200])

# 13. Linode / Akamai types (public)
st, j = call("https://api.linode.com/v4/linode/types?page_size=500")
if isinstance(j, dict) and j.get("data"):
    g = [x for x in j["data"] if x.get("gpus")]
    rec("Akamai / Linode", "GET api.linode.com/v4/linode/types", st, True, False, "GPU count, price hourly/monthly, region price overrides",
        f"{len(g)} GPU types; e.g. " + "; ".join(f"{x['label']} ${x['price']['hourly']}/hr" for x in g[:2]))
else:
    rec("Akamai / Linode", "GET api.linode.com/v4/linode/types", st, False, None, "", str(j)[:200])

# 14. OVHcloud public catalog
st, j = call("https://api.ovh.com/1.0/order/catalog/public/cloud?ovhSubsidiary=FR")
if isinstance(j, dict) and j.get("addons"):
    g = [a for a in j["addons"] if re.search(r"h100|a100|l40s|l4|h200", a.get("planCode", ""), re.I) and "hour" in a.get("planCode", "")]
    s = "; ".join(f"{a['planCode']} {a['pricings'][0]['price']/1e8:.2f} EUR" for a in g[:3] if a.get("pricings"))
    rec("OVHcloud", "GET api.ovh.com/1.0/order/catalog/public/cloud", st, True, False, "hourly/monthly price per instance flavour incl. GPUs", f"{len(g)} hourly GPU flavours: {s}")
else:
    rec("OVHcloud", "GET api.ovh.com/1.0/order/catalog/public/cloud", st, False, None, "", str(j)[:200])

# 15. Scaleway public product catalog
st, j = call("https://api.scaleway.com/product-catalog/v2alpha1/public-catalog/products?page_size=1000")
if isinstance(j, dict) and j.get("products"):
    g = [x for x in j["products"] if re.search(r"H100|L40S|L4|B300|H200", json.dumps(x))]
    rec("Scaleway", "GET api.scaleway.com/product-catalog/v2alpha1/public-catalog/products", st, True, False, "price per product, zone, GPU specs",
        f"{len(j['products'])} products, {len(g)} mention GPU models")
else:
    rec("Scaleway", "GET api.scaleway.com/product-catalog/v2alpha1/public-catalog/products", st, False, None, "", str(j)[:200])

# 16. Hetzner Cloud server types (needs token)
st, j = call("https://api.hetzner.cloud/v1/server_types")
rec("Hetzner", "GET api.hetzner.cloud/v1/server_types", st, st == 200, st in (401, 403), "cloud server prices (GPU servers are dedicated, priced on website)", str(j)[:160])

# 17. DigitalOcean sizes (needs token)
st, j = call("https://api.digitalocean.com/v2/sizes")
rec("DigitalOcean", "GET api.digitalocean.com/v2/sizes", st, st == 200, st in (401, 403), "GPU droplet sizes, price, regions (with token)", str(j)[:160])

# 18. Shadeform instance types
st, j = call("https://api.shadeform.ai/v1/instances/types")
ok = st == 200 and isinstance(j, dict)
rec("Shadeform", "GET api.shadeform.ai/v1/instances/types", st, ok, not ok, "price and availability per cloud, region and GPU (with key)" if not ok else "instance types across clouds",
    (f"{len(j.get('instance_types', []))} instance types" if ok else str(j)[:160]))

# 19. Prime Intellect availability
st, j = call("https://api.primeintellect.ai/api/v1/availability/")
ok = st == 200 and isinstance(j, (dict, list))
rec("Prime Intellect", "GET api.primeintellect.ai/api/v1/availability", st, ok, not ok, "price and stock per provider and GPU (with key)", (json.dumps(j)[:160] if ok else str(j)[:160]))

# 20. Paperspace, Genesis, Hyperstack, Verda, Civo, UpCloud, Gcore: auth checks
for prov, u in [("Hyperstack", "https://infrahub-api.nexgencloud.com/v1/core/flavors"),
                ("Verda (DataCrunch)", "https://api.datacrunch.io/v1/instance-types"),
                ("Genesis Cloud", "https://api.genesiscloud.com/compute/v1/instance-types"),
                ("Civo", "https://api.civo.com/v2/sizes"),
                ("UpCloud", "https://api.upcloud.com/1.3/price"),
                ("Paperspace", "https://api.paperspace.com/v1/machines"),
                ("Massed Compute", "https://vm.massedcompute.com/api/v1/inventory"),
                ("Cudo Compute", "https://rest.compute.cudo.org/v1/vms/machine-types"),
                ("SaladCloud", "https://api.salad.com/api/public/organizations/x/gpu-classes"),
                ("Exoscale", "https://api-ch-gva-2.exoscale.com/v2/instance-type"),
                ("Koyeb", "https://app.koyeb.com/v1/catalog/instances"),
                ("Novita AI", "https://api.novita.ai/gpu-instance/openapi/v1/products"),
                ("Nebius", "https://api.nebius.cloud/"),
                ("SF Compute", "https://api.sfcompute.com/v0/orders"),
                ("Theta EdgeCloud", "https://api.thetaedgecloud.com/resource/vm_type/list"),
                ("Jarvislabs", "https://backendprod.jarvislabs.net/misc/server_meta")]:
    st, j = call(u)
    ok = st == 200 and isinstance(j, (dict, list)) and not (isinstance(j, dict) and j.get("error"))
    rec(prov, "GET " + u.split("//")[1], st, ok, (st in (401, 403)) or None, "", (json.dumps(j)[:200] if ok else str(j)[:200]))

with open(sys.argv[1] + "/api_results.json", "w", encoding="utf-8") as f:
    json.dump(results, f, indent=1, ensure_ascii=False)
