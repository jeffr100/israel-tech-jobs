"""Free alternative to the paid job-search APIs, using the open-source JobSpy library
(https://github.com/speedyapply/JobSpy, `pip install python-jobspy`).

JobSpy reads LinkedIn, Indeed, Glassdoor and Google Jobs listings directly. It needs no API key,
but those sites limit how much one computer can read: LinkedIn usually starts blocking after
roughly 10 pages from one IP address, so runs are kept small and slow, and you can add proxies.
Reading those sites this way may break their terms of use; using it is your decision.

Settings (environment variables):
  JOBSEARCH_PROVIDER = jobspy          turns this on (no JOBSEARCH_API_KEY needed)
  JOBSPY_SITES       = indeed,linkedin (default; glassdoor and google also work)
  JOBSPY_RESULTS     = 40              listings to read per company per site
  JOBSPY_DELAY       = 4               seconds to wait between companies
  JOBSPY_PROXIES     = user:pass@host:port,host2:port   optional. Only LinkedIn searches use them
                       (JOBSPY_PROXY_SITES=linkedin), since proxies are billed or capped per GB.
  JOBSPY_PROXIES_2 … JOBSPY_PROXIES_9   more lists, e.g. one per free proxy service; all are pooled.
                       Each list can be pasted as the service gives it: one proxy per line or
                       comma-separated, as user:pass@host:port, host:port:user:pass (Webshare's download),
                       host:port, or with http:// / socks5:// in front.
  JOBSPY_PROXY_TEST  = 1  (default) try each proxy once on LinkedIn at the start and use only those
                       LinkedIn answers; a proxy that's refused twice during the run is dropped too.
  JOBSPY_MAX_COMPANIES = 75            companies to look up per run (per pass) (0 = no limit); the rest are
                                       picked up on later runs, which keeps LinkedIn from blocking
"""
import logging
import os
import re
import time

COUNTRY = {"il": ("Israel", "israel"), "us": ("United States", "usa")}
_count = 0


def _v(x):
    """A clean string from a pandas cell: missing values come back as NaN, which is truthy."""
    if x is None or (isinstance(x, float) and x != x):
        return ""
    return str(x)

LAST_SEARCHED = set()   # sites that actually answered during the most recent search
_FAILED = set()
BLOCKED = {}            # site -> number of searches it refused this run
_STREAK = {}            # site -> searches refused in a row
GIVE_UP = int(os.environ.get("JOBSPY_GIVE_UP") or "3")   # stop asking a site after this many refusals in a row
LAST_REASON = ""        # why the most recent search returned nothing: "", "limit" or "blocked"


def stopped_sites():
    """Sites that refused GIVE_UP searches in a row and aren't asked again this run."""
    return {s for s, n in _STREAK.items() if GIVE_UP and n >= GIVE_UP}


# ---- proxy pool ---------------------------------------------------------------------------------
_POOL = None            # working proxies, in rotation order
_STRIKES = {}           # proxy -> refusals during this run
_TURN = 0
POOL_REPORT = []        # lines for the run log
PROXY_STRIKES = int(os.environ.get("JOBSPY_PROXY_STRIKES") or "2")


def _norm_proxy(p):
    """One proxy in the form JobSpy takes ([scheme://][user:pass@]host:port), from the common list formats."""
    p = p.strip().strip('"\'').rstrip("/")
    if not p or p.startswith("#"):
        return ""
    scheme = ""
    m = re.match(r"^(https?|socks5h?|socks4)://(.*)$", p, re.I)
    if m:
        scheme, p = m.group(1).lower() + "://", m.group(2)
    if "@" not in p:
        parts = p.split(":")
        if len(parts) == 4 and parts[1].isdigit():          # host:port:user:pass
            p = f"{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
        elif len(parts) == 4 and parts[3].isdigit():        # user:pass:host:port
            p = f"{parts[0]}:{parts[1]}@{parts[2]}:{parts[3]}"
    return scheme + p


def _expand(p):
    """host:10001-10010 (a port range, as Decodo and similar services use: one IP per port) -> one proxy per port."""
    m = re.match(r"^(.*:)(\d+)-(\d+)$", p)
    if not m or int(m.group(3)) < int(m.group(2)):
        return [p]
    return [f"{m.group(1)}{port}" for port in range(int(m.group(2)), min(int(m.group(3)), int(m.group(2)) + 99) + 1)]


def _all_proxies():
    names = ["JOBSPY_PROXIES"] + [f"JOBSPY_PROXIES_{i}" for i in range(2, 10)]
    out = []
    for n in names:
        for raw in re.split(r"[\s,;]+", os.environ.get(n) or ""):
            for p in _expand(_norm_proxy(raw)):
                if p and p not in out:
                    out.append(p)
    return out


def _strikes_allowed(p):
    """A named gateway (p.webshare.io, dc.decodo.com …) hands out a different IP per request, so one
    refusal says little about the next; it gets more chances than a single fixed IP address."""
    host = re.sub(r":\d+$", "", _label(p))
    return PROXY_STRIKES if re.fullmatch(r"[\d.]+|\[?[0-9a-fA-F:]+\]?", host) else max(PROXY_STRIKES, 5)


