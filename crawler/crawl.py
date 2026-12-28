#!/usr/bin/env python3
"""Daily crawler for computer science and high-tech jobs in Israel (software, data & AI, security, chips,
hardware, engineering, medtech and more).

Standard library only (Python 3.8+), so it runs on macOS's system python3,
on GitHub Actions, or anywhere else without installing packages.

    python3 crawler/crawl.py                # crawl every company, update data/
    python3 crawler/crawl.py --only Natera  # crawl one company (name substring)

Inputs : data/companies.json  (company list + where its jobs live)
Outputs: data/jobs.json        (current jobs + first-seen dates, read by index.html)
         data/changes.json     (what was added/removed in each run, newest first)

Supported job boards (public JSON endpoints, no login, no scraping of HTML):
  greenhouse, lever, ashby, smartrecruiters, workday, comeet
Only jobs located in Israel are kept (IL_ONLY=0 keeps every country). Each is labelled as a technology type (cs.py) or a general type (jobtypes.py); the tech
site shows only the technology jobs, the "All jobs in Israel" page shows everything.
Companies with any other board keep a "careers" link and are listed without jobs.

Optional: jobs posted on Indeed, LinkedIn and Google Jobs, through a licensed
job-search API (no scraping of those sites). Off unless these are set:
  JOBSEARCH_PROVIDER = jsearch   (OpenWeb Ninja JSearch, Google-for-Jobs data)
                     | serpapi   (SerpApi Google Jobs API)
                     | jobspy    (free JobSpy library: reads LinkedIn/Indeed directly, no key; see jobspy_source.py)
  JOBSEARCH_API_KEY  = your key
  JOBSEARCH_SCOPE    = untracked (default: only companies without a supported board)
                     | all       (every company; costs one query per company per run)
  JOBSEARCH_COUNTRY  = il        (default; two-letter country code)
Those jobs are stored with "source": "aggregator" and "via": "LinkedIn" etc.
"""
import argparse
import datetime as dt
import html
import json
import os
import random
import re
import urllib.parse
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from illoc import is_il, region  # noqa: E402
import cs  # noqa: E402
import jobtypes  # noqa: E402

IL_ONLY = (os.environ.get("IL_ONLY") or "1") != "0"   # set IL_ONLY=0 to keep jobs in every country
CS_ONLY = (os.environ.get("CS_ONLY") or "0") == "1"   # CS_ONLY=1 drops non-technology jobs entirely
US_ONLY = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
UA = "Mozilla/5.0 (israel-tech-jobs-crawler; weekly; contact: repo owner)"
TIMEOUT = 30
MAX_JOBS_PER_COMPANY = 3000  # safety cap for very large employers


# At most this many requests at once to one job-board system; more and they start refusing ("429").
HOST_LIMITS = {"api.lever.co": 6, "www.comeet.com": 6, "apply.workable.com": 4, "api.ashbyhq.com": 12, "boards-api.greenhouse.io": 16,
               "bamboohr": 8, "api.rippling.com": 8, "api.gem.com": 8, "api.smartrecruiters.com": 8}
_SEMS, _SEM_LOCK = {}, threading.Lock()


# Workday limits requests per data centre (wd1, wd5, wd103...), not per company: every company on wd5
# shares one budget. So Workday calls are grouped by data centre, a few at a time, with a short gap.
WD_PER_CLUSTER = int(os.environ.get("WD_PER_CLUSTER") or "2")
WD_GAP = float(os.environ.get("WD_GAP") or "0.6")   # seconds between requests to one data centre


class _Paced:
    """A semaphore that also keeps a minimum gap between the requests it lets through."""
    def __init__(self, n, gap):
        self.sem, self.gap, self.lock, self.last = threading.BoundedSemaphore(n), gap, threading.Lock(), 0.0
        self.base, self.cool = gap, 0.0

    def penalize(self, secs):
        """The data centre said "too many requests": everyone using it waits, and the gap between requests widens."""
        with self.lock:
            self.cool = max(self.cool, time.time() + secs)
            self.gap = min(4.0, self.gap * 1.3)

    def __enter__(self):
        self.sem.acquire()
        with self.lock:
            wait = max(self.last + self.gap, self.cool) - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.gap = max(self.base, self.gap * 0.995)   # eases back to normal while requests go through
        return self

    def __exit__(self, *exc):
        self.sem.release()


