"""A small search index built from full job descriptions.

The crawler reads each job's description where the job board's feed includes it (Greenhouse, Lever,
Ashby, Gem, Recruitee, Comeet). Descriptions are far too big to publish, so for each job this keeps the
~25 words that best set it apart from other jobs: the techniques, tools, diseases and products the
description mentions ("crispr", "nextflow", "lc-ms", "oncology"). Words that appear in a large share
of all descriptions (benefits, equal-opportunity text, "team", "experience") are left out
automatically, so no hand-made list of boilerplate is needed.

The words are saved with each job in jobs.json ("kw") and published in a separate file
(data/kw.json, data/kw-startups.json …) that the page downloads only when someone searches.
"""
import gzip
import html as _html
import json
import math
import os
import re
from collections import Counter

MAX_WORDS = int(os.environ.get("KW_MAX_WORDS") or "25")
COMMON_SHARE = 0.12        # a word in more than this share of descriptions is boilerplate here

STOP = set("""
a about above across after again against all almost also although always am among an and any are around as at
be because been before being below between both but by can cannot could did do does doing done down during each
either else etc even ever every few for from further had has have having he her here hers him his how however i if
in into is it its itself just least less like may me might more most much must my neither no nor not now of off
often on once one only or other others our ours out over own per please rather same shall she should since so some
such than that the their theirs them then there these they this those though through thus to too under until up upon
us very via was we well were what whatever when where whether which while who whom whose why will with within without
would yet you your yours yourself
able ability abilities across additional applicable applicant applicants apply applying approximately area areas
based benefit benefits best candidate candidates career careers company company's competitive consider considered
current day days description desired duties eg e.g employee employees employer employment ensure environment equal
etc excellent experience experiences fast job jobs including include includes ie i.e key knowledge level location
looking make making many matter new number offer offered opportunity opportunities paced part people per plus position
positions preferred provide provided providing qualification qualifications related required requirement requirements
responsibilities responsibility responsible role roles salary skill skills strong support team teams time title
using work working world year years
""".split())


def text_of(*parts):
    """Plain text from description parts that may be HTML (escaped once or twice) or lists of strings."""
    out = []
    for p in parts:
        if not p:
            continue
        if isinstance(p, (list, tuple)):
            out.append(text_of(*p))
            continue
        if isinstance(p, dict):
            out.append(text_of(*p.values()))
            continue
        if not isinstance(p, str):
            continue
        t = _html.unescape(_html.unescape(p))
        t = re.sub(r"(?i)<li[^>]*>", "\n• ", t)
        t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|ul|ol|h[1-6]|tr)>", "\n", t)
        out.append(re.sub(r"<[^>]+>", " ", t))
    t = "\n".join(out)
    t = re.sub(r"[ \t\r\f\v\u00a0]+", " ", t)
    t = re.sub(r" *\n[ \n]*", "\n", t)
    return t.strip()[:20000]


# ---- what a description asks for: visa sponsorship, security clearance, degree, years of experience ----
_NO_VISA = re.compile(
    r"(?:not|unable to|cannot|can't|won't|will not|does not|do not|no)\s+(?:\w+\s+){0,4}?(?:provide\s+|offer\s+)?"
    r"(?:visa\s+|immigration\s+|employment\s+|work\s+)?sponsor|without (?:the )?(?:need for |current or future )?"
    r"(?:visa |employer |immigration )?sponsorship|sponsorship (?:is )?not (?:available|provided|offered)|"
    r"no (?:visa |immigration )?sponsorship", re.I)
_YES_VISA = re.compile(
    r"(?:visa|h-?1b|immigration) sponsorship (?:is |may be |will be )?(?:available|provided|offered|possible)|"
    r"(?:will|can|able to|happy to) (?:\w+ ){0,2}sponsor (?:visas?|h-?1b|work)|sponsorship (?:is )?available", re.I)
_CLEARANCE = re.compile(r"\b(?:security clearance|secret clearance|top secret|ts/sci|ts-sci|dod clearance|"
                        r"active clearance|clearance required|public trust clearance|סיווג ביטחוני)", re.I)
_DEGREES = [("phd", re.compile(r"\bph\.?\s?d\b|\bdoctoral degree|\bdoctorate|\bpharm\.?d\b|\bm\.?d\.?(?:/| or )ph", re.I)),
            ("ms", re.compile(r"\bmaster'?s|\bm\.s\.|\bm\.sc|\bmsc\b|\bms degree|\bms in\b|\bmba\b", re.I)),
            ("bs", re.compile(r"\bbachelor'?s|\bb\.s\.|\bb\.sc|\bbsc\b|\bbs degree|\bbs in\b|\bb\.a\.|\bba/bs|\bbs/ba|"
                              r"\bundergraduate degree|4-year degree|four-year degree", re.I))]
