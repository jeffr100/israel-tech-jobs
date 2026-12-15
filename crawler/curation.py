"""Clean-up applied to the jobs before they are put on the website (from the December 2026 site audit).

  * employers: one curated table (data/employers.json) says, for any employer that needs it, the name to
    show, and whether it is included, excluded, or included for life-science roles only (big tech
    companies). Employers that look wrong but have no decision yet go to a review list
    (data/employer-review.json); data/employer-directory.json lists every employer with its status.
  * duplicates: the same job title at the same place, posted more than once by one employer, is shown once
    with the number of openings ("n"). A copy found on a job aggregator is dropped when the employer's own
    board has the job.
  * spelling: a few misspellings that employers' boards carry, and "Oregon- Coos Bay" spacing.
  * fields: a job's field is worked out from its title, department and description words, so software,
    IT and business jobs no longer land in "Bioinformatics".
"""
import json
import os
import re

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

# ---------------------------------------------------------------- spelling
# misspellings found in employers' postings (checked by hand against every list, December 2026)
_FIX = {
"accont": "account",
"accouting": "accounting",
"acquisiton": "acquisition",
"acquistion": "acquisition",
"administrtive": "administrative",
"adminstrative": "administrative",
"adminstrator": "administrator",
"adovcate": "advocate",
"advsior": "advisor",
"affiars": "affairs",
"aministrative": "administrative",
"analsyt": "analyst",
"analyist": "analyst",
"anethesiologist": "anesthesiologist",
"anlyst": "analyst",
"aplication": "application",
"aquisition": "acquisition",
"arizonia": "arizona",
"assisant": "assistant",
"assitant": "assistant",
"associcate": "associate",
"assoicate": "associate",
"asssociate": "associate",
"autonumous": "autonomous",
"aviaiton": "aviation",
"bakerfield": "bakersfield",
"behvior": "behavior",
"bernadino": "bernardino",
"bookeeper": "bookkeeper",
"buisness": "business",
"cambpell": "campbell",
"celveland": "cleveland",
"certifed": "certified",
"charolotte": "charlotte",
"cincinatti": "cincinnati",
"civilan": "civilian",
"clincial": "clinical",
"clinicial": "clinical",
"colroado": "colorado",
"commercian": "commercial",
"commerical": "commercial",
"commisioning": "commissioning",
"communicantion": "communication",
"conceirge": "concierge",
"construcion": "construction",
"constructon": "construction",
"consulant": "consultant",
"coodinator": "coordinator",
"cooordinator": "coordinator",
"coordiantor": "coordinator",
"cooridnator": "coordinator",
"cordinator": "coordinator",
"critcal": "critical",
"deleware": "delaware",
"delivey": "delivery",
"detriot": "detroit",
"deveopment": "development",
"devlopment": "development",
"diagnotic": "diagnostic",
"digitial": "digital",
"divison": "division",
"divsion": "division",
"dowtown": "downtown",
"elecrician": "electrician",
"electrican": "electrician",
"electricial": "electrical",
"engineeer": "engineer",
"engineeering": "engineering",
"enginering": "engineering",
"enginner": "engineer",
"enterpise": "enterprise",
"enviornmental": "environmental",
"evalulation": "evaluation",
"evalutaion": "evaluation",
"exectuive": "executive",
"executiv": "executive",
"exeprienced": "experienced",
"experise": "expertise",
"fabriciation": "fabrication",
"facilites": "facilities",
"fayettville": "fayetteville",
"fiels": "field",
"finess": "fitness",
"finnancial": "financial",
"franciscon": "francisco",
"franciso": "francisco",
"francsico": "francisco",
"fredricksburg": "fredericksburg",
"freemont": "fremont",
"frenso": "fresno",
"fullfillment": "fulfillment",
"functionl": "functional",
"futute": "future",
"gainsville": "gainesville",
"gastoroenterology": "gastroenterology",
"gerogia": "georgia",
"gradudate": "graduate",
"groundkeeper": "groundskeeper",
"gynecolgy": "gynecology",
"hartfoed": "hartford",
"hopsital": "hospital",
"houskeeper": "housekeeper",
"houskeeping": "housekeeping",
"houton": "houston",
"hunstville": "huntsville",
"hybrd": "hybrid",
"hyrbrid": "hybrid",
"illionis": "illinois",
"indianpolis": "indianapolis",
"integraton": "integration",
"intergration": "integration",
"inttern": "intern",
"jacosonville": "jacksonville",
"joilet": "joliet",
"laboatory": "laboratory",
"laboratoy": "laboratory",
"labratory": "laboratory",
"liaisone": "liaison",
"liasion": "liaison",
"liason": "liaison",
"lifestayle": "lifestyle",
"lllinois": "illinois",
"louisana": "louisiana",
"louisian": "louisiana",
"lousiana": "louisiana",
"maintanence": "maintenance",
"maintenence": "maintenance",
"maitenance": "maintenance",
"makreting": "marketing",
"managment": "management",
"mangement": "management",
"manhattann": "manhattan",
"manhatten": "manhattan",
"markeing": "marketing",
"markeitng": "marketing",
"massachsetts": "massachusetts",
"massachusets": "massachusetts",
"massachusettes": "massachusetts",
"massachussetts": "massachusetts",
"mechancial": "mechanical",
"mechnical": "mechanical",
"memiorial": "memorial",
"merchandsier": "merchandiser",
"minnestoa": "minnesota",
"mutiple": "multiple",
"neurolgist": "neurologist",
"observabilty": "observability",
"oncololgy": "oncology",
"openning": "opening",
"operatons": "operations",
"ophthalomology": "ophthalmology",
"opportunites": "opportunities",
"opportunitites": "opportunities",
"opportunitiy": "opportunity",
"opportuntiy": "opportunity",
"opthalmology": "ophthalmology",
"oringinator": "originator",
"patholgist": "pathologist",
"paylaod": "payload",
"pennsyvania": "pennsylvania",
"pheonix": "phoenix",
"philadephia": "philadelphia",
"photgrapher": "photographer",
"physican": "physician",
"pittsbugh": "pittsburgh",
"pogram": "program",
"pracitioner": "practitioner",
"prarie": "prairie",
"preperation": "preparation",
"principial": "principal",
"proccessor": "processor",
"progam": "program",
"pyschologist": "psychologist",
"quaity": "quality",
"quanitity": "quantity",
"realtions": "relations",
"recievable": "receivable",
"recieving": "receiving",
"registerd": "registered",
"regsitered": "registered",
"relability": "reliability",
"relaease": "release",
"releif": "relief",
"reliablity": "reliability",
"reliaiblity": "reliability",
"remore": "remote",
"remte": "remote",
"reponse": "response",
"represemtative": "representative",
"represenative": "representative",
"representitive": "representative",
"represetative": "representative",
"rlationship": "relationship",
"robisnon": "robinson",
"santiation": "sanitation",
"satelites": "satellites",
"savannag": "savannah",
"scientst": "scientist",
"scottdale": "scottsdale",
"seasonanl": "seasonal",
"seatle": "seattle",
"semicondcutor": "semiconductor",
"sepcialist": "specialist",
"sesonal": "seasonal",
"sevices": "services",
"shedule": "schedule",
"shfit": "shift",
"shiift": "shift",
"shpport": "support",
"sofware": "software",
"solutuions": "solutions",
"specalist": "specialist",
"specilaist": "specialist",
"specilist": "specialist",
"speicalist": "specialist",
"succes": "success",
"superintedent": "superintendent",
"superintednent": "superintendent",
"superintendant": "superintendent",
"suplier": "supplier",
"suppor": "support",
"suppport": "support",
"surviellance": "surveillance",
"sustainablity": "sustainability",
"suucess": "success",
"techician": "technician",
"techincal": "technical",
"techncian": "technician",
"technican": "technician",
"technicial": "technical",
"technitian": "technician",
"techology": "technology",
"tecnician": "technician",
"tennesee": "tennessee",
"terapy": "therapy",
"therapis": "therapist",
"transporation": "transportation",
"verifiction": "verification",
"verterinary": "veterinary",
"virgina": "virginia",
"washinton": "washington",
"yesrs": "years"
}
_FIX_RX = re.compile(r"\b(" + "|".join(sorted(_FIX, key=len, reverse=True)) + r")\b", re.I)
_TYPOS = [(re.compile(r"\bPittsburg, PA\b"), "Pittsburgh, PA")]