def _host_slot(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    host = "bamboohr" if host.endswith(".bamboohr.com") else host
    m = re.search(r"\.(wd\d+)\.myworkdayjobs\.com$", host)
    with _SEM_LOCK:
        if m:
            key = "workday-" + m.group(1)
            if key not in _SEMS:
                _SEMS[key] = _Paced(WD_PER_CLUSTER, WD_GAP)
            return _SEMS[key]
        if host not in _SEMS:
            _SEMS[host] = threading.BoundedSemaphore(HOST_LIMITS.get(host, 16))
        return _SEMS[host]


COMPANY_MAX_SECONDS = int(os.environ.get("COMPANY_MAX_SECONDS") or "900")
CRAWL_MINUTES = float(os.environ.get("CRAWL_MINUTES") or "170")
_LOCAL = threading.local()
_RUN_DEADLINE = [None]


def _check_deadline():
    d = getattr(_LOCAL, "deadline", None)
    if d and time.time() > d:
        raise TimeoutError(f"stopped after {COMPANY_MAX_SECONDS // 60} minutes; yesterday's jobs kept")


def http_json(url, body=None, headers=None, tries=3):
    data = None
    h = {"User-Agent": UA, "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    last = None
    for attempt in range(tries):
        _check_deadline()
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with _host_slot(url):
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise
            last = e
            if e.code in (429, 503):   # "too many requests": wait as long as the server asks, then retry
                try:
                    wait = int(e.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0
                slot = _host_slot(url)
                if hasattr(slot, "penalize"):   # Workday: pause the whole data centre, not just this request
                    slot.penalize(min(120, max(wait, 20 * (attempt + 1)) + random.random() * 5))
                elif attempt + 1 < tries:
                    time.sleep(min(90, max(wait, 4 * 2 ** attempt + random.random() * 3)))
                continue
        except Exception as e:  # network hiccup: back off and retry
            last = e
        time.sleep(2 * (attempt + 1))
    raise last


def _retry_wait(e, url, attempt, tries):
    """After a 429/503: pause as long as the server's Retry-After asks (the whole data centre for Workday)."""
    try:
        wait = int(e.headers.get("Retry-After") or 0)
    except (ValueError, AttributeError):
        wait = 0
    slot = _host_slot(url)
    if hasattr(slot, "penalize"):
        slot.penalize(min(120, max(wait, 20 * (attempt + 1)) + random.random() * 5))
    elif attempt + 1 < tries:
        time.sleep(min(90, max(wait, 4 * 2 ** attempt + random.random() * 3)))


def http_text(url, tries=3, headers=None):
    """A page or feed as text (for job boards that publish XML or HTML rather than JSON)."""
    last = None
    for attempt in range(tries):
        _check_deadline()
        try:
            with _host_slot(url):
                req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise
            last = e
            if e.code in (429, 503):
                _retry_wait(e, url, attempt, tries)
                continue
        except Exception as e:
            last = e
        time.sleep(2 * (attempt + 1))
    raise last


def nan_safe(o):
    """Replace NaN/inf (which json.dump writes but browsers can't read) with empty values."""
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return ""
    if isinstance(o, dict):
        return {k: nan_safe(v) for k, v in o.items()}
    if isinstance(o, list):
        return [nan_safe(v) for v in o]
    return o


def job(title, location, dept, url, posted, source="board", via="", pay="", payn=None, wp="", et="", desc=None):
    """One job. Optional: pay (as the employer shows it), payn (yearly pay in US dollars, for sorting),
    wp (work arrangement: remote/hybrid/onsite) and et (job type: full/part/contract/intern)."""
    d = {
        "title": (title or "").strip(),
        "location": (location or "").strip() if isinstance(location, str) else ", ".join(filter(None, location or [])),
        "department": (dept or "").strip() if isinstance(dept, str) else "",
        "url": url or "",
        "posted": (posted or "")[:10],
    }
    if source != "board":
        d["source"] = source
        d["via"] = via
    if desc:
        import keywords
        t = keywords.text_of(desc)
        if t:
            d["_d"] = t          # read for search words by keywords.build(), never saved
    if pay:
        d["pay"] = pay
    if payn:
        d["payn"] = int(payn)
    if wp:
        d["wp"] = wp
    if et:
        d["et"] = et
    return d


# ---------- pay, work arrangement and job type, as the job boards give them ----------

def norm_wp(v, remote_flag=None):
    t = str(v or "").lower().replace("-", "").replace("_", "").replace(" ", "")
    if "hybrid" in t:
        return "hybrid"
    if "remote" in t or remote_flag is True:
        return "remote"
    if t in ("onsite", "inoffice", "office", "inperson"):
        return "onsite"
    return ""


def norm_et(v):
    t = str(v or "").lower()
    if "intern" in t or "co-op" in t or "coop" in t:
        return "intern"
    if "part" in t:
        return "part"
    if any(w in t for w in ("contract", "temp", "freelance", "consult", "fixed term", "fixedterm", "seasonal")):
        return "contract"
    if "full" in t or "permanent" in t or "regular" in t:
        return "full"
    return ""


_PER_YEAR = {"hour": 2080, "day": 260, "week": 52, "month": 12, "year": 1}


def fmt_pay(lo, hi, cur="USD", interval="year"):
    """("$120K–$160K a year", 140000) from numbers; yearly US-dollar midpoint only for dollar pay."""
    try:
        lo, hi = float(lo or 0), float(hi or lo or 0)
    except (TypeError, ValueError):
        return "", None
    if not hi:
        return "", None
    unit = next((k for k in _PER_YEAR if k in str(interval or "year").lower()), "year")
    sym = {"USD": "$", "ILS": "₪", "EUR": "€", "GBP": "£", "CAD": "CA$"}.get((cur or "USD").upper(), (cur or "") + " ")
    def one(x):
        if unit == "year" and x >= 1000:
            return f"{sym}{x / 1000:.0f}K"
        return f"{sym}{x:,.0f}" if x >= 100 or x == int(x) else f"{sym}{x:,.2f}"
    text = (one(lo) if lo == hi or not lo else f"{one(lo)}–{one(hi)}") + ("" if unit == "year" else f" an {unit}" if unit == "hour" else f" a {unit}")
    mid = ((lo or hi) + hi) / 2 * _PER_YEAR[unit]
    return text, (mid if sym == "$" and 10000 <= mid <= 2000000 else None)


def parse_pay(text):
    """"$81K - $87K" -> ("$81K–$87K", 84000)."""
    if not text:
        return "", None
    nums = [float(a) * {"k": 1e3, "m": 1e6}.get(b.lower(), 1)
            for a, b in re.findall(r"(\d+(?:\.\d+)?)\s*([kKmM]?)", text.replace(",", ""))]
    nums = [n for n in nums if n >= 10]
    if not nums:
        return "", None
    cur = "USD" if "$" in text else "ILS" if "₪" in text else "EUR" if "€" in text else "GBP" if "£" in text else "USD"
    interval = "hour" if re.search(r"/\s*h|hour", text, re.I) else "year"
    return fmt_pay(min(nums), max(nums), cur, interval)

_PAY_WORDS = re.compile(r"salary|pay\b|pay range|compensation|base|wage|hourly|annual|per year|ote|earn|₪|NIS", re.I)
_MONEY = r"(?:[$€£₪]|US\$|USD\s?|NIS\s?|ILS\s?)\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?([kK]\b)?"
_RANGE = re.compile(_MONEY + r"\s*(?:-|–|—|to|and)\s*" + _MONEY + r"(.{0,40})", re.S)
# shekel ranges usually put the currency after the numbers: "25,000-32,000 NIS", "25-32 אלף ₪"
_ILS_RANGE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)\s*(?:-|–|—|to)\s*(\d{1,3}(?:,\d{3})+|\d+)\s*(?:NIS|ILS|₪|ש\"ח|שח)(.{0,40})", re.S)


def pay_from_text(text):
    """A pay range stated in a job description ("The base salary range is $120,000 - $150,000 per year";
    "$45.00 to $60.00 per hour"), as (pay, yearly US-dollar midpoint), or ("", None). Only ranges near pay
    words count, so "$2M–$5M in funding" isn't mistaken for a salary."""
    if not text:
        return "", None
    import html as _h
    t = re.sub(r"<[^>]+>", " ", _h.unescape(_h.unescape(text)))
    t = re.sub(r"\s+", " ", t)
    for m in _RANGE.finditer(t):
        before = t[max(0, m.start() - 160):m.start()]
        after = m.group(5) or ""
        if not (_PAY_WORDS.search(before) or _PAY_WORDS.search(after)):
            continue
        lo = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
        hi = float(m.group(3).replace(",", "")) * (1000 if m.group(4) else 1)
        if hi < lo:
            continue
        sym = m.group(0).lstrip()[:1]
        cur = {"$": "USD", "€": "EUR", "£": "GBP", "₪": "ILS"}.get(sym, "ILS" if re.match(r"\s?(NIS|ILS)", m.group(0)) else "USD")
        if re.search(r"/\s*h(ou)?r|per hour|an hour|hourly", after, re.I) or (hi <= 300 and re.search(r"hour", before[-60:], re.I)):
            unit = "hour"
        elif re.search(r"/\s*mo|per month|a month|monthly", after + before[-60:], re.I) or (cur == "ILS" and hi < 200000):
            unit = "month"
        else:
            unit = "year"
        ok = {"hour": (8, 500), "month": (1000, 200000), "year": (15000, 2000000)}[unit]
        if not (ok[0] <= lo and hi <= ok[1]) or hi > lo * 4:
            continue
        return fmt_pay(lo, hi, cur, unit)
    for m in _ILS_RANGE.finditer(t):
        lo, hi = float(m.group(1).replace(",", "")), float(m.group(2).replace(",", ""))
        if hi < 1000:      # "25-32 אלף ₪": thousands
            lo, hi = lo * 1000, hi * 1000
        if 3000 <= lo <= hi <= 100000 and hi <= lo * 3:
            return fmt_pay(lo, hi, "ILS", "month")
    return "", None


# ---------- board adapters ----------

def greenhouse(ats):
    d = http_json(f"https://boards-api.greenhouse.io/v1/boards/{ats['slug']}/jobs?content=true")
    out = []
    for j in d.get("jobs", []):
        dept = ", ".join(x.get("name", "") for x in (j.get("departments") or []))
        pay, payn = pay_from_text(j.get("content"))   # the pay-transparency range in the description
        out.append(job(j.get("title"), (j.get("location") or {}).get("name"), dept,
                       j.get("absolute_url"), j.get("first_published"), pay=pay, payn=payn,
                       desc=j.get("content")))
    return out


def lever(ats):
    host = ats.get("host", "api.lever.co")
    d = http_json(f"https://{host}/v0/postings/{ats['slug']}?mode=json")
    out = []
    for j in d:
        c = j.get("categories") or {}
        posted = ""
        if j.get("createdAt"):
            posted = dt.datetime.fromtimestamp(j["createdAt"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        sr = j.get("salaryRange") or {}
        pay, payn = fmt_pay(sr.get("min"), sr.get("max"), sr.get("currency"), sr.get("interval")) if sr else ("", None)
        if not pay:
            pay, payn = pay_from_text(" ".join(str(j.get(k) or "") for k in ("additionalPlain", "descriptionPlain")))
        out.append(job(j.get("text"), c.get("location"), c.get("team") or c.get("department"),
                       j.get("hostedUrl"), posted, pay=pay, payn=payn,
                       wp=norm_wp(j.get("workplaceType")), et=norm_et(c.get("commitment")),
                       desc=[j.get("descriptionPlain"), [x.get("text", "") + " " + str(x.get("content", "")) for x in j.get("lists") or []],
                             j.get("additionalPlain")]))
    return out


def ashby(ats):
    d = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{ats['slug']}?includeCompensation=true")
    out = []
    for j in d.get("jobs", []):
        loc = j.get("location") or ""
        if IL_ONLY and not is_il(loc):   # Israel may be one of the job's other locations
            loc = next((x.get("location") for x in (j.get("secondaryLocations") or [])
                        if is_il((x or {}).get("location", ""))), loc)
        comp = j.get("compensation") or {}
        pay, payn = parse_pay(comp.get("scrapeableCompensationSalarySummary") or comp.get("compensationTierSummary") or "")
        out.append(job(j.get("title"), loc, j.get("department") or j.get("team"), j.get("jobUrl"), j.get("publishedAt"),
                       pay=pay, payn=payn, wp=norm_wp(j.get("workplaceType"), j.get("isRemote")), et=norm_et(j.get("employmentType")),
                       desc=j.get("descriptionPlain") or j.get("descriptionHtml")))
    return out


def smartrecruiters(ats):
    slug, out, off = ats["slug"], [], 0
    while True:
        country = "&country=il" if IL_ONLY else ""
        d = http_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={off}{country}")
        for j in d.get("content", []):
            loc = j.get("location") or {}
            out.append(job(j.get("name"), ", ".join(filter(None, [loc.get("city"), loc.get("region"), loc.get("country", "").upper()])),
                           (j.get("department") or {}).get("label"),
                           f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}", j.get("releasedDate"),
                           wp="hybrid" if loc.get("hybrid") else norm_wp("", loc.get("remote")),
                           et=norm_et((j.get("typeOfEmployment") or {}).get("label"))))
        off += 100
        if off >= d.get("totalFound", 0) or off >= MAX_JOBS_PER_COMPANY:
            return out


def workday(ats):
    # ats: {"host": "illumina.wd1.myworkdayjobs.com", "tenant": "illumina", "site": "illumina-careers"}
    base = f"https://{ats['host']}"
    api = f"{base}/wday/cxs/{ats['tenant']}/{ats['site']}/jobs"
    out, off, total = [], 0, None
    # Workday has no reliable country filter across tenants, so search for Israeli place names.
    searches = ats.get("search") or (WORKDAY_IL_SEARCHES if IL_ONLY else [""])
    if isinstance(searches, str):
        searches = [searches]
    seen = set()
    for q in searches:
        off, total = 0, None
        while True:
            d = http_json(api, body={"appliedFacets": {}, "limit": 20, "offset": off, "searchText": q})
            if total is None:
                total = d.get("total", 0)
            posts = d.get("jobPostings", [])
            for j in posts:
                if not (j.get("title") or "").strip():
                    continue   # Workday sometimes returns empty placeholder rows
                path = j.get("externalPath", "")
                if path in seen:
                    continue
                seen.add(path)
                loc = j.get("locationsText") or ""
                if loc.endswith("Locations") and IL_ONLY:
                    loc = path.split("/")[2].replace("-", " ") if path.count("/") >= 2 else loc  # first location is in the path
                out.append(job(j.get("title"), loc, "", f"{base}/en-US/{ats['site']}{path}", workday_date(j.get("postedOn", ""))))
            off += 20
            if not posts or off >= total or off >= MAX_JOBS_PER_COMPANY:
                break
            time.sleep(0.3)
    return out


WORKDAY_IL_SEARCHES = ["Israel", "Tel Aviv", "Haifa", "Jerusalem", "Petah Tikva", "Herzliya",
                       "Yokneam", "Raanana", "Kiryat Gat", "Netanya", "Rehovot", "Yavne", "Migdal Haemek"]


def _grab_js(html, key):
    """Pull a JSON value assigned in the page, e.g. COMPANY_POSITIONS_DATA = [...];"""
    i = html.find(key + " = ")
    if i < 0:
        return None
    j = html.index("=", i) + 1
    while html[j] == " ":
        j += 1
    start, depth, ins, esc = j, 0, False, False
    for j in range(start, len(html)):
        c = html[j]
        if ins:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                ins = False
            continue
        if c == '"':
            ins = True
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                break
    try:
        return json.loads(html[start:j + 1])
    except ValueError:
        return None


def comeet(ats):
    # ats: {"platform": "comeet", "slug": "upwind", "uid": "49.004"}
    page = f"https://www.comeet.com/jobs/{ats['slug']}/{ats['uid']}"
    html = http_text(page)
    out = []
    for p in _grab_js(html, "COMPANY_POSITIONS_DATA") or []:
        loc = p.get("location") or {}
        where = loc.get("city") or loc.get("name") or ""
        if loc.get("country") == "IL" and "israel" not in where.lower():
            where = (where + ", Israel").strip(", ")
        url = p.get("urlActivePage") or p.get("urlComeetHostedPage")
        if not url and p.get("uid"):
            title_slug = re.sub(r"[^a-z0-9]+", "-", (p.get("name") or "job").lower()).strip("-") or "job"
            url = f"{page}/{title_slug}/{p['uid']}"
        out.append(job(p.get("name"), where, p.get("department") or "",
                       url or page + "#" + urllib.parse.quote(p.get("name") or ""), "",   # Comeet gives only an update time
                       wp=norm_wp(p.get("workplace_type")), et=norm_et(p.get("employment_type")),
                       desc=[x.get("value") for x in p.get("details") or [] if isinstance(x, dict)]))
    return out


def workday_date(text):
    """Turn Workday's 'Posted 3 Days Ago' into a date ('30+ Days Ago' becomes 31 days ago)."""
    import re
    today = dt.date.today()
    if "Today" in text:
        return today.isoformat()
    if "Yesterday" in text:
        return (today - dt.timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)(\+?) Days? Ago", text)
    if m and not m.group(2):
        return (today - dt.timedelta(days=int(m.group(1)))).isoformat()
    if m:   # "30+ Days Ago": over a month old, so it's treated as such (not as new)
        return (today - dt.timedelta(days=int(m.group(1)) + 1)).isoformat()
    return ""


# ---------- optional: Indeed / LinkedIn / Google Jobs via a licensed API ----------

def _norm(s):
    import re
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _same_employer(company, employer):
    import re
    strip = lambda x: re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|plc|gmbh|ag|sa|the|laboratories|laboratory|labs|holdings|group|usa|international)\b", "", (x or "").lower())
    a, b = _norm(strip(company)), _norm(strip(employer))
    if not a or not b:
        return False
    if a == b:
        return True
    # "10x Genomics" vs "10x Genomics Inc" is the same employer, but "AccuGenomics" vs "Genomics"
    # or "Abbott Molecular" vs "Abbott" is not: one name may only add a short suffix to the other.
    short, long_ = sorted((a, b), key=len)
    return long_.startswith(short) and len(short) >= 5 and len(short) >= 0.75 * len(long_)


def jobsearch(company):
    provider = (os.environ.get("JOBSEARCH_PROVIDER") or "").lower()
    key = (os.environ.get("JOBSEARCH_API_KEY") or "")
    country = (os.environ.get("JOBSEARCH_COUNTRY") or "")
    if not provider or (not key and provider != "jobspy"):
        return None
    import urllib.parse
    out = []
    if provider == "jsearch":
        url = (os.environ.get("JOBSEARCH_URL") or "https://api.openwebninja.com/jsearch/search-v2")
        q = {"query": f'jobs at "{company}"', "page": 1, "num_pages": 1, "date_posted": "month"}
        q["country"] = country or ("il" if IL_ONLY else "")
        if not q["country"]:
            q.pop("country")
        headers = {"x-api-key": key}
        if "rapidapi" in url:
            headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": urllib.parse.urlparse(url).netloc}
        d = http_json(url + "?" + urllib.parse.urlencode(q), headers=headers)
        rows = d.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("jobs") or []
        for j in rows:
            if not _same_employer(company, j.get("employer_name")):
                continue
            loc = ", ".join(filter(None, [j.get("job_city"), j.get("job_state"), j.get("job_country")]))
            if j.get("job_is_remote"):
                loc = (loc + " (Remote)").strip()
            out.append(job(j.get("job_title"), loc, "", j.get("job_apply_link"),
                           j.get("job_posted_at_datetime_utc"), "aggregator", j.get("job_publisher") or "Google Jobs"))
            out[-1]["employer"] = j.get("employer_name") or ""
    elif provider == "jobspy":
        import jobspy_source
        names = {"linkedin": "LinkedIn", "indeed": "Indeed", "glassdoor": "Glassdoor", "google": "Google Jobs"}
        for j in jobspy_source.listings(company, country or "il"):
            if _same_employer(company, j["company"]):
                out.append(job(j["title"], j["location"], "", j["url"], "", "aggregator", names.get(j["site"], j["site"])))
                out[-1]["employer"] = j["company"]
    elif provider == "serpapi":
        q = {"engine": "google_jobs", "q": f"{company} jobs", "api_key": key}
        if country or IL_ONLY:
            q["gl"] = country or "il"
        d = http_json("https://serpapi.com/search.json?" + urllib.parse.urlencode(q))
        for j in d.get("jobs_results", []):
            if not _same_employer(company, j.get("company_name")):
                continue
            opts = j.get("apply_options") or []
            link = opts[0].get("link") if opts else j.get("share_link", "")
            via = (j.get("via") or "Google Jobs").replace("via ", "")
            out.append(job(j.get("title"), j.get("location"), "", link, "", "aggregator", via))
            out[-1]["employer"] = j.get("company_name") or ""
    return out


SEARCH_ALLOWED = None   # with JobSpy: the companies allowed a LinkedIn/Indeed search this run


def merge_aggregator(c, board_jobs):
    """Add aggregator jobs that aren't already on the company's own board."""
    scope = (os.environ.get("JOBSEARCH_SCOPE") or "untracked")
    if scope != "all" and board_jobs is not None:
        return board_jobs, None
    if SEARCH_ALLOWED is not None and c["name"] not in SEARCH_ALLOWED:
        return board_jobs, None   # its turn comes on a later run
    try:
        extra = jobsearch(c["name"])
    except Exception as e:
        return board_jobs, f"job search: {type(e).__name__}: {e}"[:200]
    if extra is None:
        return board_jobs, None
    have = {_norm(j["title"]) for j in (board_jobs or [])}
    merged = list(board_jobs or [])
    for j in extra:
        if _norm(j["title"]) not in have:
            have.add(_norm(j["title"]))
            merged.append(j)
    return merged, None



def _place(*parts):
    return ", ".join(p for p in parts if p and isinstance(p, str))


def workable(ats):
    # Workable's public careers widget: {"name": ..., "jobs": [...]}
    d = http_json(f"https://apply.workable.com/api/v1/widget/accounts/{ats['slug']}")
    out = []
    for j in d.get("jobs", []):
        locs = j.get("locations") or [{"city": j.get("city"), "region": j.get("state"), "country": j.get("country")}]
        loc = "; ".join(_place(l.get("city"), l.get("region"), l.get("country")) for l in locs if l) or \
            ("Remote" if j.get("telecommuting") else "")
        link = j.get("url") or j.get("shortlink") or \
            (f"https://apply.workable.com/{ats['slug']}/j/{j['shortcode']}/" if j.get("shortcode") else "")
        out.append(job(j.get("title"), loc, j.get("department"), link, j.get("published_on") or j.get("created_at"),
                       wp=norm_wp("", j.get("telecommuting")), et=norm_et(j.get("employment_type"))))
    return out


def bamboohr(ats):
    # BambooHR careers page data: {"result": [{"id", "jobOpeningName", "location": {...}, ...}]}
    d = http_json(f"https://{ats['slug']}.bamboohr.com/careers/list", headers={"Accept": "application/json"})
    out = []
    for j in d.get("result", []):
        l = j.get("atsLocation") or j.get("location") or {}
        loc = _place(l.get("city"), l.get("state") or l.get("province"), l.get("country")) or \
            ("Remote" if j.get("isRemote") else "")
        out.append(job(j.get("jobOpeningName"), loc, j.get("departmentLabel"),
                       f"https://{ats['slug']}.bamboohr.com/careers/{j.get('id')}", "",
                       wp=norm_wp(j.get("locationType"), j.get("isRemote")), et=norm_et(j.get("employmentStatusLabel"))))
    return out


def recruitee(ats):
    d = http_json(f"https://{ats['slug']}.recruitee.com/api/offers/")
    out = []
    for j in d.get("offers", []):
        sal = j.get("salary") or {}
        pay, payn = fmt_pay(sal.get("min"), sal.get("max"), sal.get("currency"), sal.get("period")) \
            if isinstance(sal, dict) and sal.get("max") else pay_from_text(j.get("description"))
        out.append(job(j.get("title"), j.get("location") or _place(j.get("city"), j.get("state_name"), j.get("country")),
                       j.get("department"), j.get("careers_url"), j.get("published_at"), pay=pay, payn=payn,
                       wp="remote" if j.get("remote") else "", et=norm_et(j.get("employment_type_code")),
                       desc=[j.get("description"), j.get("requirements")]))
    return out


def breezy(ats):
    d = http_json(f"https://{ats['slug']}.breezy.hr/json")
    out = []
    for j in d if isinstance(d, list) else []:
        l = j.get("location") or {}
        loc = l.get("name") or _place(l.get("city"), (l.get("state") or {}).get("name"), (l.get("country") or {}).get("name"))
        pay, payn = parse_pay(j.get("salary")) if isinstance(j.get("salary"), str) and j.get("salary") else ("", None)
        out.append(job(j.get("name"), loc, j.get("department"), j.get("url"), j.get("published_date"), pay=pay, payn=payn))
    return out


def rippling(ats):
    # Rippling lists a job once per location; merge them.
    d = http_json(f"https://api.rippling.com/platform/api/ats/v1/board/{ats['slug']}/jobs")
    by = {}
    for j in d if isinstance(d, list) else []:
        k = j.get("uuid") or j.get("url")
        loc = (j.get("workLocation") or {}).get("label") or ""
        if re.fullmatch(r"[A-Z]{2}", loc):
            loc += ", US"   # sometimes only the state is given
        if k in by:
            if loc and loc not in by[k]["locs"]:
                by[k]["locs"].append(loc)
            continue
        by[k] = {"j": j, "locs": [loc] if loc else []}
    return [job(v["j"].get("name"), "; ".join(v["locs"]), (v["j"].get("department") or {}).get("label"),
                v["j"].get("url"), "") for v in by.values()]


def gem(ats):
    d = http_json(f"https://api.gem.com/job_board/v0/{ats['slug']}/job_posts/")
    out = []
    for j in d if isinstance(d, list) else []:
        locs = [(o.get("location") or {}).get("name") for o in j.get("offices") or []] or [(j.get("location") or {}).get("name")]
        loc = "; ".join(dict.fromkeys(l for l in locs if l)) or ("Remote" if j.get("location_type") == "remote" else "")
        pay, payn = pay_from_text(j.get("content"))
        out.append(job(j.get("title"), loc, ", ".join(x.get("name", "") for x in j.get("departments") or []),
                       j.get("absolute_url"), j.get("first_published_at") or j.get("created_at"),
                       pay=pay, payn=payn, desc=j.get("content"),
                       wp=norm_wp(j.get("location_type")), et=norm_et(j.get("employment_type"))))
    return out

# ---- more job-board systems (public feeds the boards publish for applicants) ----

def pinpoint(ats):
    # Pinpoint: https://{slug}.pinpointhq.com/postings.json
    d = http_json(f"https://{ats['slug']}.pinpointhq.com/postings.json")
    out = []
    for j in d.get("data", []) if isinstance(d, dict) else []:
        loc = j.get("location") or {}
        where = _place(loc.get("city"), loc.get("province"), loc.get("name"))
        pay, payn = ("", None)
        if j.get("compensation_visible") and j.get("compensation_maximum"):
            pay, payn = fmt_pay(j.get("compensation_minimum"), j.get("compensation_maximum"),
                                j.get("compensation_currency"), j.get("compensation_frequency") or "year")
        dept = ((j.get("job") or {}).get("department") or {}).get("name")
        out.append(job(j.get("title"), where or ("Remote" if j.get("workplace_type") == "remote" else ""), dept,
                       j.get("url"), "", pay=pay, payn=payn, wp=norm_wp(j.get("workplace_type")),
                       et=norm_et(j.get("employment_type_text") or j.get("employment_type")),
                       desc=[j.get("description"), j.get("key_responsibilities"), j.get("skills_knowledge_expertise")]))
    return out


def personio(ats):
    # Personio: https://{slug}.jobs.personio.de/xml?language=en (the XML feed employers switch on)
    import xml.etree.ElementTree as ET
    root = ET.fromstring(http_text(f"https://{ats['slug']}.jobs.personio.de/xml?language=en"))
    out = []
    for p in root.iter("position"):
        g = lambda t: (p.findtext(t) or "").strip()   # noqa: E731
        offices = [g("office")] + [(o.text or "").strip() for o in p.findall("additionalOffices/office")]
        loc = "; ".join(dict.fromkeys(o for o in offices if o))
        url = g("applyUrl") or f"https://{ats['slug']}.jobs.personio.de/job/{g('id')}"
        out.append(job(g("name"), loc, g("department"), url, g("createdAt")[:10],
                       et=norm_et(g("employmentType") + " " + g("schedule")),
                       desc=[jd.findtext("value") for jd in p.findall("jobDescriptions/jobDescription")]))
    return out


def teamtailor(ats):
    # Teamtailor: the careers site's RSS feed, https://{slug}.teamtailor.com/jobs.rss
    import email.utils
    import xml.etree.ElementTree as ET
    host = ats.get("host") or f"{ats['slug']}.teamtailor.com"
    root = ET.fromstring(http_text(f"https://{host}/jobs.rss"))
    ns = {"tt": "https://teamtailor.com/locations"}
    out = []
    for it in root.iter("item"):
        locs = [_place(l.findtext("tt:city", namespaces=ns), l.findtext("tt:country", namespaces=ns))
                for l in it.findall("tt:locations/tt:location", ns)]
        remote = (it.findtext("remoteStatus") or "").lower()
        posted = ""
        try:
            posted = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            pass
        out.append(job(it.findtext("title"), "; ".join(l for l in locs if l) or ("Remote" if remote == "fully" else ""),
                       it.findtext("tt:department", namespaces=ns) or "", it.findtext("link"), posted,
                       wp="remote" if remote == "fully" else norm_wp(remote), desc=it.findtext("description")))
    return out



# ---- iCIMS and Oracle Recruiting Cloud ----

ICIMS_MAX_PAGES = int(os.environ.get("ICIMS_MAX_PAGES") or "20")      # 50 jobs a page
_ICIMS_ROW = re.compile(r'<li class="iCIMS_JobCardItem"', re.I)


def _icims_place(raw):
    """iCIMS writes places as "US-NJ-Moorestown" (country-state-city); several are joined with " | "."""
    out = []
    for p in re.split(r"\s*\|\s*|\s*;\s*", raw or ""):
        m = re.match(r"^([A-Z]{2})-([A-Z]{2,3})-(.+)$", p.strip())
        if m:
            out.append(f"{m.group(3).strip()}, {m.group(2)}" + ("" if m.group(1) == "US" else f", {m.group(1)}"))
        elif re.match(r"^[A-Z]{2}-[A-Z]{2,3}$", p.strip()):
            out.append(p.strip()[3:] + ", " + p.strip()[:2])
        elif p.strip():
            out.append(p.strip())
    return "; ".join(out)


def icims(ats):
    # iCIMS careers portals: https://{slug}.icims.com/jobs/search?pr={page}&in_iframe=1 (the HTML iCIMS serves
    # inside the employer's own careers page; it needs the headers a browser sends for an embedded page).
    host = ats["slug"] if "." in ats["slug"] else f"{ats['slug']}.icims.com"
    hdr = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "same-origin",
           "Referer": f"https://{host}/jobs/search", "Upgrade-Insecure-Requests": "1",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
    out, seen = [], set()
    for page in range(ICIMS_MAX_PAGES):
        html_ = http_text(f"https://{host}/jobs/search?pr={page}&in_iframe=1", headers=hdr)
        rows = _ICIMS_ROW.split(html_)[1:]
        new = 0
        for r in rows:
            m = re.search(r'href="(https?://[^"]+?/jobs/(\d+)/[^"?]+/job)', r)
            if not m or m.group(2) in seen:
                continue
            seen.add(m.group(2))
            new += 1
            title = re.search(r"<h3[^>]*>(.*?)</h3>", r, re.S)
            loc = re.search(r'field-label">Job Locations</span>\s*<span[^>]*>(.*?)</span>', r, re.S)

            def field(name):
                f = re.search(r">\s*" + name + r"\s*</dt>\s*<dd[^>]*>\s*<span[^>]*>(.*?)</span>", r, re.S | re.I)
                return re.sub(r"<[^>]+>|\s+", " ", f.group(1)).strip() if f else ""
            when = re.search(r"\((\d{1,2})/(\d{1,2})/(\d{4})[^)]*\)", r)
            posted = f"{when.group(3)}-{int(when.group(1)):02d}-{int(when.group(2)):02d}" if when else ""
            desc = re.search(r'class="col-xs-12 description">(.*?)</div>', r, re.S)
            place = _icims_place(re.sub(r"<[^>]+>", "", loc.group(1)).strip() if loc else "")
            out.append(job(re.sub(r"<[^>]+>|\s+", " ", title.group(1)).strip() if title else "", place,
                           field("Category"), m.group(1), posted, wp=norm_wp(field("Location Type")),
                           et=norm_et(field("Position Type")), desc=desc.group(1) if desc else None))
        if not new or len(rows) < 20:
            break
    return out


ORACLE_DAYS = int(os.environ.get("ORACLE_DAYS") or "45")     # read the newest jobs, back this many days


def oracle(ats):
    # Oracle Recruiting Cloud (careers sites at *.oraclecloud.com/hcmUI/CandidateExperience/…/sites/CX_n):
    # the public job search the site itself calls, newest first, 200 at a time.
    host, _, site = ats["slug"].partition("/")
    site = ats.get("site") or site or "CX_1"
    import datetime as _dt
    cut = (_dt.date.today() - _dt.timedelta(days=ORACLE_DAYS)).isoformat()
    out = []
    for offset in range(0, 4000, 200):
        d = http_json(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                      f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},"
                      f"limit=200,offset={offset},sortBy=POSTING_DATES_DESC")
        items = (d or {}).get("items") or [{}]
        reqs = items[0].get("requisitionList") or []
        old = 0
        for r in reqs:
            posted = (r.get("PostedDate") or "")[:10]
            if posted and posted < cut:
                old += 1
                continue
            locs = [r.get("PrimaryLocation") or ""] + [x.get("Name") or "" for x in r.get("secondaryLocations") or []]
            out.append(job(r.get("Title"), "; ".join(dict.fromkeys(l for l in locs if l)),
                           r.get("JobFamily") or r.get("JobFunction") or r.get("Department") or "",
                           f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{r.get('Id')}", posted,
                           wp=norm_wp(r.get("WorkplaceType") or r.get("WorkplaceTypeCode")),
                           et=norm_et(" ".join(str(r.get(k) or "") for k in ("JobSchedule", "WorkerType", "ContractType"))),
                           desc=[r.get("ShortDescriptionStr"), r.get("ExternalResponsibilitiesStr"),
                                 r.get("ExternalQualificationsStr")]))
        if len(reqs) < 200 or old == len(reqs):
            break
    return out



# ---- any careers site that marks its job pages up for Google (schema.org JobPosting) ----

JSONLD_MAX_PAGES = int(os.environ.get("JSONLD_MAX_PAGES") or "150")
JSONLD_DAYS = int(os.environ.get("JSONLD_DAYS") or "60")
_JOBLIKE = re.compile(r"/(?:jobs?|careers?|positions?|openings?|opportunit(?:y|ies)|vacanc(?:y|ies)|requisitions?|"
                      r"job-?details?|jobdetail|posting|role)s?/[^?#]*[a-z0-9]", re.I)
_LD = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)


