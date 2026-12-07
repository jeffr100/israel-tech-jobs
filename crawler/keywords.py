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
        out.append(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", " ".join(out)).strip()[:20000]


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