def _keep_case(old, new):
    if old.isupper() and len(old) > 1:
        return new.upper()
    return new[0].upper() + new[1:] if old[:1].isupper() else new


def tidy(s):
    """Fix known misspellings and odd spacing in a title or location."""
    if not s or not isinstance(s, str):
        return s
    s = _FIX_RX.sub(lambda m: _keep_case(m.group(0), _FIX[m.group(0).lower()]), s)
    for rx, good in _TYPOS:
        s = rx.sub(lambda m: _keep_case(m.group(0), good), s)
    s = re.sub(r"(\w)- (?=\w)", r"\1 - ", s)      # "Oregon- Coos Bay" -> "Oregon - Coos Bay"
    s = re.sub(r"(\w) -(?=[A-Za-z])", r"\1 - ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


# ---------------------------------------------------------------- employers
_table = None


def employers():
    global _table
    if _table is None:
        try:
            _table = json.load(open(os.path.join(DATA, "employers.json")))
        except (OSError, ValueError):
            _table = {}
    return _table


# words that suggest an employer is outside life sciences (sent for review, not dropped)
_OUT_OF_SCOPE = re.compile(r"\b(financial|bank|credit union|insurance|realty|real estate|senior (center|living)|"
                           r"spine|chiropract|dental|dentist|aesthetic|medaesthetic|med ?spa|salon|restaurant|"
                           r"pediatric therapy|speech therapy|school district|law firm|staffing)\b", re.I)
_PAGE_HEADING = re.compile(r"^(welcome|careers? (at|with)|join (us|our)|job openings|current openings)\b|"
                           r"career (center|portal|site)|!", re.I)


def status(name, origin=None):
    """'include', 'exclude', 'life-science' (only life-science jobs shown) or 'review'."""
    e = employers().get(name)
    if e:
        return e.get("status", "include")
    if _PAGE_HEADING.search(name):
        return "exclude"   # the careers page's heading was read as the company name
    if _OUT_OF_SCOPE.search(name):
        return "review"
    if origin == "commoncrawl" and " " not in name and len(name) >= 9 and name[1:].islower():
        return "review"    # possibly words run together from a job-board address ("Bostonanalytical")
    return "include"


def display_name(name):
    return (employers().get(name) or {}).get("display") or name


_LIFE = re.compile(r"\bbio(log|tech|pharm|med|informat|chem|physic|statist|science)|healthcare|health ?care|"
                   r"digital health|\bmedical\b|\bclinical\b|\bclinician|genom|genetic|drug discovery|"
                   r"\bpharma|life.?scien|protein|molecul|patholog|chemistry|omics\b|therapeut|patient|"
                   r"bionemo|\bclara\b|alphafold|\bhospital|radiolog|medical imaging", re.I)


def life_science_job(j, kw=""):
    return bool(_LIFE.search(" ".join([j.get("title") or "", j.get("department") or "", kw or ""])))


# ---------------------------------------------------------------- fields
# Indexes 0-7 keep their old meaning (saved links and email alerts store them); 8-11 are new.
FIELDS = [
    ["Bioinformatics & computational biology",
     r"bioinformatic|computational (bio|genom|scien|chem|patholog|tox|immun|oncolog|neuro|drug|med)|genomic data|genome analy|sequencing (data|analy|scien)|"
     r"\bngs\b.*(analy|scien|data)|cheminformatic|systems biolog|single.cell (data|analy)|omics (data|analy|scien)|"
     r"variant (analy|interpret|scien|curat)|scientific (software|programm)|research software|biocomput|genomic(s)? scien"],
    ["Research & development", r"scientist|research|r&d|discovery|assay develop|biolog|chemist"],
    ["Clinical lab", r"clinical lab|laboratory|\bclia\b|molecular pathology|technologist|cytogenet|histotech|phlebotom"],
    ["Clinical development", r"clinical (trial|research|operations|development|project|program|science|study)|\bcra\b|clinical study|medical monitor|pharmacovigil"],
    ["Genetic counseling", r"genetic counsel"],
    ["Manufacturing & quality", r"manufactur|quality|\bqc\b|\bqa\b|process develop|validation|\bcmc\b|bioprocess"],
    ["Regulatory & medical", r"regulatory|medical affairs|medical science liaison|\bmsl\b"],
    ["Sales & field", r"sales|account (executive|manager)|field application|commercial|market access|reimbursement"],
    ["Biostatistics & clinical data",
     r"biostat|statistic|clinical data|statistical programm|\bsas programm|clinical programm|data manag(er|ement)|"
     r"real.world (data|evidence)|epidemiolog|\bheor\b|health economic|outcomes research"],
    ["AI/ML & data science",
     r"machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|data scien|\bllm\b|computer vision|"
     r"\bnlp\b|applied scientist|ai/ml|ml/ai"],
    ["Software & IT",
     r"software|developer|devops|\bsre\b|site reliability|full.?stack|front.?end|back.?end|platform engineer|"
     r"cloud engineer|infrastructure engineer|data engineer|systems? (admin|engineer)|network (engineer|admin)|"
     r"information technology|\bit (support|specialist|manager|director|analyst|engineer|administrator)\b|"
     r"help ?desk|cyber|security engineer|database|salesforce|\berp\b|sap |web (developer|engineer)|"
     r"robotics (software|infrastructure)|automation engineer|qa engineer|test engineer"],
    ["Business & operations",
     r"account(ant|ing)|finance|financial|\bfp&a\b|payroll|tax\b|treasury|controller|human resources|\bhr\b|"
     r"people (operations|partner)|talent|recruit|legal|counsel\b|paralegal|attorney|contract|procurement|"
     r"purchasing|buyer|supply chain|logistic|warehouse|facilities|office manager|administrative|"
     r"executive assistant|receptionist|marketing|communications|customer (service|support)|"
     r"business development|operations manager|project manager|program manager"],
]
_RX = [re.compile(r, re.I | re.A) for _, r in FIELDS]
_BIO_DESC = re.compile(r"\b(bioinformatic\w*|genomic\w*|sequencing|ngs|rna.?seq|single.cell|variant|"
                       r"computational biolog\w*|omics|proteomic\w*|cheminformatic\w*|phylogen\w*|gwas)\b", re.I)
_TECHY = re.compile(r"software|engineer|developer|data|scien|analyst|programm|machine learning|\bml\b|\bai\b", re.I)


def fields_of(title, dept, kw=""):
    """Field indexes for a job, from its title and department, with the description words (kw) used to
    tell a bioinformatics software or data job from a general one."""
    s = (title or "") + " " + (dept or "")
    out = [i for i, rx in enumerate(_RX) if rx.search(s)]
    if 1 in out and not _RX[1].search(re.sub(r"(data|applied|research software|machine learning|ml|ai) scien\w*|"
                                             r"research (engineer|software)", "", s, flags=re.I)):
        out.remove(1)      # "Data Scientist" is not laboratory research
    t = title or ""
    if 0 not in out and _TECHY.search(t) and (_BIO_DESC.search(t) or
                                              kw and len(set(m.lower() for m in _BIO_DESC.findall(kw))) >= 2):
        out.insert(0, 0)   # a software/data job whose description is about genomics or sequencing
    # a general software, IT or business job is not research, lab or bioinformatics because of a stray word
    if (10 in out or 11 in out) and 0 not in out and not re.search(r"scientist|biolog|chemist|clinical", t, re.I):
        out = [i for i in out if i not in (1, 2)]
    if 11 in out and any(i in out for i in (0, 3, 4, 5, 6, 8, 9)):
        out.remove(11)     # "Clinical Project Manager" is clinical, not business
    return sorted(set(out))


# ---------------------------------------------------------------- duplicates
def _norm(s):
    return re.sub(r"[\W_]+", " ", (s or "").lower()).strip()   # any alphabet (Hebrew, Japanese...)


def dedupe(jobs):
    """One entry per title and place; extra postings counted in "n". The employer's own board wins over an
    aggregator copy. `jobs` is newest-first or any order; the newest posting is kept."""
    best, order = {}, []
    for j in jobs:
        u = j.get("url") or ""
        if u and not re.match(r"^[a-z][a-z0-9+.-]*:", u, re.I):
            j["url"] = "https://" + u.lstrip("/")   # "acme.recruitee.com/o/x" would open as a page on our own site
        k = (_norm(j.get("title")), _loc_key(j.get("location")))
        if not k[0]:
            order.append(j)
            continue
        o = best.get(k)
        if o is None:
            best[k] = j
            order.append(k)
            continue
        agg_o, agg_j = o.get("source") == "aggregator", j.get("source") == "aggregator"
        if agg_o and not agg_j:
            j = dict(j, n=o.get("n", 1))   # board copy replaces the aggregator copy; it was not a 2nd opening
            best[k] = j
            continue
        if agg_j:
            continue
        keep = o if (o.get("posted") or o.get("first_seen") or "") >= (j.get("posted") or j.get("first_seen") or "") else j
        best[k] = dict(keep, n=o.get("n", 1) + 1)
    return [best[x] if isinstance(x, tuple) else x for x in order]


# ---------------------------------------------------------------- locations
_US = None


def us_states(loc):
    global _US
    if _US is None:
        import usloc
        _US = getattr(usloc, "US_NAMES", None) or {}
    return _US


def where_kind(loc):
    """'remote', 'multi' (one posting for several places) or '' (one place)."""
    loc = loc or ""
    if re.search(r"\bremote\b|anywhere|work from home|\bwfh\b", loc, re.I):
        return "remote"
    if loc.count(";") >= 1 or loc.count("|") >= 1 or re.search(r"multiple locations|\d+ locations|various", loc, re.I):
        return "multi"
    return ""


# ---------------------------------------------------------------- the whole pass
def clean_companies(recent, list_name="main", origins=None):
    """`recent`: {company: {"jobs": [...]}} (jobs may carry "kw"). Returns the cleaned copy and the
    review list. Excluded employers are left out; names are replaced by their display names."""
    out, review = {}, []
    alias = aliases(recent)
    for name, c in sorted(recent.items(), key=lambda t: t[0] in alias):   # canonical names first
        st = status(name, (origins or {}).get(name))
        if list_name != "main" and st in ("exclude", "life-science", "review"):
            st = "include"   # off-topic for the biotech list only; the general lists keep these employers
        if st == "exclude":
            continue
        if st == "review":
            review.append(name)
        jobs = []
        for j in c.get("jobs", []):
            if st == "life-science" and not life_science_job(j, j.get("kw") if isinstance(j.get("kw"), str) else ""):
                continue
            j = dict(j)
            for f in ("title", "location"):
                if j.get(f):
                    j[f] = tidy(j[f])
            jobs.append(j)
        target = alias.get(name) or display_name(name)
        if target in out:   # another name for an employer already listed: drop its aggregator copies
            have = out[target]["jobs"]
            titles = {_norm(j.get("title")) for j in have if j.get("source") != "aggregator"}
            jobs = have + [j for j in jobs if not (j.get("source") == "aggregator" and _norm(j.get("title")) in titles)]
        jobs = dedupe(jobs)
        if jobs:
            out[target] = dict(out.get(target) or c, jobs=jobs)
    cross_dedupe(out)
    return out, review


def _loc_key(s):
    s = re.sub(r"\b(united states( of america)?|usa|us)\b", " ", _norm(s))
    return " ".join(sorted(set(s.split())))


def cross_dedupe(out):
    """Two employer names for one employer (two boards, or an aggregator naming it differently), e.g.
    "Precision Medicine Group" and "Precision for Medicine": when names start with the same word and share
    several identical jobs (title and place), the copies are dropped from the one with fewer jobs."""
    groups = {}
    for n in out:
        w = _norm(n).split(" ")[0] if _norm(n) else ""
        if len(w) >= 4:
            groups.setdefault(w, []).append(n)
    for names in groups.values():
        if len(names) < 2 or len(names) > 40:
            continue
        keys = {n: {(_norm(j.get("title")), _loc_key(j.get("location"))) for j in out[n]["jobs"] if j.get("title")} for n in names}
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if a not in out or b not in out:
                    continue
                both = keys[a] & keys[b]
                small = a if len(out[a]["jobs"]) < len(out[b]["jobs"]) else b
                if len(both) >= 2 and len(both) >= 0.3 * max(1, len(keys[small])):
                    rest = [j for j in out[small]["jobs"] if (_norm(j.get("title")), _loc_key(j.get("location"))) not in both]
                    if rest:
                        out[small] = dict(out[small], jobs=rest)
                    else:
                        del out[small]
                    keys[small] -= both
    # the very same job link under two employer names is one job: keep it under the employer with more jobs
    owner = {}
    for n in sorted(out, key=lambda k: -len(out[k]["jobs"])):
        for j in out[n]["jobs"]:
            u = (j.get("url") or "").split("?")[0].rstrip("/").lower()
            if u:
                owner.setdefault(u, n)
    for n in list(out):
        rest = [j for j in out[n]["jobs"]
                if owner.get((j.get("url") or "").split("?")[0].rstrip("/").lower(), n) == n]
        if len(rest) != len(out[n]["jobs"]):
            if rest:
                out[n] = dict(out[n], jobs=rest)
            else:
                del out[n]


_CORP = r"(laboratories|labs?|inc\.?|incorporated|corp(oration)?\.?|company|co\.|group|holdings|llc|ltd\.?|plc|"
_CORP += r"pharmaceuticals?|pharma|therapeutics|biosciences?|biotherapeutics|biotechnology|biotech|diagnostics|health|healthcare)"
_CORP_RX = re.compile(r"^\s*" + _CORP + r"(\s+" + _CORP + r")*\s*$", re.I)


def aliases(recent):
    """{short name: full name} where an employer found only through job aggregators ("Abbott") is the same
    as one read from its own board ("Abbott Laboratories"), or the employer table says so ("alias_of")."""
    out = {n: e["alias_of"] for n, e in employers().items() if e.get("alias_of") and n in recent}
    board = [n for n, c in recent.items() if any(j.get("source") != "aggregator" for j in c.get("jobs", []))]
    for n, c in recent.items():
        if n in out or not c.get("jobs") or any(j.get("source") != "aggregator" for j in c["jobs"]):
            continue
        for m in board:
            if m != n and m.lower().startswith(n.lower() + " ") and _CORP_RX.match(m[len(n):]):
                out[n] = display_name(m)
                break
    return out


def write_directory(companies, review):
    """data/employer-directory.json (every employer and its status) and data/employer-review.json."""
    rows = []
    for c in companies:
        n = c["name"]
        e = employers().get(n) or {}
        rows.append({"name": n, "display": display_name(n), "status": status(n, c.get("origin")), "size": c.get("size", ""),
                     "careers": c.get("careers", ""), "origin": c.get("origin", ""),
                     **({"industry": e["industry"]} if e.get("industry") else {}),
                     **({"note": e["note"]} if e.get("note") else {})})
    json.dump(rows, open(os.path.join(DATA, "employer-directory.json"), "w"), indent=0, ensure_ascii=False)
    by = {c["name"]: c for c in companies}
    json.dump([{"name": n, "careers": by.get(n, {}).get("careers", ""), "origin": by.get(n, {}).get("origin", ""),
                "why": "name may be words run together or outside life sciences"} for n in sorted(set(review))],
              open(os.path.join(DATA, "employer-review.json"), "w"), indent=1, ensure_ascii=False)


# ---- what goes into the emails: jobs people can't easily find on LinkedIn, Indeed, Glassdoor or Google ----
EMAIL_BIG = int(os.environ.get("EMAIL_BIG_EMPLOYER") or 50)   # this many open jobs = posts on the big sites
EMAIL_PER_CO = int(os.environ.get("EMAIL_PER_COMPANY") or 10)  # most jobs per company in one email


def _seen_elsewhere(j):
    cov = j.get("coverage") or {}
    return j.get("source") == "aggregator" or any(cov.get(k) for k in ("linkedin", "indeed", "glassdoor", "google"))


_ELSEWHERE = None


def known_elsewhere():
    """Employers (normalized names) with at least one job found on LinkedIn, Indeed, Glassdoor or Google,
    from every site's own data that this checkout has (the biotech crawl's check covers most employers)."""
    global _ELSEWHERE
    if _ELSEWHERE is None:
        _ELSEWHERE = set()
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for p in ("data/jobs.json", "data/startup-jobs.json"):
            try:
                d = json.load(open(os.path.join(root, p)))
            except Exception:
                continue
            for name, c in (d.get("companies") or {}).items():
                jobs = c.get("jobs", []) if isinstance(c, dict) else c
                if any(_seen_elsewhere(j) for j in jobs):
                    _ELSEWHERE.add(_norm(name))
    return _ELSEWHERE


def for_email(new_by_co, all_by_co=None):
    """Keep only the new jobs worth emailing. A company is left out entirely when any of its jobs was found on
    LinkedIn, Indeed, Glassdoor or Google (its other jobs are assumed to be there too), or when it has
    EMAIL_BIG or more open jobs (large employers post everywhere). The same posting listed under two
    employer names is sent once, and each company sends at most EMAIL_PER_CO jobs, newest first."""
    all_by_co = all_by_co or new_by_co
    elsewhere = known_elsewhere()
    out, urls = {}, set()
    for name, jobs in new_by_co.items():
        everything = all_by_co.get(name) or jobs
        if isinstance(everything, dict):
            everything = everything.get("jobs", [])
        if _norm(name) in elsewhere or len(everything) >= EMAIL_BIG or any(_seen_elsewhere(j) for j in everything):
            continue
        keep, kinds = [], set()
        for j in sorted(jobs, key=lambda j: j.get("posted") or j.get("first_seen") or "", reverse=True):
            u = (j.get("url") or "").split("?")[0].rstrip("/").lower()
            if u and u in urls:
                continue   # the same posting under another employer name
            kind = (_norm(j.get("title")), _loc_key(j.get("location")))
            if kind[0] and kind in kinds:
                continue   # the same job posted again for the same place
            urls.add(u)
            kinds.add(kind)
            keep.append(j)
        if keep:
            out[name] = keep[:EMAIL_PER_CO]
    return out