def _sitemap_urls(root, limit=4000):
    """(url, lastmod) pairs from a site's sitemaps (robots.txt's Sitemap lines, else /sitemap.xml)."""
    maps = []
    try:
        maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", http_text(root + "/robots.txt", tries=1))
    except Exception:
        pass
    maps = maps or [root + "/sitemap.xml"]
    out, seen = [], set()
    while maps and len(seen) < 12:
        m = maps.pop(0)
        if m in seen:
            continue
        seen.add(m)
        try:
            x = http_text(m, tries=1)
        except Exception:
            continue
        if "<sitemapindex" in x:
            kids = re.findall(r"<loc>\s*(.*?)\s*</loc>", x)
            # job sitemaps first
            maps += sorted(kids, key=lambda u: 0 if re.search(r"job|career|position|posting", u, re.I) else 1)[:20]
            continue
        for block in re.findall(r"<url>(.*?)</url>", x, re.S):
            loc = re.search(r"<loc>\s*(.*?)\s*</loc>", block)
            mod = re.search(r"<lastmod>\s*(.*?)\s*</lastmod>", block)
            if loc:
                out.append((html.unescape(loc.group(1)), (mod.group(1)[:10] if mod else "")))
        if len(out) >= limit:
            break
    return out


def _postings(page):
    """Every JobPosting object in a page's JSON-LD blocks."""
    found = []

    def walk(o):
        if isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            t = o.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                found.append(o)
            for k in ("@graph", "mainEntity", "itemListElement", "item"):
                if k in o:
                    walk(o[k])
    for block in _LD.findall(page or ""):
        try:
            walk(json.loads(block.strip()))
        except ValueError:
            try:
                walk(json.loads(re.sub(r"[\x00-\x1f]", " ", block.strip())))
            except ValueError:
                continue
    return found


