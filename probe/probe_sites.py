"""Probe each provider's website: can GPU prices be read from plain HTTP?

Standard library only. Polite: identifies itself, checks robots.txt,
makes at most ~5 requests per provider with a pause between them.
Usage: python -I probe_sites.py <out_dir>
"""
import csv, gzip, json, re, sys, time, zlib, ssl
import urllib.request, urllib.error, urllib.robotparser
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from providers import PROVIDERS

UA = "Mozilla/5.0 (compatible; GPUPriceProbe/0.1; one-off research check)"
TIMEOUT = 20
GPU_RE = re.compile(r"\b(GB200|GB300|B200|B300|H200|H100|A100|L40S|L40|L4|A10G?|A6000|RTX\s?(?:4090|5090|3090|6000)|MI300X|MI325X|MI355X|V100|T4)\b", re.I)
PRICE_RE = re.compile(r"(?:\$|€|£|₹|USD|EUR)\s?\d{1,4}(?:[.,]\d{1,4})?\s*(?:/|per|an?)\s*(?:gpu[\s-]?)?(?:hr|hour|h\b|gpu)", re.I)
PRICE_RE2 = re.compile(r"\d{1,4}[.,]\d{2,4}\s?(?:\$|€|£|USD|EUR)?\s*/\s*(?:hr|hour|h\b)", re.I)
BLOCK_MARKERS = ("cf-chl", "just a moment", "attention required", "captcha", "access denied", "verify you are human")
ctx = ssl.create_default_context()


def fetch(url, max_bytes=3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                                               "Accept-Encoding": "gzip, deflate", "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
            raw = r.read(max_bytes)
            enc = r.headers.get("Content-Encoding", "")
            if enc == "gzip":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
            return r.status, r.geturl(), raw.decode("utf-8", "replace"), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(200_000).decode("utf-8", "replace")
        except Exception:
            pass
        return e.code, url, body, ""
    except Exception as e:
        return None, url, f"ERROR: {type(e).__name__}: {str(e)[:120]}", ""


def analyse(html):
    scripts = len(re.findall(r"<script", html, re.I))
    embedded_json = bool(re.search(r"__NEXT_DATA__|__NUXT__|window\.__INITIAL_STATE__|self\.__next_f", html))
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"\s+", " ", text)
    gpus = sorted({m.upper().replace(" ", "") for m in GPU_RE.findall(text)})
    gpus_in_scripts = sorted({m.upper().replace(" ", "") for m in GPU_RE.findall(html)} - set(gpus))
    prices = PRICE_RE.findall(text) + PRICE_RE2.findall(text)
    prices_in_scripts = len(PRICE_RE.findall(html)) + len(PRICE_RE2.findall(html)) - len(prices)
    return {"text_len": len(text), "scripts": scripts, "embedded_json": embedded_json, "gpus": gpus,
            "gpus_only_in_scripts": gpus_in_scripts, "price_hits": len(prices), "price_hits_in_scripts": max(prices_in_scripts, 0),
            "price_sample": prices[:3]}


def registered_domain(host):
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "ad", "or", "ne", "net", "org") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def pricing_links(base, html):
    hrefs = re.findall(r'href=["\']([^"\'#]+)["\']', html, re.I)
    host = registered_domain(urlparse(base).hostname or "")
    scored = []
    for h in hrefs:
        u = urljoin(base, h)
        p = urlparse(u)
        if not p.scheme.startswith("http") or registered_domain(p.hostname or "") != host:
            continue
        path = p.path.lower()
        score = 3 if "pric" in path else 2 if re.search(r"gpu|instances|compute|cloud-gpu", path) else 0
        if score:
            scored.append((score, -len(path), u))
    seen, out = set(), []
    for _, _, u in sorted(scored, reverse=True):
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:2]


def probe(entry):
    name, group, home = entry
    row = {"name": name, "group": group, "homepage": home}
    st, final, html, _ = fetch(home)
    row["home_status"] = st if st else html[:80]
    row["final_url"] = final
    if st is None:
        row["verdict"] = "unreachable"
        return row
    low = html[:20000].lower()
    if st in (401, 403, 429, 503) and any(m in low for m in BLOCK_MARKERS):
        row["verdict"] = "blocked by bot protection"
        return row
    origin = f"{urlparse(final).scheme}://{urlparse(final).netloc}"

    rp = urllib.robotparser.RobotFileParser()
    try:
        rst, _, rtxt, _ = fetch(origin + "/robots.txt", 300_000)
        rp.parse(rtxt.splitlines() if rst == 200 else [])
    except Exception:
        rp.parse([])

    candidates = [final] if re.search(r"pric|gpu", urlparse(final).path, re.I) else []
    candidates += [u for u in pricing_links(final, html) if u not in candidates]
    if not candidates:
        candidates = [origin + "/pricing"]
    pages = [(final, st, analyse(html))]
    for u in candidates[:2]:
        if u == final:
            continue
        if not rp.can_fetch(UA, u):
            row.setdefault("robots_disallowed", []).append(u)
            continue
        time.sleep(1.5)
        s2, f2, h2, _ = fetch(u)
        if s2:
            pages.append((f2, s2, analyse(h2)))
    best = max(pages, key=lambda p: (p[2]["price_hits"] > 0, len(p[2]["gpus"]), p[2]["price_hits"]))
    url, s, a = best
    row.update({"pricing_url": url, "pricing_status": s, **a})
    row["robots_ok"] = rp.can_fetch(UA, url)

    # Uptime: a public Atlassian Statuspage gives status, components and incidents as JSON.
    dom = registered_domain(urlparse(final).hostname or "")
    for su in (f"https://status.{dom}/api/v2/summary.json",):
        time.sleep(1)
        ss, _, sb, _ = fetch(su, 500_000)
        if ss == 200 and sb.strip().startswith("{"):
            try:
                j = json.loads(sb)
                row["status_page"] = su
                row["status_now"] = j.get("status", {}).get("description")
                row["status_components"] = len(j.get("components", []))
            except Exception:
                pass

    if s in (401, 403, 429, 503) and any(m in low for m in BLOCK_MARKERS):
        row["verdict"] = "blocked by bot protection"
    elif a["gpus"] and a["price_hits"]:
        row["verdict"] = "GPU prices in HTML"
    elif (a["gpus_only_in_scripts"] or a["gpus"]) and (a["price_hits_in_scripts"] or a["embedded_json"]):
        row["verdict"] = "GPU prices in embedded JSON/JS"
    elif a["gpus"]:
        row["verdict"] = "GPU models listed, no prices found"
    elif a["text_len"] < 1500 and a["scripts"] > 3:
        row["verdict"] = "JavaScript-only page (needs browser)"
    else:
        row["verdict"] = "no GPU pricing found"
    return row


def main(out_dir):
    with ThreadPoolExecutor(max_workers=12) as ex:
        rows = list(ex.map(probe, PROVIDERS))
    with open(f"{out_dir}/site_results.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1, ensure_ascii=False)
    cols = ["name", "group", "verdict", "home_status", "pricing_url", "pricing_status", "gpus", "price_hits",
            "price_sample", "embedded_json", "robots_ok", "status_page", "status_now", "final_url"]
    with open(f"{out_dir}/site_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (" ".join(map(str, r[k])) if isinstance(r.get(k), list) else r.get(k, "")) for k in cols})
    from collections import Counter
    print(Counter(r["verdict"] for r in rows))
    print("status pages:", sum(1 for r in rows if r.get("status_page")))


if __name__ == "__main__":
    main(sys.argv[1])