# bare upper-case abbreviations ("BS with 5 years", "MS or PhD"), matched case-sensitively
_DEGREE_ABBR = {"phd": re.compile(r"\bPhD\b|\bPHD\b"),
                "ms": re.compile(r"\b(?:MS|M\.S|MSc|MA)\b(?!\s*(?:Office|Excel|Word|Teams|SQL|Project|Access|Azure|Dynamics))"),
                "bs": re.compile(r"\b(?:BS|BA|B\.S|B\.A|BSc)\b")}
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*years?'?\s*(?:of\s+)?"
                    r"(?:[\w/&,-]+\s+){0,5}?(?:experience|exp\b)", re.I)


def requirements(text):
    """{"vs": "yes"/"no", "clr": 1, "deg": "bs"/"ms"/"phd", "yx": years} as far as the text says."""
    out = {}
    if _NO_VISA.search(text):
        out["vs"] = "no"
    elif _YES_VISA.search(text):
        out["vs"] = "yes"
    if _CLEARANCE.search(text):
        out["clr"] = 1
    # the lowest degree the posting accepts ("BS with 5 years, or MS with 3 years, or PhD" -> bs)
    found = [d for d, rx in _DEGREES if rx.search(text) or _DEGREE_ABBR[d].search(text)]
    if found:
        out["deg"] = found[-1]
    ys = [int(m.group(1)) for m in _YEARS.finditer(text) if int(m.group(1)) <= 25]
    if ys:
        out["yx"] = min(ys)
    return out


DESC_MAX = int(os.environ.get("DESC_MAX_CHARS") or "6000")
DESCS = {}     # url -> description text read this run (saved to data/desc*.json.gz for the job pages)


_WORD = re.compile(r"[a-z][a-z0-9+#]*(?:[-.][a-z0-9+#]+)*")


def _words(text):
    for w in _WORD.findall(text.lower()):
        w = w.strip(".-")
        if len(w) >= 3 and w not in STOP and not w.isdigit():
            yield w


def build(companies):
    """Give each job with a description ("_d") its "kw" words; drop the descriptions. Jobs without a
    description this run keep the words they had before."""
    docs = []
    for c in companies.values():
        for j in c.get("jobs", []):
            d = j.pop("_d", None)
            if d:
                docs.append((j, Counter(_words(d))))
                for k in ("vs", "clr", "deg", "yx"):
                    j.pop(k, None)
                j.update(requirements(d))
                if j.get("url"):
                    DESCS[j["url"]] = d[:DESC_MAX]
    if not docs:
        return 0
    df = Counter()
    for _, tf in docs:
        df.update(tf.keys())
    n = len(docs)
    common = {w for w, k in df.items() if k > max(30, COMMON_SHARE * n)}
    for j, tf in docs:
        title = set(_words(j.get("title", "") + " " + (j.get("department") or "")))
        scored = []
        for w, k in tf.items():
            if w in common or w in title:
                continue
            scored.append(((1 + math.log(k)) * math.log(n / df[w]), w))
        scored.sort(reverse=True)
        kw = " ".join(w for _, w in scored[:MAX_WORDS])
        if kw:
            j["kw"] = kw
        else:
            j.pop("kw", None)
    print(f"search words taken from {n:,} job descriptions ({len(common)} common words left out)")
    return n


def save_descriptions(path, companies):
    """data/desc*.json.gz: {url: description} for every job still listed. Descriptions read this run replace
    older ones; jobs whose board couldn't be read keep what was saved before. Kept off the main branch."""
    old = {}
    if os.path.exists(path):
        try:
            old = json.load(gzip.open(path, "rt", encoding="utf-8"))
        except Exception:
            old = {}
    keep = {}
    for c in companies.values():
        for j in c.get("jobs", []):
            u = j.get("url")
            if u and not j.get("old") and (u in DESCS or u in old):
                keep[u] = DESCS.get(u) or old[u]
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(keep, f, separators=(",", ":"), ensure_ascii=False)
    return len(keep)


def strip(jobs):
    """The jobs without their search words (they're published separately)."""
    return [{k: v for k, v in j.items() if k != "kw"} if "kw" in j else j for j in jobs]


def write(path, companies, generated):
    """data/kw*.json: {company: [words of job 1, words of job 2, …]} in the same order as the site file,
    for the page to load when someone searches."""
    out = {}
    for name, c in companies.items():
        ws = [j.get("kw", "") for j in c["jobs"]]
        if any(ws):
            out[name] = ws
    json.dump({"generated": generated, "kw": out}, open(path, "w"), separators=(",", ":"), ensure_ascii=False)
    return len(out)