def _label(p):
    """A proxy without its password, for the log."""
    return re.sub(r"^.*@", "", re.sub(r"^[a-z0-9]+://", "", p))


def _linkedin_ok(p):
    """Does LinkedIn's public job search answer through this proxy? One small request."""
    import urllib.request
    url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=engineer&location=United%20States&start=0"
    full = p if "://" in p else "http://" + p
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": full, "https": full}))
    try:
        r = op.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}), timeout=20)
        return r.status == 200 and b"base-card" in r.read(400000), str(r.status)
    except Exception as e:
        return False, str(getattr(e, "code", "") or type(e).__name__)


def pool():
    """The proxies to use, tested once per run (in parallel) unless JOBSPY_PROXY_TEST=0."""
    global _POOL
    if _POOL is not None:
        return _POOL
    found = _all_proxies()
    if not found or (os.environ.get("JOBSPY_PROXY_TEST") or "1") == "0" or "linkedin" not in _proxy_sites():
        _POOL = found
        if found:
            POOL_REPORT.append(f"proxies: {len(found)} in the pool (not tested)")
        return _POOL
    from concurrent.futures import ThreadPoolExecutor
    socks = [p for p in found if p.lower().startswith("socks")]    # urllib can't test these; keep them
    test = [p for p in found if p not in socks]
    with ThreadPoolExecutor(max_workers=16) as ex:
        res = list(ex.map(_linkedin_ok, test))
    _POOL = [p for p, (ok, _) in zip(test, res) if ok] + socks
    bad = [f"{_label(p)} ({why})" for p, (ok, why) in zip(test, res) if not ok]
    POOL_REPORT.append(f"proxies: LinkedIn answered through {len(_POOL) - len(socks)} of {len(test)}"
                       + (f"; {len(socks)} SOCKS proxies kept untested" if socks else "")
                       + (f"; refused or unreachable: {', '.join(bad[:20])}" + (" …" if len(bad) > 20 else "") if bad else ""))
    print(POOL_REPORT[-1])
    return _POOL


def _proxy_sites():
    return {x.strip() for x in (os.environ.get("JOBSPY_PROXY_SITES") or "linkedin").split(",") if x.strip()}


def _next_proxy():
    """The next working proxy in turn (one per search, so the load is spread across all of them)."""
    global _TURN
    live = [p for p in pool() if _STRIKES.get(p, 0) < _strikes_allowed(p)]
    if not live:
        return None
    _TURN += 1
    return live[_TURN % len(live)]


def proxies_configured():
    return bool(_all_proxies())


class _Watch(logging.Handler):
    """JobSpy logs an error (e.g. "response status code 429 (blocked: use a proxy)") when a site
    refuses a search. Note which site it was, so a block isn't mistaken for "job not listed there"."""
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            site = record.name.split(".")[-1].lower()
            _FAILED.add(site)
            BLOCKED[site] = BLOCKED.get(site, 0) + 1


_watch = _Watch()


def _search(**kw):
    from jobspy import scrape_jobs
    global LAST_SEARCHED
    lg = logging.getLogger("jobspy")
    if _watch not in lg.handlers:
        lg.addHandler(_watch)
    global LAST_REASON
    _FAILED.clear()
    LAST_REASON = ""
    # A site that keeps refusing has blocked this server for now; asking again only prolongs it.
    kw = dict(kw, site_name=[x for x in kw["site_name"] if x not in stopped_sites()])
    if not kw["site_name"]:
        LAST_SEARCHED, LAST_REASON = set(), "blocked"
        return _empty()
    # Paid proxies are billed by the gigabyte, so only the sites that need them (LinkedIn by default,
    # JOBSPY_PROXY_SITES to change) go through them; the others are searched directly.
    via = _proxy_sites()
    sites = list(kw["site_name"])
    proxy = None
    if proxies_configured() and set(sites) & via:
        proxy = _next_proxy()
        if proxy is None:
            # every proxy in the pool has been refused: the proxied sites are blocked for this run
            for x in set(sites) & via:
                _FAILED.add(x)
                _STREAK[x] = GIVE_UP or 99
                BLOCKED[x] = BLOCKED.get(x, 0) + 1
            sites = [x for x in sites if x not in via]
            kw = dict(kw, site_name=sites)
            if not sites:
                LAST_SEARCHED, LAST_REASON = set(), "blocked"
                return _empty()
        kw = dict(kw, proxies=[proxy] if proxy else None)
    else:
        kw = dict(kw, proxies=None)
    if kw.get("proxies") and set(sites) - via and set(sites) & via:
        import pandas as pd
        direct = dict(kw, site_name=[x for x in sites if x not in via], proxies=None)
        proxied = dict(kw, site_name=[x for x in sites if x in via])
        frames = [f for f in (scrape_jobs(**direct), scrape_jobs(**proxied)) if f is not None and len(f)]
        df = pd.concat(frames, ignore_index=True) if frames else _empty()
    else:
        df = scrape_jobs(**kw)
    LAST_SEARCHED = {x for x in sites if x not in _FAILED}
    if proxy:
        if _FAILED & via:
            _STRIKES[proxy] = _STRIKES.get(proxy, 0) + 1
            if _STRIKES[proxy] == _strikes_allowed(proxy):
                POOL_REPORT.append(f"proxy {_label(proxy)} dropped after {_strikes_allowed(proxy)} refusals")
        else:
            _STRIKES[proxy] = 0
    for x in sites:
        refused = x in _FAILED
        if refused and proxy and x in via and _next_proxy_left():
            refused = False          # another proxy will be tried for the next search; don't give up on the site yet
        _STREAK[x] = _STREAK.get(x, 0) + 1 if refused else 0
    if not LAST_SEARCHED:
        LAST_REASON = "blocked"
    return df


