"""Collect every GPU offer from the providers whose pricing APIs need no key.

Writes one normalised list of offers to site/data/offers.json, plus
site/data/providers.json (the 182-provider data-access table) and
site/data/meta.json (when it ran, and how each source went).

Usage: python collect.py            (from anywhere; paths are relative to this file)
Only the Python standard library is used.
"""
import gzip, json, re, ssl, sys, time, zlib, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"
UA = "Mozilla/5.0 (compatible; GPUPriceAggregator/0.2; +https://github.com)"
CTX = ssl.create_default_context()


def call(url, data=None, timeout=60, retries=3):
    for attempt in range(retries + 1):
        try:
            return _call(url, data, timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 60) if wait.isdigit() else 5 * (attempt + 1))


def _call(url, data=None, timeout=60):
    h = {"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip, deflate"}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        raw = r.read()
        enc = r.headers.get("Content-Encoding", "")
        if enc == "gzip":
            raw = gzip.decompress(raw)
        elif enc == "deflate":
            raw = zlib.decompress(raw)
        return json.loads(raw.decode("utf-8", "replace"))


# ---------- GPU name normalisation ----------
FAMILIES = ["GB300", "GB200", "B300", "B200", "H200", "H100", "GH200", "H20", "H800", "A800", "A100", "A40", "A30", "A16", "A10G", "A10",
            "L40S", "L40", "L20", "L4", "V100", "P100", "P40", "P4", "T4", "MI355X", "MI325X", "MI300X", "MI300A", "MI250", "MI210",
            "RTX PRO 6000", "RTX PRO 5000", "RTX PRO 4500", "RTX PRO 4000", "RTX 6000 ADA", "RTX 5000 ADA", "RTX 4500 ADA", "RTX 4000 ADA",
            "RTX 2000 ADA", "RTX A6000", "RTX A5000", "RTX A4500", "RTX A4000", "RTX A2000", "RTX 6000", "RTX 5000", "RTX 4000",
            "RTX 5090", "RTX 5080", "RTX 5070 TI", "RTX 5070", "RTX 5060 TI", "RTX 5060", "RTX 4090D", "RTX 4090", "RTX 4080 SUPER",
            "RTX 4080", "RTX 4070 TI SUPER", "RTX 4070 TI", "RTX 4070 SUPER", "RTX 4070", "RTX 4060 TI", "RTX 4060", "RTX 3090 TI",
            "RTX 3090", "RTX 3080 TI", "RTX 3080", "RTX 3070 TI", "RTX 3070", "RTX 3060 TI", "RTX 3060", "RTX 3050", "RTX 2080 TI",
            "RTX 2080", "RTX 2070", "RTX 2060", "GTX 1080 TI", "GTX 1080", "GTX 1070", "GTX 1660", "TITAN", "RX 7900 XTX", "RX 7900",
            "GAUDI3", "GAUDI2", "N300", "N150"]
_FAM_RE = [(f, re.compile(r"(?<![A-Z0-9])" + re.escape(f).replace(r"\ ", r"[\s_-]*") + r"(?![0-9])")) for f in FAMILIES]