def _ld_place(p):
    a = (p or {}).get("address") or {}
    if isinstance(a, str):
        return a
    c = a.get("addressCountry")
    c = c.get("name") if isinstance(c, dict) else c
    return _place(a.get("addressLocality"), a.get("addressRegion"), c)


def posting_job(o, url):
    """A crawler job from one schema.org JobPosting."""
    locs = o.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    where = "; ".join(dict.fromkeys(x for x in (_ld_place(l) for l in locs) if x))
    remote = "TELECOMMUTE" in str(o.get("jobLocationType") or "").upper()
    if not where and remote:
        req = o.get("applicantLocationRequirements") or {}
        req = req[0] if isinstance(req, list) and req else req
        where = "Remote, " + (req.get("name") if isinstance(req, dict) and req.get("name") else "")
    pay, payn = "", None
    sal = o.get("baseSalary") or {}
    if isinstance(sal, dict):
        v = sal.get("value") or {}
        if isinstance(v, dict) and (v.get("maxValue") or v.get("value")):
            pay, payn = fmt_pay(v.get("minValue") or v.get("value"), v.get("maxValue") or v.get("value"),
                                sal.get("currency") or "USD", (v.get("unitText") or "year").lower())
    et = o.get("employmentType")
    et = " ".join(et) if isinstance(et, list) else (et or "")
    return job(html.unescape(str(o.get("title") or "")).strip(), where.strip(", "),
               str(o.get("occupationalCategory") or o.get("industry") or "")[:80], o.get("url") or url,
               str(o.get("datePosted") or "")[:10], pay=pay, payn=payn, wp="remote" if remote else "",
               et=norm_et(et.replace("_", " ")), desc=o.get("description"))