def _next_proxy_left():
    return any(_STRIKES.get(p, 0) < _strikes_allowed(p) for p in pool())


def _empty():
    import pandas as pd
    return pd.DataFrame(columns=["site", "title", "company", "location", "job_url", "job_url_direct"])


def available():
    try:
        import jobspy  # noqa: F401
        return True
    except ImportError:
        return False


def listings(company, country="il"):
    """Return [{title, location, url, site, company}] for one company, or [] if blocked/limited."""
    global _count
    from jobspy import scrape_jobs
    cap = int((os.environ.get("JOBSPY_MAX_COMPANIES") or "75") or 0)
    if cap and _count >= cap:
        global LAST_SEARCHED, LAST_REASON
        LAST_SEARCHED, LAST_REASON = set(), "limit"
        return []
    if not {x.strip() for x in (os.environ.get("JOBSPY_SITES") or "indeed,linkedin").split(",") if x.strip()} - stopped_sites():
        LAST_SEARCHED, LAST_REASON = set(), "blocked"   # every site has blocked this server for now
        return []
    if _count:
        time.sleep(float((os.environ.get("JOBSPY_DELAY") or "4")))
    _count += 1
    where, indeed_country = COUNTRY.get(country, COUNTRY["us"])
    sites = [s.strip() for s in (os.environ.get("JOBSPY_SITES") or "indeed,linkedin").split(",") if s.strip()]
    proxies = None   # chosen per search from the pool in _search
    kw = dict(site_name=sites, search_term=f'"{company}"', location=where, country_indeed=indeed_country,
              results_wanted=int((os.environ.get("JOBSPY_RESULTS") or "40")), proxies=proxies, verbose=0)
    if "google" in sites:
        kw["google_search_term"] = f"{company} jobs in {where}"
    df = _search(**kw)
    out = []
    for r in df.to_dict("records"):
        loc = r.get("location")
        if isinstance(loc, dict):
            loc = {k: _v(v) for k, v in loc.items()}
            loc = ", ".join(str(v) for v in (loc.get("city"), loc.get("state"), loc.get("country")) if v)
        out.append({"title": _v(r.get("title")), "location": _v(loc), "company": _v(r.get("company")),
                    "url": _v(r.get("job_url_direct")) or _v(r.get("job_url")), "site": _v(r.get("site"))})
    return out


def listings_sites():
    return [s.strip() for s in (os.environ.get("JOBSPY_JOB_SITES") or ((os.environ.get("JOBSPY_SITES") or "indeed,linkedin") + ",google")).split(",") if s.strip()]


def listings_for_job(company, title, country="us"):
    """Search for one job title at one company on Indeed, LinkedIn and Google Jobs."""
    from jobspy import scrape_jobs
    global LAST_SEARCHED, LAST_REASON
    if not set(listings_sites()) - stopped_sites():
        LAST_SEARCHED, LAST_REASON = set(), "blocked"
        return []
    time.sleep(float((os.environ.get("JOBSPY_DELAY") or "4")))
    where, indeed_country = COUNTRY.get(country, COUNTRY["us"])
    sites = listings_sites()
    proxies = None   # chosen per search from the pool in _search
    kw = dict(site_name=sites, search_term=f'{title} "{company}"', location=where, country_indeed=indeed_country,
              results_wanted=10, proxies=proxies, verbose=0)
    if "google" in sites:
        kw["google_search_term"] = f"{title} {company} jobs in {where}"
    out = []
    for r in _search(**kw).to_dict("records"):
        loc = r.get("location")
        if isinstance(loc, dict):
            loc = {k: _v(v) for k, v in loc.items()}
            loc = ", ".join(str(v) for v in (loc.get("city"), loc.get("state"), loc.get("country")) if v)
        out.append({"title": _v(r.get("title")), "location": _v(loc), "company": _v(r.get("company")),
                    "url": _v(r.get("job_url_direct")) or _v(r.get("job_url")), "site": _v(r.get("site"))})
    return out