def clean_name(raw):
    s = str(raw or "").upper().replace("_", " ").replace("-", " ")
    s = re.sub(r"\b(NVIDIA|GEFORCE|AMD|INSTINCT|RADEON|TESLA|QUADRO)\b", " ", s)
    s = re.sub(r"\b\d+\s?GB\b", " ", s)
    s = re.sub(r"\b(RTX|GTX|PRO|GT)(\d)", r"\1 \2", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(?:RTX )?PRO (\d{4})", r"RTX PRO \1", s)
    s = re.sub(r"^(A[2456]\d00)\b", r"RTX \1", s)
    return s


def family(raw):
    s = clean_name(raw)
    for f, rx in _FAM_RE:
        if rx.search(s):
            return f
    if re.fullmatch(r"(RTX )?6000 ADA", s):
        return "RTX 6000 ADA"
    return s or "Unknown"


def variant(raw):
    s = clean_name(raw)
    for v in ("SXM", "PCIE", "NVL", "HGX"):
        if v in s:
            return {"PCIE": "PCIe"}.get(v, v)
    return ""


def offer(**kw):
    o = {"provider": "", "source": "", "gpu": "", "gpu_raw": "", "variant": "", "gpus": 1, "vram_gb": None,
         "price_hr": None, "price_gpu_hr": None, "currency": "USD", "price_gpu_hr_usd": None, "pricing": "on-demand",
         "region": "", "country": "", "available": None, "avail_note": "", "reliability": None, "url": ""}
    o.update(kw)
    o["gpu"] = o["gpu"] or family(o["gpu_raw"])
    o["variant"] = o["variant"] or variant(o["gpu_raw"])
    if o["price_hr"] is not None and o["price_gpu_hr"] is None and o["gpus"]:
        o["price_gpu_hr"] = o["price_hr"] / o["gpus"]
    return o


# ---------- sources ----------
def src_vast():
    base = "https://console.vast.ai/api/v0/bundles/?q="

    def q(extra):
        body = {"rentable": {"eq": True}, "type": "on-demand", "limit": 64, "order": [["dph_total", "asc"]]}
        body.update(extra)
        return call(base + urllib.request.quote(json.dumps(body))).get("offers", [])

    # The API returns at most 64 offers per request, so discover GPU models first, then ask per model and GPU count.
    names = set()
    for extra in ({}, {"order": [["dph_total", "desc"]]}, {"num_gpus": {"gte": 2}}, {"num_gpus": {"gte": 8}},
                  {"gpu_ram": {"gte": 40000}}, {"gpu_ram": {"lte": 16000}}, {"verified": {"eq": False}}):
        names |= {o["gpu_name"] for o in q(extra)}
    names |= {"H100 SXM", "H100 PCIE", "H100 NVL", "H200", "H200 NVL", "B200", "A100 SXM4", "A100 PCIE", "A100X", "L40S", "L40", "L4",
              "RTX 4090", "RTX 5090", "RTX 3090", "RTX A6000", "RTX 6000Ada", "A40", "A10", "V100", "Tesla T4", "RTX PRO 6000 WS",
              "RTX PRO 6000 S", "RTX 3060", "RTX 4080", "RTX 3080", "MI300X", "GH200 SXM", "RTX 5080", "RTX 4070", "Q RTX 8000"}
    seen = {}
    jobs = [(n, g) for n in sorted(names) for g in ({"eq": 1}, {"gte": 2})]

    def one(job):
        n, g = job
        for attempt in range(4):  # Vast rate-limits bursts (HTTP 429), so back off and retry
            try:
                return q({"gpu_name": {"eq": n}, "num_gpus": g})
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    return []
            except Exception:
                pass
            time.sleep(2 * (attempt + 1))
        return []

    with ThreadPoolExecutor(2) as ex:
        for res in ex.map(one, jobs):
            for o in res:
                seen[o["id"]] = o
    out = []
    for o in seen.values():
        geo = o.get("geolocation") or ""
        out.append(offer(provider="Vast.ai", source="vast", gpu_raw=o["gpu_name"], gpus=o.get("num_gpus") or 1,
                         vram_gb=round((o.get("gpu_ram") or 0) / 1024) or None, price_hr=o.get("dph_total"),
                         region=geo, country=geo[-2:] if "," in geo else "", available=True,
                         avail_note="verified host" if o.get("verified") else "unverified host",
                         reliability=round(o.get("reliability2") or o.get("reliability") or 0, 4) or None,
                         url="https://cloud.vast.ai/create/"))
    return out


def src_runpod():
    gq = {"query": "query { gpuTypes { id displayName memoryInGb secureCloud communityCloud securePrice communityPrice secureSpotPrice communitySpotPrice "
                   "lowestPrice(input:{gpuCount:1}) { stockStatus } } }"}
    j = call("https://api.runpod.io/graphql", gq)
    out = []
    for g in j["data"]["gpuTypes"]:
        if g["id"] == "unknown":
            continue
        stock = (g.get("lowestPrice") or {}).get("stockStatus")
        for cloud, price_k, spot_k in (("secure", "securePrice", "secureSpotPrice"), ("community", "communityPrice", "communitySpotPrice")):
            if not g.get(cloud + "Cloud") or not g.get(price_k):
                continue
            common = dict(provider="RunPod", source="runpod", gpu_raw=g["displayName"], vram_gb=g.get("memoryInGb"),
                          region=f"{cloud} cloud", available=None if stock is None else stock != "None",
                          avail_note=f"stock: {stock}" if stock else "", url="https://www.runpod.io/pricing")
            out.append(offer(price_hr=g[price_k], pricing="on-demand", **common))
            if g.get(spot_k):
                out.append(offer(price_hr=g[spot_k], pricing="spot", **common))
    return out


def src_akash():
    j = call("https://console-api.akash.network/v1/gpu-prices")
    out = []
    for m in j["models"]:
        a = m.get("availability") or {}
        p = m.get("price") or {}
        if not p.get("med"):
            continue
        out.append(offer(provider="Akash Network", source="akash", gpu_raw=f"{m['model']} {m.get('interface', '')}",
                         vram_gb=int(re.sub(r"\D", "", m.get("ram", "") or "0") or 0) or None, price_hr=p["med"],
                         pricing="bid (median)", available=(a.get("available") or 0) > 0,
                         avail_note=f"{a.get('available', 0)} of {a.get('total', 0)} free; price range ${p.get('min', 0):.2f}-${p.get('max', 0):.2f}",
                         url="https://console.akash.network/"))
    return out


def src_clore():
    j = call("https://api.clore.ai/v1/marketplace")
    out = []
    for s in j["servers"]:
        sp = s.get("specs") or {}
        arr = s.get("gpu_array") or []
        if not arr:
            continue
        usd = (s.get("price") or {}).get("usd") or {}
        day = usd.get("on_demand_usd") or usd.get("on_demand_clore") or usd.get("on_demand_btc")
        if not day:
            continue
        names = {family(x) for x in arr}
        gpu = names.pop() if len(names) == 1 else "Mixed"
        out.append(offer(provider="Clore.ai", source="clore", gpu=gpu, gpu_raw=", ".join(sorted(set(arr))), gpus=len(arr),
                         vram_gb=sp.get("gpuram"), price_hr=round(day / 24, 4), country=(sp.get("net") or {}).get("cc", ""),
                         region=(sp.get("net") or {}).get("cc", ""), available=not s.get("rented"),
                         avail_note="rented" if s.get("rented") else "free",
                         reliability=s.get("reliability"), url="https://clore.ai/marketplace"))
        if usd.get("spot"):
            out.append({**out[-1], "pricing": "spot", "price_hr": round(usd["spot"] / 24, 4),
                        "price_gpu_hr": round(usd["spot"] / 24 / len(arr), 4)})
    return out


SHADE_NAMES = {"lambdalabs": "Lambda", "crusoe": "Crusoe", "hyperstack": "Hyperstack", "datacrunch": "Verda (DataCrunch)",
               "scaleway": "Scaleway", "vultr": "Vultr", "digitalocean": "DigitalOcean", "denvr": "Denvr Dataworks",
               "massedcompute": "Massed Compute", "verda": "Verda (DataCrunch)", "boostrun": "Boost Run", "paperspace": "Paperspace", "oblivus": "Oblivus",
               "fluidstack": "Fluidstack", "tensordock": "TensorDock", "runpod": "RunPod", "latitude": "Latitude.sh",
               "voltagepark": "Voltage Park", "imwt": "IMWT", "excesssupply": "Excess Supply", "phyntec": "Phyntec",
               "amaya": "Amaya", "nebius": "Nebius", "aws": "AWS", "azure": "Microsoft Azure", "gcp": "Google Cloud"}


def src_shadeform():
    j = call("https://api.shadeform.ai/v1/instances/types")
    out = []
    for t in j["instance_types"]:
        cfg = t.get("configuration") or t
        n = cfg.get("num_gpus") or 1
        prov = SHADE_NAMES.get(t["cloud"], t["cloud"].title())
        regions = t.get("availability") or [{"region": "", "available": None}]
        for a in regions:
            out.append(offer(provider=prov, source="shadeform", gpu_raw=cfg.get("gpu_type", ""), gpus=n,
                             vram_gb=cfg.get("vram_per_gpu_in_gb"), price_hr=t["hourly_price"] / 100,
                             region=a.get("display_name") or a.get("region", ""), available=a.get("available"),
                             pricing=(a.get("rental_type") or "on_demand").replace("_", "-"),
                             avail_note=t.get("shade_instance_type", ""), url="https://www.shadeform.ai/"))
    return out


def src_verda():
    j = call("https://api.datacrunch.io/v1/instance-types")
    out = []
    for t in j:
        n = (t.get("gpu") or {}).get("number_of_gpus") or 0
        if not n:
            continue
        for lp in t.get("location_prices") or [{"location_code": "", "price_per_hour": t["price_per_hour"], "spot_price": t.get("spot_price")}]:
            common = dict(provider="Verda (DataCrunch)", source="verda", gpu_raw=t["name"], gpus=n,
                          vram_gb=round(((t.get("gpu_memory") or {}).get("size_in_gigabytes") or 0) / n) or None,
                          region=lp.get("location_code", ""), avail_note=t["instance_type"], url="https://verda.com/products")
            out.append(offer(price_hr=float(lp["price_per_hour"]), **common))
            if lp.get("spot_price") and float(lp["spot_price"]) > 0:
                out.append(offer(price_hr=float(lp["spot_price"]), pricing="spot", **common))
    return out


def src_vultr():
    out = []
    for url in ("https://api.vultr.com/v2/plans?type=vcg&per_page=500", "https://api.vultr.com/v2/plans-metal?per_page=500"):
        j = call(url)
        plans = j.get("plans") or j.get("plans_metal") or []
        for p in plans:
            if not p.get("gpu_type") and "gpu" not in p["id"]:
                continue
            m = re.search(r"\d+-([a-z0-9]+)-gpu$", p["id"]) or re.search(r"-([a-z]+\d+[a-z]*)-gpu$", p["id"])
            gpu_raw = p.get("gpu_type") or (m.group(1) if m else p["id"])
            n = p.get("gpu_count") or 1
            locs = p.get("locations") or []
            hourly = p.get("hourly_cost") or (round(p["monthly_cost"] / 730, 4) if p.get("monthly_cost") else None)
            out.append(offer(provider="Vultr", source="vultr", gpu_raw=gpu_raw, gpus=n, vram_gb=p.get("gpu_vram_gb"),
                             price_hr=hourly, region=f"{len(locs)} locations" if locs else "",
                             available=True if locs else None,
                             avail_note=(" ".join(locs) if locs else "API lists no locations (stock not shown)") + f"; {p['id']}",
                             url="https://www.vultr.com/pricing/#cloud-gpu"))
    return out


def src_linode():
    j = call("https://api.linode.com/v4/linode/types?page_size=500")
    out = []
    for t in j["data"]:
        if not t.get("gpus"):
            continue
        m = re.search(r"\+\s*(.+?)\s*GPU", t["label"])
        out.append(offer(provider="Akamai / Linode", source="linode", gpu_raw=m.group(1) if m else t["label"], gpus=t["gpus"],
                         price_hr=t["price"]["hourly"], avail_note=t["label"], url="https://www.linode.com/pricing/"))
    return out


def src_ovh(eur_usd):
    j = call("https://api.ovh.com/1.0/order/catalog/public/cloud?ovhSubsidiary=FR")
    out = []
    for a in j["addons"]:
        pc = a["planCode"]
        gpu = ((a.get("blobs") or {}).get("technical") or {}).get("gpu")
        if not gpu or not pc.endswith(".consumption") or pc.startswith("win-") or "." in pc[:-len(".consumption")]:
            continue
        hourly = [p for p in a.get("pricings", []) if p.get("price")]
        if not hourly:
            continue
        eur = hourly[0]["price"] / 1e8
        n = gpu.get("number") or 1
        out.append(offer(provider="OVHcloud", source="ovh", gpu_raw=gpu.get("model", ""), gpus=n,
                         vram_gb=(gpu.get("memory") or {}).get("size"), price_hr=eur, currency="EUR",
                         price_gpu_hr_usd=round(eur / n * eur_usd, 4), region="Public Cloud (FR price list)", avail_note=pc.replace(".consumption", ""),
                         url="https://www.ovhcloud.com/en/public-cloud/prices/"))
    return out


def src_scaleway(eur_usd):
    out, page = [], 1
    while True:
        j = call(f"https://api.scaleway.com/product-catalog/v2alpha1/public-catalog/products?page_size=1000&page={page}")
        prods = j.get("products", [])
        for p in prods:
            hw = ((p.get("properties") or {}).get("hardware") or {})
            g = hw.get("gpu") or {}
            if not g.get("count") or p.get("product_category") != "Instance":
                continue
            rp = (p.get("price") or {}).get("retail_price") or {}
            per_unit = (rp.get("units") or 0) + (rp.get("nanos") or 0) / 1e9
            unit = (p.get("unit_of_measure") or {}).get("unit", "hour")
            hr = per_unit * (60 if unit == "minute" else 1)
            if not hr:
                continue
            out.append(offer(provider="Scaleway", source="scaleway", gpu_raw=g.get("type", ""), gpus=g["count"], price_hr=round(hr, 4),
                             currency=rp.get("currency_code", "EUR"), price_gpu_hr_usd=round(hr / g["count"] * eur_usd, 4),
                             region=(p.get("locality") or {}).get("zone", ""), avail_note=p.get("product", ""),
                             url="https://www.scaleway.com/en/pricing/gpu/"))
        if len(prods) < 1000:
            break
        page += 1
    return out


# Azure SKU -> (GPU, GPUs per VM). Fractional counts are partial-GPU VMs.
AZURE = {
    "Standard_NC40ads_H100_v5": ("H100", 1), "Standard_NC80adis_H100_v5": ("H100", 2), "Standard_ND96isr_H100_v5": ("H100", 8),
    "Standard_ND96isrf_H100_v5": ("H100", 8), "Standard_ND96isr_H200_v5": ("H200", 8), "Standard_ND96isr_MI300X_v5": ("MI300X", 8),
    "Standard_NC24ads_A100_v4": ("A100", 1), "Standard_NC48ads_A100_v4": ("A100", 2), "Standard_NC96ads_A100_v4": ("A100", 4),
    "Standard_ND96asr_v4": ("A100", 8), "Standard_ND96amsr_A100_v4": ("A100", 8),
    "Standard_NC4as_T4_v3": ("T4", 1), "Standard_NC8as_T4_v3": ("T4", 1), "Standard_NC16as_T4_v3": ("T4", 1), "Standard_NC64as_T4_v3": ("T4", 4),
    "Standard_NC6s_v3": ("V100", 1), "Standard_NC12s_v3": ("V100", 2), "Standard_NC24s_v3": ("V100", 4), "Standard_NC24rs_v3": ("V100", 4),
    "Standard_ND40rs_v2": ("V100", 8),
    "Standard_NV36ads_A10_v5": ("A10", 1), "Standard_NV72ads_A10_v5": ("A10", 2),
    "Standard_ND128isr_NDR_GB200_v6": ("GB200", 4), "Standard_ND128isr_GB300_v6": ("GB300", 4),
}


def src_azure():
    out = []
    toks = sorted({k.split("_")[-2] if k.count("_") >= 3 else k.split("_")[1] for k in AZURE})
    cond = " or ".join(f"contains(armSkuName,'{t}')" for t in toks)
    url = "https://prices.azure.com/api/retail/prices?$filter=" + urllib.request.quote(
        f"serviceName eq 'Virtual Machines' and priceType eq 'Consumption' and ({cond})")
    while url:
        j = call(url)
        for x in j.get("Items", []):
            if "Windows" in x.get("productName", "") or "Low Priority" in x.get("skuName", "") or x.get("unitOfMeasure") != "1 Hour":
                continue
            if x.get("armSkuName") not in AZURE:
                continue
            gpu, n = AZURE[x["armSkuName"]]
            out.append(offer(provider="Microsoft Azure", source="azure", gpu=gpu, gpu_raw=x["armSkuName"], gpus=n, price_hr=x["retailPrice"],
                             pricing="spot" if "Spot" in x.get("skuName", "") else "on-demand", region=x.get("armRegionName", ""),
                             avail_note=x["armSkuName"].replace("Standard_", ""),
                             url="https://azure.microsoft.com/pricing/details/virtual-machines/linux/"))
        url = j.get("NextPageLink")
    return out


ORACLE_GPU = {"H100T": "H100", "X7": "P100", "V2": "V100", "E3": "A100", "E4": "A100", "A100 - v2": "A100"}


def src_oracle():
    j = call("https://apexapps.oracle.com/pls/apex/cetools/api/v1/products/?currencyCode=USD")
    out = []
    for x in j["items"]:
        name = x.get("displayName", "")
        if x.get("metricName") != "GPU Per Hour" or "Customer" in name or "VMware" in name or "Commit" in name:
            continue
        m = re.search(r"GPU(?: Standard)?\s*-\s*(.+?)\s*$", name) or re.search(r"GPU\.(\S+)", name)
        key = (m.group(1) if m else name).strip(" -")
        price = x["currencyCodeLocalizations"][0]["prices"][0]["value"]
        out.append(offer(provider="Oracle Cloud", source="oracle", gpu=ORACLE_GPU.get(key) or family(key), gpu_raw=key,
                         price_hr=price, price_gpu_hr=price, avail_note=name, region="list price (all regions)",
                         url="https://www.oracle.com/cloud/compute/gpu/pricing/"))
    return out


RUNCRATE_SLUGS = {
    "B300": "b300", "B200": "b200", "GB300": "gb300", "GB200": "gb200", "GH200": "gh200",
    "H200": "h200", "H100": "h100", "A100": "a100-80gb", "L40S": "l40s", "L40": "l40",
    "A40": "a40", "A10": "a10", "V100": "v100", "MI355X": "mi355x", "MI300X": "mi300x",
    "MI250": "mi250x", "MI210": "mi210", "RTX PRO 6000": "rtx-pro-6000",
    "RTX 6000 ADA": "rtx-6000-ada", "RTX A6000": "rtx-a6000", "RTX A4000": "rtx-a4000",
    "RTX 5090": "rtx-5090", "RTX 4090": "rtx-4090", "RTX 4080": "rtx-4080",
    "RTX 4070 TI": "rtx-4070-ti", "RTX 3090": "rtx-3090",
}


def src_runcrate():
    j = call("https://www.runcrate.ai/gpus.json")
    out = []
    for o in j.get("offers") or []:
        price_gpu = o.get("price_per_gpu_hour")
        n = o.get("gpu_count") or 1
        if not price_gpu:
            continue
        raw_gpu = o.get("gpu") or ""
        fam = family(raw_gpu)
        vram = o.get("vram_gb")
        if fam == "A100" and vram == 40:
            slug = "a100-40gb"
        elif fam == "H200" and (o.get("form_factor") == "NVL" or "NVL" in raw_gpu.upper()):
            slug = "h200-nvl"
        else:
            slug = RUNCRATE_SLUGS.get(fam)
        url = f"https://www.runcrate.ai/pricing/gpu/{slug}" if slug else "https://www.runcrate.ai/pricing"
        ff = o.get("form_factor") or ""
        ic = o.get("interconnect") or ""
        note = " / ".join(x for x in (ff, ic) if x)
        out.append(offer(provider="Runcrate", source="runcrate", gpu=fam, gpu_raw=raw_gpu, variant=ff or variant(raw_gpu),
                         gpus=n, vram_gb=vram, price_hr=round(price_gpu * n, 4), price_gpu_hr=price_gpu,
                         pricing=(o.get("pricing") or "on_demand").replace("_", "-"),
                         region=o.get("region") or "", country=o.get("country_code") or "",
                         available=True, avail_note=note, url=url))
    return out


def eur_rate():
    try:
        return call("https://api.frankfurter.app/latest?from=EUR&to=USD")["rates"]["USD"]
    except Exception:
        return 1.08


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rate = eur_rate()
    sources = {"vast": src_vast, "runpod": src_runpod, "akash": src_akash, "clore": src_clore, "shadeform": src_shadeform,
               "runcrate": src_runcrate, "verda": src_verda, "vultr": src_vultr, "linode": src_linode, "ovh": lambda: src_ovh(rate),
               "scaleway": lambda: src_scaleway(rate), "azure": src_azure, "oracle": src_oracle}
    prev = {}
    try:  # last run's offers, reused for any source that fails this time
        old = json.loads((OUT / "offers.json").read_text(encoding="utf-8"))
        for r in old["rows"]:
            o = dict(zip(old["columns"], r))
            prev.setdefault(o["source"], []).append(o)
        old_meta = json.loads((OUT / "meta.json").read_text(encoding="utf-8"))
    except Exception:
        old_meta = {}
    offers, status = [], {}
    for name, fn in sources.items():
        t = time.time()
        try:
            rows = fn()
            status[name] = {"ok": True, "offers": len(rows), "seconds": round(time.time() - t, 1)}
            offers += rows
        except Exception as e:
            status[name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
            if prev.get(name):
                offers += prev[name]
                kept_from = (old_meta.get("sources", {}).get(name) or {}).get("data_from") or old_meta.get("generated_at", "?")
                status[name].update(offers=len(prev[name]), data_from=kept_from)
        print(f"{name:10} {status[name]}")
    for o in offers:
        if o["price_gpu_hr_usd"] is None and o["currency"] == "USD" and o["price_gpu_hr"] is not None:
            o["price_gpu_hr_usd"] = o["price_gpu_hr"]
        for k in ("price_hr", "price_gpu_hr", "price_gpu_hr_usd"):
            if o[k] is not None:
                o[k] = round(float(o[k]), 4)
    offers = [o for o in offers if o["price_gpu_hr_usd"] and o["gpu"] not in ("CPU", "Unknown")]
    offers.sort(key=lambda o: (o["gpu"], o["price_gpu_hr_usd"]))
    cols = list(offers[0].keys())
    with open(OUT / "offers.json", "w", encoding="utf-8") as f:
        json.dump({"columns": cols, "rows": [[o[c] for c in cols] for o in offers]}, f, ensure_ascii=False, separators=(",", ":"))

    probe = ROOT / "probe" / "out" / "provider_data_access.json"
    if probe.exists():
        (OUT / "providers.json").write_text(probe.read_text(encoding="utf-8"), encoding="utf-8")
    meta = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "eur_usd": rate,
            "offers": len(offers), "providers_with_offers": len({o["provider"] for o in offers}), "sources": status}
    (OUT / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"{len(offers)} offers from {meta['providers_with_offers']} providers -> {OUT}")


if __name__ == "__main__":
    main()