def jsonld(ats):
    # ats: {"platform": "jsonld", "slug": "https://careers.example.com"} — the job pages listed in the site's
    # sitemap, newest first, read for their JobPosting data.
    root = re.match(r"https?://[^/]+", ats["slug"] if "://" in ats["slug"] else "https://" + ats["slug"]).group(0)
    import datetime as _dt
    cut = (_dt.date.today() - _dt.timedelta(days=JSONLD_DAYS)).isoformat()
    pages = [(u, m) for u, m in _sitemap_urls(root) if _JOBLIKE.search(u) and (not m or m >= cut)]
    pages.sort(key=lambda x: x[1], reverse=True)
    out, misses = [], 0
    for u, _ in pages[:JSONLD_MAX_PAGES]:
        try:
            found = _postings(http_text(u, tries=1))
        except Exception:
            found = []
        if not found:
            misses += 1
            if misses >= 15 and not out:
                break          # these pages don't carry job data
            continue
        for o in found:
            if str(o.get("validThrough") or "9999")[:10] < _dt.date.today().isoformat():
                continue       # closed
            j = posting_job(o, u)
            if j["title"]:
                out.append(j)
    return out


ADAPTERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby,
            "smartrecruiters": smartrecruiters, "workday": workday, "comeet": comeet,
            "workable": workable, "bamboohr": bamboohr, "recruitee": recruitee, "breezy": breezy, "rippling": rippling,
            "gem": gem, "pinpoint": pinpoint, "personio": personio, "teamtailor": teamtailor,
            "icims": icims, "oracle": oracle, "jsonld": jsonld}


