"""Shared HTTP helpers: honest UA, pacing, retries, on-disk cache.

Exchange endpoints are Akamai-fronted and intermittently 403/timeout,
especially from GitHub Actions datacenter IPs (see DATA-AUDIT addenda).
Every fetch therefore retries with backoff and immutable artefacts are
cached under data/cache/ (gitignored) so reruns never refetch them.
"""
import hashlib, json, pathlib, time
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "cache"
UA = "MarketCloseScreener/1.0 (personal research)"

_session = None
_last = [0.0]

def session():
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": UA, "Accept": "*/*",
                                 "Accept-Language": "en-IN,en;q=0.9"})
    return _session

def pace(min_gap=1.6):
    dt = time.time() - _last[0]
    if dt < min_gap:
        time.sleep(min_gap - dt)
    _last[0] = time.time()

def get(url, params=None, referer=None, retries=3, min_gap=1.6, timeout=25, cache_key=None):
    """GET -> (bytes, status). Cached only on 200 when cache_key given."""
    if cache_key:
        f = CACHE / cache_key
        if f.exists() and f.stat().st_size > 0:
            return f.read_bytes(), 200
    headers = {"Referer": referer} if referer else {}
    last_status = None
    for attempt in range(retries + 1):
        pace(min_gap)
        try:
            r = session().get(url, params=params, headers=headers, timeout=timeout)
            last_status = r.status_code
            if r.status_code == 200 and len(r.content) > 0:
                if cache_key:
                    f = CACHE / cache_key
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(r.content)
                return r.content, 200
            if r.status_code == 404:
                return r.content, 404
        except requests.RequestException:
            last_status = None
        time.sleep(min(20, 3 * (2 ** attempt)))
    return b"", last_status

def get_json(url, **kw):
    body, status = get(url, **kw)
    if status != 200:
        return None, status
    try:
        return json.loads(body), 200
    except Exception:
        return None, status

def cache_name(prefix, url):
    return f"{prefix}/{hashlib.sha1(url.encode()).hexdigest()[:20]}"

def load_json(path, default=None):
    p = pathlib.Path(path)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception:
            return default
    return default

def save_json(path, obj, indent=1):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=indent, ensure_ascii=False))
    tmp.replace(p)
