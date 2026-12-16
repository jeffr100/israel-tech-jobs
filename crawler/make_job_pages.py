#!/usr/bin/env python3
"""One small page per job, plus sitemap.xml and robots.txt, so search engines can list the jobs.

Google lists jobs in its job search ("Google for Jobs") only from pages about a single job that carry
schema.org JobPosting data. The list pages can't do that, so this writes jobs/<id>.html for every job
on a site, each with that data, a short description, and a link to apply on the employer's own site.
The pages are rebuilt on every publish, so a job that closes disappears from the site the same day.

Run from the repository root, after crawl.write_site():
  python3 crawler/make_job_pages.py --out _site --site-url https://example.github.io/biotech-jobs/ \
      --name "Biotech & Genomics Jobs" --country US
"""
import argparse
import datetime
import hashlib
import html
import json
import os
import re
import shutil
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

US_STATES = {"AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA",
             "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
             "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC", "PR"}
ET = {"full": "FULL_TIME", "part": "PART_TIME", "contract": "CONTRACTOR", "intern": "INTERN"}



def good_date(d, today=None):
    """YYYY-MM-DD that is a real date; "2026-15-10" (day and month swapped) is turned around; otherwise ""."""
    import datetime as _dt
    d = (d or "")[:10]
    if not re.match(r"^\d{4}-\d\d-\d\d$", d):
        return ""
    for cand in (d, f"{d[:4]}-{d[8:10]}-{d[5:7]}"):
        try:
            return _dt.date.fromisoformat(cand).isoformat()
        except ValueError:
            pass
    return ""


def co_slug(name):
    return (re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "company")[:60] + "-" + \
        hashlib.sha1((name or "").encode()).hexdigest()[:4]


def job_id(url):
    return hashlib.sha1((url or "").encode()).hexdigest()[:12]


def _days_ago(d, n):
    try:
        return (datetime.date.fromisoformat(d[:10]) - datetime.timedelta(days=n)).isoformat()
    except ValueError:
        return ""


def nice_date(d):
    try:
        x = datetime.date.fromisoformat(d[:10])
        return f"{x:%B} {x.day}, {x.year}"
    except ValueError:
        return d


def poss(name):
    """"Acme's", "Siemens'" """
    return name + ("'" if name.endswith("s") else "'s")


def esc(s):
    return html.escape(str(s or ""), quote=True)


def address(loc, country):
    """schema.org PostalAddress from a free-text location ("Boston, MA", "Tel Aviv, Israel")."""
    first = re.split(r"\s*[;|/]\s*", loc or "")[0].strip()
    parts = [p.strip() for p in first.split(",") if p.strip()]
    a = {"@type": "PostalAddress", "addressCountry": country}
    city = parts[0] if parts else ""
    # "MA", "United States", "Remote", "Multiple locations" are not a town: leave the town out rather than guess
    if city and city.upper() not in US_STATES and not re.search(
            r"^(united states|usa?|israel|remote|anywhere|multiple|various|several|nationwide|hybrid|on-?site|"
            r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
            r"illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
            r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york state|"
            r"north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|"
            r"tennessee|texas|utah|vermont|virginia|west virginia|wisconsin|wyoming)\b", city, re.I):
        a["addressLocality"] = city
    if country == "US":
        for p in parts[1:]:
            if p.upper() in US_STATES:
                a["addressRegion"] = p.upper()
                break
    return a


def salary(j, country):
    """MonetaryAmount from the stated range ("$120K–$150K", "$45–$60 an hour"), or None."""
    pay = j.get("pay") or ""
    cur = {"$": "USD", "₪": "ILS", "€": "EUR", "£": "GBP"}.get(pay[:1])
    if not cur:
        return None
    nums = [float(n.replace(",", "")) * (1000 if k.lower() == "k" else 1000000 if k.lower() == "m" else 1)
            for n, k in re.findall(r"(\d+(?:[.,]\d+)*)\s*([KkMm]?)", pay)]
    if not nums:
        return None
    unit = "HOUR" if "hour" in pay else "DAY" if "day" in pay else "WEEK" if "week" in pay else \
        "MONTH" if "month" in pay else "YEAR"
    v = {"@type": "QuantitativeValue", "unitText": unit, "minValue": min(nums), "maxValue": max(nums)}
    return {"@type": "MonetaryAmount", "currency": cur, "value": v}