def keep(jobs, company=""):
    """Keep Israeli jobs and label each with its type, level and region.

    Technology jobs get a "category" (cs.py) and appear on the tech site; every other job gets a
    general "group" (jobtypes.py) and appears only on the "All jobs in Israel" page."""
    out = []
    for j in jobs:
        if IL_ONLY and not is_il(j["location"]):
            continue
        cat = cs.category(j["title"], j.get("department", ""), company)
        if CS_ONLY and not cat:
            continue
        j["category"] = cat
        if not cat:
            j["group"] = jobtypes.general(j["title"], j.get("department", ""))
        j["level"] = cs.level(j["title"])
        j["region"] = region(j["location"])
        out.append(j)
    return out


def crawl_company(c):
    if _RUN_DEADLINE[0] is None:
        _RUN_DEADLINE[0] = time.time() + CRAWL_MINUTES * 60
    if time.time() > _RUN_DEADLINE[0]:
        return c["name"], None, "not read: the run's time limit was reached (yesterday's jobs kept)"
    _LOCAL.deadline = time.time() + COMPANY_MAX_SECONDS
    try:
        return _crawl_company(c)
    except Exception as e:   # never let one company stop the run
        return c["name"], None, f"{type(e).__name__}: {e}"[:200]
    finally:
        _LOCAL.deadline = None


