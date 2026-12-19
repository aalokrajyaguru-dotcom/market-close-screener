"""Shared HTTP helpers: honest UA, pacing, retries, on-disk cache.

Exchange endpoints are Akamai-fronted and intermittently 403/timeout,
especially from GitHub Actions datacenter IPs (see DATA-AUDIT addenda).
Immutable artefacts are cached under data/cache/ so reruns never
refetch them. (data/cache is deliberately NOT gitignored: the workflow
commit step excludes it via pathspec, and git fails when an exclusion
pathspec matches an ignored path.)

2026-12-19 speed-up: backfill runs companies in parallel threads, so
sessions are thread-local and pacing is a thread-safe aggregate rate
limit (one request slot every min_gap seconds across all threads)
instead of a serial 1.6s gap per request. Retry backoff is short:
a 403 from Akamai rarely clears within one run, and the old
3/6/12/20s sleeps were most of why only 8 companies landed in 30 min.
Failed companies are retried on later runs via state.json attempts.
"""
import hashlib, json, os, pathlib, shutil, threading, time
import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "cache"
UA = "MarketCloseScreener/1.0 (personal research)"

_local = threading.local()
_pace_lock = threading.Lock()
_next_slot = [0.0]

def session():
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA, "Accept": "*/*",
                          "Accept-Language": "en-IN,en;q=0.9"})
        _local.session = s
    return s

def pace(min_gap=0.5):
    """Reserve the next aggregate request slot; sleep until it arrives."""
    with _pace_lock:
        now = time.time()
        start = max(now, _next_slot[0])
        _next_slot[0] = start + min_gap
    wait = start - time.time()
    if wait > 0:
        time.sleep(wait)

def get(url, params=None, referer=None, retries=2, min_gap=0.5, timeout=20, cache_key=None):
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
                    tmp = f.with_suffix(f.suffix + f".{threading.get_ident()}.tmp")
                    tmp.write_bytes(r.content)
                    tmp.replace(f)
                return r.content, 200
            if r.status_code == 404:
                return r.content, 404
        except requests.RequestException:
            last_status = None
        if attempt < retries:
            time.sleep(min(8, 1.5 * (2 ** attempt)))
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

def clear_cache_in_ci():
    """Drop data/cache at the end of a CI run so nothing cache-shaped
    can ever be committed; local runs keep the cache for reruns."""
    if os.environ.get("GITHUB_ACTIONS") == "true" and CACHE.exists():
        shutil.rmtree(CACHE, ignore_errors=True)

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
    tmp = p.with_suffix(p.suffix + f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, indent=indent, ensure_ascii=False))
    tmp.replace(p)