DEG = {"bs": "Bachelor's degree", "ms": "Master's degree", "phd": "PhD"}


def desc_html(text):
    """The saved description (plain text with line breaks; "• " starts a list item) as simple HTML."""
    out, items = [], []
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("•"):
            items.append(f"<li>{esc(line.lstrip('• ').strip())}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        out.append(f"<p>{esc(line)}</p>")
    if items:
        out.append("<ul>" + "".join(items) + "</ul>")
    return "".join(out)


def description(j, co, site_name, full=""):
    """The job's text: a short summary with the facts the site knows, then the employer's own description
    when the crawler could read it (or the topics its posting names when it couldn't)."""
    bits = [f"<p>{esc(co)} is hiring a <strong>{esc(j['title'])}</strong>"
            + (f" in {esc(j['location'])}" if j.get("location") else "") + ".</p>"]
    facts = []
    if j.get("department"):
        facts.append(f"Team: {esc(j['department'])}")
    if j.get("pay"):
        facts.append(f"Pay: {esc(j['pay'])}")
    if j.get("wp") in ("remote", "hybrid"):
        facts.append("Remote" if j["wp"] == "remote" else "Hybrid")
    if j.get("deg"):
        facts.append(f"Education asked for: {DEG.get(j['deg'], j['deg'])}" + (" or above" if j["deg"] != "phd" else ""))
    if j.get("yx") is not None:
        facts.append(f"Experience asked for: {j['yx']}+ years")
    if j.get("vs") == "yes":
        facts.append("Visa sponsorship: mentioned as available")
    elif j.get("vs") == "no":
        facts.append("Visa sponsorship: not offered")
    if j.get("clr"):
        facts.append("Security clearance required")
    if facts:
        bits.append("<ul>" + "".join(f"<li>{f}</li>" for f in facts) + "</ul>")
    if full:
        bits.append('<section class="jd"><h2>From the job posting</h2>' + desc_html(full) + "</section>")
    elif j.get("kw"):
        bits.append(f"<p>The full posting mentions: {esc(', '.join(j['kw'].split()))}.</p>")
    bits.append(f"<p>{'Apply' if full else 'Read the full description and apply'} on {esc(poss(co))} own job site. "
                f"{esc(site_name)} lists jobs read straight from employers' job boards every day.</p>")
    return "".join(bits)


CSS = """:root{--ink:#1d1630;--mut:#5f5873;--line:#e4e0ee;--hem:#4a2d82;--paper:#fff;--bg:#f6f4fa}
@media (prefers-color-scheme:dark){:root{--ink:#eeeaf7;--mut:#aaa3bf;--line:#353048;--hem:#b9a2f0;--paper:#1c1828;--bg:#141120}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:720px;margin:0 auto;padding:28px 20px 60px}
a{color:var(--hem)} .back{font-size:14px}
.card{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:22px 24px;margin-top:14px}
h1{font-size:26px;line-height:1.25;margin:0 0 6px} .co{color:var(--mut);margin:0 0 14px}
.apply{display:inline-block;background:var(--hem);color:#fff;text-decoration:none;font-weight:600;padding:11px 18px;border-radius:9px;margin:10px 0 4px}
@media (prefers-color-scheme:dark){.apply{color:#141120}}
.more{margin-top:22px} .more li,.card li{margin:4px 0} small{color:var(--mut)}
.cols{columns:2 240px;padding-left:1.1em}
.jd{border-top:1px solid var(--line);margin-top:16px;padding-top:4px}.jd h2{font-size:17px;margin:12px 0 6px}
.jd p{margin:.45em 0}.jd ul{margin:.3em 0 .6em;padding-left:1.2em}
"""


PAGE = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="google-adsense-account" content="ca-pub-8320655952951692"><script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8320655952951692" crossorigin="anonymous"></script><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_tag}</title>
<meta name="description" content="{meta}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website"><meta property="og:title" content="{title_tag}"><meta property="og:description" content="{meta}">
<meta name="twitter:card" content="summary">
<script type="application/ld+json">{ld}</script>
<link rel="stylesheet" href="job.css"></head>
<body><main>
<a class="back" href="{home}">← All jobs on {site_name}</a>
<article class="card">
<h1>{title}</h1>
<p class="co">{co}{loc_line}</p>
{desc}
<a class="apply" href="{apply}" rel="nofollow noopener">Apply on {cop} site</a><br>
<small>Seen on {cop} job board on {seen}.</small>
</article>
{more}
</main></body></html>
"""


US_NAMES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
            "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
            "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
            "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
            "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
            "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
            "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
            "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
            "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
            "WI": "Wisconsin", "WY": "Wyoming", "DC": "Washington, DC", "PR": "Puerto Rico"}
LAND_MIN = int(os.environ.get("LANDING_MIN_JOBS") or "5")


def _slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def _fields_from(path):
    """The [name, pattern] job fields written into index.html (the main page's default list)."""
    try:
        src = open(path, encoding="utf-8").read()
        m = re.search(r"const FIELDS=\(PAGE\.fields\|\|(\[\[.*?\]\])\)", src, re.S)
        return [(n, re.compile(r, re.I)) for n, r in json.loads(m.group(1))] if m else []
    except Exception:
        return []


def _places(j, country):
    """US: the states a job is in. Elsewhere: its city (the first part of the location)."""
    loc = j.get("location") or ""
    if country == "US":
        st = set(re.findall(r"(?:,|\s|-)\s*([A-Z]{2})(?=\b|$)", loc)) & set(US_NAMES)
        for code, name in US_NAMES.items():
            if name in loc:
                st.add(code)
        return [(c, US_NAMES[c]) for c in sorted(st)]
    first = re.split(r"[,;|/(]", loc)[0].strip()
    return [(first, first)] if first and not re.search(r"remote|israel$|hybrid", first, re.I) else []


def landing_pages(a, site, base, lang, urls):
    fields = _fields_from(a.fields_from) if a.fields_from else []
    noun = a.noun or a.name.split(" Jobs")[0]
    groups = {}   # (field index or None, place code or None) -> [(company, job)]
    for co, c in site.get("companies", {}).items():
        for x in c.get("jobs", []):
            if not x.get("title") or x.get("source") == "aggregator":
                continue
            x = dict(x, url=(c.get("u") or "") + x.get("url", ""))
            if fields:
                fl = [i for i, (_, rx) in enumerate(fields) if rx.search(x["title"] + " " + (x.get("department") or ""))]
            else:
                cat = x.get("category") or ""
                fl = [cat] if cat and cat != "Other" else []
            pl = _places(x, a.country)
            for f_ in fl:
                groups.setdefault((f_, None), []).append((co, x))
                for code, _ in pl:
                    groups.setdefault((f_, code), []).append((co, x))
            for code, _ in pl:
                groups.setdefault((None, code), []).append((co, x))
    place_name = dict(US_NAMES) if a.country == "US" else {}
    os.makedirs(os.path.join(a.out, "find"), exist_ok=True)
    shutil.copy(os.path.join(a.out, "jobs", "job.css"), os.path.join(a.out, "find", "job.css"))

    def fname(f_):
        return fields[f_][0] if fields and isinstance(f_, int) else str(f_)

    def page_slug(f_, pl):
        return _slug((fname(f_) + " jobs" if f_ is not None else noun + " jobs") + (f" in {place_name.get(pl, pl)}" if pl else ""))
    made = []
    for (f_, pl), items in groups.items():
        if len(items) < LAND_MIN:
            continue
        where = place_name.get(pl, pl) if pl else ""
        title = (f"{fname(f_)} jobs" if f_ is not None else f"{noun} jobs") + (f" in {where}" if where else "")
        items.sort(key=lambda t: t[1].get("posted") or t[1].get("first_seen") or "", reverse=True)
        cos = {}
        for co, _ in items:
            cos[co] = cos.get(co, 0) + 1
        top = sorted(cos.items(), key=lambda t: -t[1])[:8]
        pays = sorted(x.get("payn") for _, x in items if x.get("payn"))
        pay_line = (f" Where pay is stated, the middle of the range is typically about ${pays[len(pays) // 2] / 1000:.0f}K a year."
                    if len(pays) >= 5 and a.country == "US" else "")
        hashp = []
        if fields and isinstance(f_, int):
            hashp.append(f"field={f_}")
        if pl and a.country == "US":
            hashp.append(f"state={pl}")
        search = base + ("#" + "&".join(hashp) if hashp else "")
        rows = "".join(f'<li><a href="../jobs/{job_id(x["url"])}.html">{esc(x["title"])}</a> <small>{esc(co)}'
                       + (f" · {esc(x.get('location', ''))}" if x.get("location") else "")
                       + (f" · {esc(x['pay'])}" if x.get("pay") else "") + "</small></li>" for co, x in items[:100])
        related = []
        if f_ is not None and pl:
            related.append((page_slug(f_, None), f"All {fname(f_)} jobs"))
            related.append((page_slug(None, pl), f"All {noun} jobs in {where}"))
        rel = "".join(f'<li><a href="{s_}.html">{esc(t_)}</a></li>' for s_, t_ in related)
        slug = page_slug(f_, pl)
        intro = (f"{len(items):,} open {esc(title[0].lower() + title[1:] if not title[:2].isupper() else title)}, read from the employers' "
                 f"own job boards and updated every day. Most jobs here are at "
                 + ", ".join(f'<a href="../companies/{co_slug(n_)}.html">{esc(n_)}</a>' for n_, _ in top[:5]) + "." + pay_line)
        page = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="google-adsense-account" content="ca-pub-8320655952951692"><script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8320655952951692" crossorigin="anonymous"></script>'
                f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)} — {len(items):,} open | {esc(a.name)}</title>'
                f'<meta name="description" content="{esc(f"{len(items):,} open {title.lower()}, straight from employers’ job boards and updated daily.")}">'
                f'<link rel="canonical" href="{esc(base)}find/{slug}.html"><link rel="stylesheet" href="job.css"></head><body><main>'
                f'<a class="back" href="{esc(base)}">← All jobs on {esc(a.name)}</a><article class="card"><h1>{esc(title)}</h1>'
                f'<p>{intro}</p><p><a class="apply" href="{esc(search)}">Search and filter these jobs</a></p>'
                f'<ul>{rows}</ul>' + (f"<p><small>Showing the newest 100.</small></p>" if len(items) > 100 else "")
                + (f'<section class="more"><h2>Related</h2><ul>{rel}</ul></section>' if rel else "")
                + '</article></main></body></html>')
        with open(os.path.join(a.out, "find", f"{slug}.html"), "w", encoding="utf-8") as fh:
            fh.write(page)
        urls.append((f"{base}find/{slug}.html", site.get("generated", "")))
        made.append((title, slug, len(items), f_ is None, pl is None))
    made.sort(key=lambda t: (not t[4], not t[3], t[0]))
    lis = "".join(f'<li><a href="{s_}.html">{esc(t_)}</a> <small>{k_:,}</small></li>' for t_, s_, k_, _, _ in made)
    with open(os.path.join(a.out, "find", "index.html"), "w", encoding="utf-8") as fh:
        fh.write(f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="google-adsense-account" content="ca-pub-8320655952951692"><script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8320655952951692" crossorigin="anonymous"></script><meta name="viewport" content="width=device-width,initial-scale=1">'
                 f'<title>Browse jobs by field and place — {esc(a.name)}</title><link rel="canonical" href="{esc(base)}find/">'
                 f'<link rel="stylesheet" href="job.css"></head><body><main><a class="back" href="{esc(base)}">← All jobs on {esc(a.name)}</a>'
                 f'<article class="card"><h1>Browse jobs by field and place</h1><ul class="cols">{lis}</ul></article></main></body></html>')
    urls.append((f"{base}find/", site.get("generated", "")))
    return len(made)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="the publish folder (_site)")
    ap.add_argument("--site-url", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--country", default="US")
    ap.add_argument("--data", default="site.json", help="the site file in data/ to make pages for")
    ap.add_argument("--pages", default="", help="other list pages for the sitemap, e.g. startups/,all/")
    ap.add_argument("--fields-from", default="", help="index.html whose job fields the landing pages use (US)")
    ap.add_argument("--noun", default="", help='what the jobs are, for landing-page titles ("Biotech")')
    a = ap.parse_args()
    base = a.site_url.rstrip("/") + "/"
    site = json.load(open(os.path.join(DATA, a.data)))
    kw_path = os.path.join(DATA, a.data.replace("site", "kw", 1))
    kw = json.load(open(kw_path)).get("kw", {}) if os.path.exists(kw_path) else {}
    meta = {m["name"]: m for m in site.get("meta", [])}
    dpath = os.path.join(DATA, "desc.json.gz")
    descs = {}
    if os.path.exists(dpath):
        import gzip
        try:
            descs = json.load(gzip.open(dpath, "rt", encoding="utf-8"))
        except Exception as e:
            print(f"descriptions not read: {e}")
    os.makedirs(os.path.join(a.out, "jobs"), exist_ok=True)
    with open(os.path.join(a.out, "jobs", "job.css"), "w", encoding="utf-8") as f:
        f.write(CSS)   # one shared style sheet keeps each page small
    urls, n = [(base, site.get("generated", ""))] + [(base + p.strip("/") + "/", site.get("generated", ""))
                                                    for p in a.pages.split(",") if p.strip()], 0
    lang = "en"
    for co, c in site.get("companies", {}).items():
        words = kw.get(co, [])
        jobs = c.get("jobs", [])
        for i, j in enumerate(jobs):
            if c.get("u"):
                j = dict(j, url=c["u"] + j.get("url", ""))
            if not j.get("title") or not j.get("url") or j.get("source") == "aggregator":
                continue   # only jobs read from the employer's own board
            if i < len(words) and words[i]:
                j = dict(j, kw=words[i])
            jid = job_id(j["url"])
            page_url = f"{base}jobs/{jid}.html"
            posted = good_date(j.get("posted")) or good_date(j.get("first_seen")) or good_date(site.get("generated", ""))
            ld = {"@context": "https://schema.org/", "@type": "JobPosting", "title": j["title"],
                  "description": description(j, co, a.name, descs.get(j["url"], "")), "datePosted": posted,
                  "hiringOrganization": {"@type": "Organization", "name": co,
                                         **({"sameAs": meta[co]["careers"]} if meta.get(co, {}).get("careers") else {})},
                  "directApply": False, "url": page_url, "identifier": {"@type": "PropertyValue", "name": co, "value": jid}}
            if j.get("wp") == "remote":
                ld["jobLocationType"] = "TELECOMMUTE"  # remote jobs need no town
                ld["applicantLocationRequirements"] = {"@type": "Country", "name": a.country}
            if j.get("location") and j.get("wp") != "remote":
                ld["jobLocation"] = {"@type": "Place", "address": address(j["location"], a.country)}
            elif j.get("wp") != "remote":
                ld["jobLocation"] = {"@type": "Place", "address": {"@type": "PostalAddress", "addressCountry": a.country}}
            if ET.get(j.get("et") or "full"):
                ld["employmentType"] = ET[j.get("et") or "full"]
            sal = salary(j, a.country)
            if sal:
                ld["baseSalary"] = sal
            others = [x for x in jobs if x is not jobs[i] and x.get("title") and x.get("source") != "aggregator"][:6]
            more = ""
            if others:
                links = "".join(
                    f'<li><a href="{job_id((c.get("u") or "") + x.get("url", ""))}.html">{esc(x["title"])}</a>'
                    + (f' <small>{esc(x.get("location", ""))}</small>' if x.get("location") else "") + "</li>"
                    for x in others)
                more = (f'<section class="more"><h2>More jobs at {esc(co)}</h2><ul>{links}</ul>'
                        f'<p><a href="../companies/{co_slug(co)}.html">All {len(jobs)} jobs at {esc(co)}</a></p></section>')
            title_tag = f"{j['title']} at {co}" + (f" — {j['location']}" if j.get("location") else "")
            out = PAGE.format(
                lang=lang, title_tag=esc(title_tag[:110]), url=esc(page_url), home=esc(base), site_name=esc(a.name),
                meta=esc(f"{j['title']} at {co}" + (f" in {j['location']}" if j.get("location") else "")
                         + (f". Pay: {j['pay']}" if j.get("pay") else "") + ". Apply on the employer's own site."),
                # Google's job listings need a town; without one the page is marked up as a plain page instead
                ld=json.dumps(ld if (j.get("wp") == "remote" or ld.get("jobLocation", {}).get("address", {}).get("addressLocality"))
                              else {"@context": "https://schema.org/", "@type": "WebPage", "name": j["title"], "url": page_url},
                              ensure_ascii=False).replace("</", "<\\/"),
                title=esc(j["title"]), co=esc(co), cop=esc(poss(co)), loc_line=f" · {esc(j['location'])}" if j.get("location") else "",
                desc=ld["description"], apply=esc(j["url"]), seen=esc(nice_date(site.get("generated", ""))), more=more)
            with open(os.path.join(a.out, "jobs", f"{jid}.html"), "w", encoding="utf-8") as f:
                f.write(out)
            urls.append((page_url, good_date(j.get("first_seen")) or posted))
            n += 1
    # one page per company: its open jobs, careers link and hiring pace; and an A–Z list of companies
    os.makedirs(os.path.join(a.out, "companies"), exist_ok=True)
    shutil.copy(os.path.join(a.out, "jobs", "job.css"), os.path.join(a.out, "companies", "job.css"))
    cos = []
    for co, c in site.get("companies", {}).items():
        jobs = [dict(x, url=(c.get("u") or "") + x.get("url", "")) for x in c.get("jobs", [])
                if x.get("title") and x.get("source") != "aggregator"]
        if not jobs:
            continue
        jobs.sort(key=lambda x: x.get("posted") or x.get("first_seen") or "", reverse=True)
        m = meta.get(co, {})
        since = _days_ago(site.get("generated", ""), 14)
        # (not counted while the site itself is under two weeks old: every job would look new)
        recent = 0 if (site.get("first_run") or "") >= since else \
            sum(1 for x in jobs if (x.get("first_seen") or "") >= since)
        slug = co_slug(co)
        cos.append((co, slug, len(jobs)))
        rows = "".join(
            f'<li><a href="../jobs/{job_id(x["url"])}.html">{esc(x["title"])}</a>'
            + (f' <small>{esc(x.get("location", ""))}' + (f" · {esc(x['pay'])}" if x.get("pay") else "") + "</small>"
               if x.get("location") or x.get("pay") else "") + "</li>" for x in jobs[:300])
        facts = [f"{len(jobs)} open job{'s' if len(jobs) != 1 else ''}"]
        if recent:
            facts.append(f"{recent} new in the last two weeks")
        if m.get("yc"):
            facts.append(f"Y Combinator {esc(m['yc'])}")
        careers = m.get("careers") or ""
        body = (f'<a class="back" href="{esc(base)}">← All jobs on {esc(a.name)}</a>'
                f'<article class="card"><h1>Jobs at {esc(co)}</h1><p class="co">{" · ".join(facts)}</p>'
                + (f'<p><a href="{esc(careers)}" rel="nofollow noopener">{esc(poss(co))} careers site</a></p>' if careers else "")
                + f'<ul>{rows}</ul>'
                + (f"<p><small>Showing the newest 300.</small></p>" if len(jobs) > 300 else "")
                + f'<p><a href="{esc(base)}#q={urllib.parse.quote(co)}&in=co">Search and filter {esc(poss(co))} jobs</a></p></article>')
        title_tag = f"Jobs at {co} — {len(jobs)} open"
        page = (f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="google-adsense-account" content="ca-pub-8320655952951692"><script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8320655952951692" crossorigin="anonymous"></script>'
                f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title_tag)}</title>'
                f'<meta name="description" content="{esc(f"{len(jobs)} open jobs at {co}, read from its own job board.")}">'
                f'<link rel="canonical" href="{esc(base)}companies/{slug}.html"><link rel="stylesheet" href="job.css">'
                f'</head><body><main>{body}</main></body></html>')
        with open(os.path.join(a.out, "companies", f"{slug}.html"), "w", encoding="utf-8") as f:
            f.write(page)
        urls.append((f"{base}companies/{slug}.html", site.get("generated", "")))
    cos.sort(key=lambda x: x[0].lower())
    items = "".join(f'<li><a href="{s_}.html">{esc(n_)}</a> <small>{k_}</small></li>' for n_, s_, k_ in cos)
    with open(os.path.join(a.out, "companies", "index.html"), "w", encoding="utf-8") as f:
        f.write(f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="google-adsense-account" content="ca-pub-8320655952951692"><script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8320655952951692" crossorigin="anonymous"></script>'
                f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>Companies hiring — {esc(a.name)}</title>'
                f'<link rel="canonical" href="{esc(base)}companies/"><link rel="stylesheet" href="job.css"></head><body><main>'
                f'<a class="back" href="{esc(base)}">← All jobs on {esc(a.name)}</a><article class="card"><h1>Companies hiring</h1>'
                f'<p class="co">{len(cos):,} companies with open jobs</p><ul class="cols">{items}</ul></article></main></body></html>')
    urls.append((f"{base}companies/", site.get("generated", "")))
    print(f"company pages: {len(cos):,}")

    # landing pages: "<field> jobs", "<noun> jobs in <place>", "<field> jobs in <place>"
    n_land = landing_pages(a, site, base, lang, urls)
    print(f"landing pages: {n_land}")

    # sitemap(s): at most 50,000 addresses each
    chunks = [urls[i:i + 50000] for i in range(0, len(urls), 50000)] or [[]]
    names = []
    for k, ch in enumerate(chunks):
        name = "sitemap.xml" if len(chunks) == 1 else f"sitemap-{k + 1}.xml"
        names.append(name)
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
            for u, d in ch:
                d = good_date(d)   # a date Google can't read invalidates the entry
                f.write(f"<url><loc>{esc(u)}</loc>" + (f"<lastmod>{esc(d)}</lastmod>" if d else "") + "</url>\n")
            f.write("</urlset>\n")
    if len(chunks) > 1:
        with open(os.path.join(a.out, "sitemap.xml"), "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n')
            for name in names:
                f.write(f"<sitemap><loc>{esc(base + name)}</loc></sitemap>\n")
            f.write("</sitemapindex>\n")
    with open(os.path.join(a.out, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {base}sitemap.xml\n")
    print(f"job pages: {n:,} written, sitemap with {len(urls):,} addresses")


if __name__ == "__main__":
    main()