def _crawl_company(c):
    ats = c.get("ats")
    if not ats or ats.get("platform") not in ADAPTERS:
        merged, err = merge_aggregator(c, None)
        if merged:
            merged = keep(merged, c["name"])
        if merged:
            return c["name"], merged, None
        return c["name"], None, err or "no supported job board"
    try:
        jobs = ADAPTERS[ats["platform"]](ats)
        jobs, _ = merge_aggregator(c, jobs)
        jobs = keep(jobs, c["name"])
        # de-duplicate on URL
        seen, uniq = set(), []
        for j in jobs:
            k = (j["url"] or "") + "|" + j["title"] + "|" + j["location"]
            if k not in seen:
                seen.add(k)
                uniq.append(j)
        return c["name"], uniq, None
    except Exception as e:
        return c["name"], None, f"{type(e).__name__}: {e}"[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="crawl only companies whose name contains this text")
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()

    companies = json.load(open(os.path.join(DATA, "companies.json")))
    jobs_path = os.path.join(DATA, "jobs.json")
    prev = json.load(open(jobs_path)) if os.path.exists(jobs_path) else {"companies": {}}
    today = dt.date.today().isoformat()

    todo = [c for c in companies if not a.only or a.only.lower() in c["name"].lower()]
    global SEARCH_ALLOWED
    if (os.environ.get("JOBSEARCH_PROVIDER") or "").lower() == "jobspy":
        # JobSpy can only search a limited number of companies per run without being blocked,
        # so take turns: the companies searched longest ago (or never) go first.
        scope = (os.environ.get("JOBSEARCH_SCOPE") or "untracked")
        cap = int((os.environ.get("JOBSPY_MAX_COMPANIES") or "75") or 0) or len(todo)
        wants = [c for c in todo if scope == "all" or not c.get("ats") or c["ats"].get("platform") not in ADAPTERS]
        wants.sort(key=lambda c: prev.get("companies", {}).get(c["name"], {}).get("searched", ""))
        SEARCH_ALLOWED = {c["name"] for c in wants[:cap]}
    results = {}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for name, jobs, err in ex.map(crawl_company, todo):
            results[name] = (jobs, err)
            if err != "no supported job board":
                status = f"{len(jobs)} jobs" if jobs is not None else err
                print(f"{name:45s} {status}", flush=True)

    out_companies = dict(prev.get("companies", {}))
    added, removed = [], []
    for c in todo:
        name = c["name"]
        jobs, err = results[name]
        old = prev.get("companies", {}).get(name, {})
        old_by_url = {j["url"]: j for j in old.get("jobs", [])}
        # (jobs kept in brief — listed over a month ago — have only a web address and a date)
        old_by_title = {(j["title"], j.get("location", "")): j for j in old.get("jobs", []) if j.get("title")}
        entry = {"checked": today, "error": err}
        searched = SEARCH_ALLOWED is None or name in SEARCH_ALLOWED
        if old.get("searched") or searched:
            entry["searched"] = today if searched and (os.environ.get("JOBSEARCH_PROVIDER") or "") else old.get("searched", "")
        if jobs is None:
            # keep last good list if the board failed this week. Drop LinkedIn/Indeed listings saved
            # before the employer name was recorded: an earlier name match was too loose.
            entry["jobs"] = [j for j in old.get("jobs", []) if j.get("source") != "aggregator" or j.get("employer")]
            entry["last_ok"] = old.get("last_ok")
        else:
            for j in jobs:
                o = old_by_url.get(j["url"]) or old_by_title.get((j["title"], j.get("location", "")))
                # a board crawled for the first time: its jobs are not news (the posting date stands in)
                j["first_seen"] = o["first_seen"] if o else today if old or not prev.get("companies") or not j.get("posted") else ""
                if o and "coverage" in o:
                    j["coverage"] = o["coverage"]
                if not o and old:
                    added.append({"company": name, "title": j["title"], "url": j["url"]})
            new_urls = {j["url"] for j in jobs}
            new_titles = {(j["title"], j.get("location", "")) for j in jobs}
            for u, o in old_by_url.items():
                if u not in new_urls and o.get("title") and (o["title"], o.get("location", "")) not in new_titles:
                    removed.append({"company": name, "title": o.get("title", ""), "url": u})
            entry["jobs"] = jobs
            entry["last_ok"] = today
        out_companies[name] = entry

    import keywords
    # The extras below never stop a crawl: if one fails, the jobs are still saved and published.
    try:
        keywords.build(out_companies)   # search words and requirements from this run's job descriptions
    except Exception as e:
        print(f"::warning::search words skipped: {type(e).__name__}: {e}")
    for c in out_companies.values():    # descriptions are never saved in jobs.json
        for j in c.get("jobs", []):
            j.pop("_d", None)
    try:
        slim_old(out_companies)
    except Exception as e:
        print(f"::warning::old jobs not shortened: {type(e).__name__}: {e}")
    try:
        # the descriptions themselves, for the job pages (kept on the desc-data branch, not in this history)
        print(f"descriptions saved for {keywords.save_descriptions(os.path.join(DATA, 'desc.json.gz'), out_companies):,} jobs")
    except Exception as e:
        print(f"::warning::descriptions not saved: {type(e).__name__}: {e}")
    total = sum(len(v["jobs"]) for v in out_companies.values())
    json.dump(nan_safe({"generated": today, "total_jobs": total, "companies": out_companies}),
              open(jobs_path, "w"), indent=0, ensure_ascii=False)

    ch_path = os.path.join(DATA, "changes.json")
    changes = json.load(open(ch_path)) if os.path.exists(ch_path) else []
    if not a.only:
        changes.insert(0, {"date": today, "added": len(added), "removed": len(removed),
                           "added_jobs": added[:500], "removed_jobs": removed[:500]})
        json.dump(changes[:52], open(ch_path, "w"), indent=0, ensure_ascii=False)
    if os.environ.get("JOBSEARCH_PROVIDER") and (os.environ.get("COVERAGE_CHECK") or "1") != "0":
        try:
            import coverage_check
            coverage_check.run(DATA, only_new=os.environ.get("COVERAGE_ALL") != "1")
        except Exception as e:
            print("coverage check skipped:", e)
    write_site(companies)
    print(f"\n{total} jobs total; {len(added)} new, {len(removed)} removed since last run.")


def is_tech(j):
    """A technology job (shown on the tech site). Jobs saved before non-tech jobs were kept all count."""
    return bool(j.get("category")) or "group" not in j


SITE_MAX_DAYS = int(os.environ.get("SITE_MAX_DAYS") or "31")   # the website shows jobs from the past month only


def job_date(j):
    """When a job was listed: the employer's posting date when the job board gives one (and it's a real
    date), otherwise the day the crawler first saw it. A job kept in brief ("old") is older than anything shown."""
    if j.get("old"):
        return ""
    p = (j.get("posted") or "")[:10]
    ok = re.fullmatch(r"\d{4}-\d{2}-\d{2}", p) and p <= dt_today()
    return min(p if ok else "9999", j.get("first_seen") or "9999")


def dt_today():
    import datetime as _d
    return _d.date.today().isoformat()


def recent_only(companies_jobs, days=None):
    """{name: {"jobs": [...]}} without jobs listed more than `days` (default SITE_MAX_DAYS) ago.
    jobs.json keeps everything, so first-seen dates aren't lost; only the website leaves old jobs out."""
    import datetime as _d
    days = SITE_MAX_DAYS if days is None else days
    if not days:
        return companies_jobs
    cut = (_d.date.today() - _d.timedelta(days=days)).isoformat()
    out = {}
    for n, c in companies_jobs.items():
        keep = [j for j in c["jobs"] if job_date(j) >= cut]
        if keep:
            out[n] = dict(c, jobs=keep)
    return out


def slim_old(companies_jobs):
    """Jobs listed more than SITE_MAX_DAYS ago aren't shown anywhere, so jobs.json keeps only what the next
    crawl needs to recognise them (web address and
    first-seen date) — not their full details. Each crawl reads every
    job afresh from the employer's board, so nothing is lost; it only keeps the saved file (and the repository's
    history) small. Without this record an undated job that's still open would come back as "new"."""
    import datetime as _d
    if not SITE_MAX_DAYS:
        return companies_jobs
    cut = (_d.date.today() - _d.timedelta(days=SITE_MAX_DAYS)).isoformat()
    n = 0
    for c in companies_jobs.values():
        out = []
        for j in c.get("jobs", []):
            if job_date(j) < cut and not j.get("old"):
                j, n = {"url": j["url"], "first_seen": j.get("first_seen", ""), "old": 1}, n + 1
            out.append(j)
        c["jobs"] = out
    if n:
        print(f"{n} jobs listed more than {SITE_MAX_DAYS} days ago kept in brief only")
    return companies_jobs



_COV_KEYS = ("linkedin", "indeed", "glassdoor", "google")


def compact_site_jobs(jobs):
    """The website's copy of a company's jobs, made smaller: the web address every job shares is stored once
    ("u"), "first seen" only when it differs from the posting date, the LinkedIn/Indeed check as four letters
    ("cv": 1 = found, 0 = not found, - = not checked), and no "source" for jobs read from the employer's board.
    The page puts it all back (see load() in index.html)."""
    urls = [j.get("url") or "" for j in jobs]
    pre = os.path.commonprefix(urls) if len(urls) > 1 else ""
    pre = pre[:pre.rfind("/") + 1] if pre else ""
    out = []
    for j in jobs:
        k = {}
        for f, v in j.items():
            if f in ("kw", "coverage") or (f == "source" and v == "board") or \
                    (v in (None, "", []) and f not in ("title", "location", "url")):
                continue
            if f == "first_seen" and v == j.get("posted"):
                continue
            k[f] = v
        if pre:
            k["url"] = (j.get("url") or "")[len(pre):]
        cov = j.get("coverage")
        if isinstance(cov, dict) and any(cov.get(x) is not None for x in _COV_KEYS):
            k["cv"] = "".join("-" if cov.get(x) is None else "1" if cov.get(x) else "0" for x in _COV_KEYS)
        out.append(k)
    return {"u": pre, "jobs": out} if len(pre) > 12 else {"jobs": out}


def write_site(companies=None):
    """Bundle everything index.html needs into data/site.json."""
    if companies is None:
        companies = json.load(open(os.path.join(DATA, "companies.json")))
    jobs = json.load(open(os.path.join(DATA, "jobs.json")))
    ch_path = os.path.join(DATA, "changes.json")
    changes = json.load(open(ch_path)) if os.path.exists(ch_path) else []
    first = min((j["first_seen"] for c in jobs["companies"].values() for j in c["jobs"] if j.get("first_seen")), default=jobs["generated"])
    meta = [{"name": c["name"], "size": c.get("size", "small"), "careers": c.get("careers", ""),
             "ats": (c.get("ats") or {}).get("platform", ""),
             "partial_total": c.get("partial_total") if c.get("partial_total") and len(jobs["companies"].get(c["name"], {}).get("jobs", [])) < c.get("partial_total", 0) else None}
            for c in companies]
    # map coordinates for the "near a place" search, and the list of places that search offers
    import geo
    for c in recent_only(jobs["companies"]).values():
        geo.place_jobs(c["jobs"])
    json.dump(geo.anchors(), open(os.path.join(DATA, "places.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    hist = [{k: v for k, v in c.items() if k in ("date", "added", "removed")} for c in changes]
    # site.json: technology jobs only (the tech site, digests and alerts); site-all.json: every job.
    recent = recent_only(jobs["companies"])
    import curation   # duplicate postings shown once with a count, known misspellings fixed
    recent, _ = curation.clean_companies(recent, "main", {c["name"]: c.get("origin") for c in companies})
    meta = [dict(m, name=curation.display_name(m["name"])) for m in meta if curation.status(m["name"]) != "exclude"]
    tech = {n: {"jobs": [j for j in c["jobs"] if is_tech(j)]} for n, c in recent.items()}
    tech = {n: c for n, c in tech.items() if c["jobs"]}
    every = {n: {"jobs": c["jobs"]} for n, c in recent.items()}
    import keywords
    for fname, comp in (("site.json", tech), ("site-all.json", every)):
        # search words from the job descriptions go in kw*.json, which the page loads only when searching
        keywords.write(os.path.join(DATA, fname.replace("site", "kw", 1)), comp, jobs["generated"])
        comp = {n: compact_site_jobs(c["jobs"]) for n, c in comp.items()}
        json.dump(nan_safe({"generated": jobs["generated"], "first_run": first, "meta": meta, "companies": comp,
                            "changes": hist}),
                  open(os.path.join(DATA, fname), "w"), separators=(",", ":"), ensure_ascii=False)
    write_feed({"generated": jobs["generated"], "companies": tech})


def write_feed(jobs, site_url=None, limit=500):
    """RSS feed of jobs first seen in the latest run, for RSS-to-email newsletters."""
    from xml.sax.saxutils import escape
    site_url = site_url or (os.environ.get("SITE_URL") or "")
    latest = jobs["generated"]
    # jobs kept in brief ("old": listed over a month ago) are never news
    items = [(n, j) for n, c in jobs["companies"].items() for j in c["jobs"]
             if j.get("first_seen") == latest and not j.get("old")]
    first_run = all(j.get("first_seen") == latest for c in jobs["companies"].values() for j in c["jobs"])
    if first_run:
        items = []  # nothing is "new" on the very first crawl
    items.sort(key=lambda x: (x[0].lower(), x[1]["title"].lower()))
    pub = dt.datetime.strptime(latest, "%Y-%m-%d").strftime("%a, %d %b %Y 06:00:00 +0000")
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0"><channel>',
           "<title>New tech jobs in Israel</title>", f"<link>{escape(site_url)}</link>",
           f"<description>{len(items)} jobs first seen on {latest}</description>", f"<lastBuildDate>{pub}</lastBuildDate>"]
    for n, j in items[:limit]:
        desc = escape(f"{n} · {j.get('category', '')} · {j.get('location', '')}" + (f" · via {j['via']}" if j.get("via") else ""))
        out.append(f"<item><title>{escape(j['title'] + ' — ' + n)}</title><link>{escape(j['url'])}</link>"
                   f"<guid isPermaLink=\"false\">{escape(j['url'] or n + j['title'])}</guid><pubDate>{pub}</pubDate>"
                   f"<description>{desc}</description></item>")
    out.append("</channel></rss>")
    open(os.path.join(DATA, "feed.xml"), "w").write("\n".join(out))


if __name__ == "__main__":
    sys.exit(main())
