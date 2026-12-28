"""Decide whether a job location is in Israel, and which region it's in."""
import re

CITIES = {
    "Tel Aviv": r"tel[ -]?aviv|\btlv\b|tel-aviv-yafo|jaffa|toha|sarona|hashmonaim|תל[ -]?אביב",
    "Herzliya": r"herzl?iy?y?a|herzelia|herzeliya|glil[ -]?yam|הרצליה",
    "Petah Tikva": r"pet[ae]c?h[ -]?tikv?a|petach|kiryat arye|kiryat aryeh|פתח[ -]?תקו",
    "Ramat Gan / Givatayim / Bnei Brak": r"ramat[ -]?gan|giv'?atayim|bnei[ -]?brak|bursa|kiryat[ -]?ono|רמת[ -]?גן",
    "Haifa": r"haifa|matam|\bmtm\b|חיפה",
    "Jerusalem": r"jerusalem|har hotzvim|malha|mevaseret|beit[ -]?shemesh|ירושלים",
    "Ra'anana / Kfar Saba / Hod Hasharon": r"ra'?anana|k[e]?f[ae]r[ -]?sa[bv]a|hod[ -]?ha'?[ -]?sharon|ramat[ -]?hasharon|\bsharon\b(?!,\s*(ma|ct|pa|vt|wi|massachusetts))|שרון|רעננה|כפר[ -]?סבא",
    "Netanya": r"netanya|נתניה",
    "Yokneam / Caesarea / North": r"yo[kq]ne'?am|caesarea|migdal[ -]?ha'?emek|nazareth|nof hagalil|karmiel|tefen|kiryat[ -]?shmona|misgav|tirat carmel|zichron|afula|nesher|or akiva|tel hai|kiryat[ -]?bialik|yagur|yizr[ae]'?el|beit[ -]?she'?an|krayot|kiryat[ -]?(ata|motzkin|yam|tivon)|יקנעם",
    "Rehovot / Ness Ziona / Yavne": r"rehovot|ne?ss?[ -]?ziona|yavne|gedera|רחובות",
    "Rishon / Holon / Bat Yam": r"rishon|holon|bat[ -]?yam|be'?er[ -]?ya'?a?kov",
    "Airport City / Or Yehuda / Lod / Modi'in": r"airport city|or[ -]?yehuda|\blod\b|modi'?in|yehud|shoham|rosh[ -]?ha'?ayin|el'?ad",
    "South (Be'er Sheva / Kiryat Gat / Ashdod)": r"be'?er[ -]?sheva|beersheba|kiryat[ -]?gat|ashdod|ashkelon|sderot|dimona|\bomer\b|yeruham|eilat|באר[ -]?שבע",
}
def _bounded(rx):
    """Match only whole words: 'omer' must not match inside 'Customer' or 'Somerville'."""
    return r"(?<![a-z0-9])(?:" + rx + r")(?![a-z0-9])"


_CITY_RX = {k: re.compile(_bounded(v), re.I) for k, v in CITIES.items()}

# Names that are also places or words elsewhere (Sharon MA, Omer MI, Elad NJ, Lod ...). They count as
# Israeli only with no sign of another country or a US state in the same location text.
_AMBIGUOUS = re.compile(_bounded(r"\bsharon\b|\bomer\b|\belad\b|el'ad|\blod\b|\bholon\b|\bnesher\b|\byehud\b|"
                                 r"\bshoham\b|\btoha\b|\bafula\b|\bbursa\b|\bmisgav\b|\bmatam\b|\bmtm\b|\byagur\b|"
                                 r"\btefen\b|\bkrayot\b|\bgedera\b|\bdimona\b|\bjaffa\b|\bbat yam\b"), re.I)
_IL_EXPLICIT = re.compile(r"\bisrael\b|\bisr\b|^il\s*[-,:]|\(il\)|ישראל", re.I)
_STATES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
           "OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC").split()
_FOREIGN_CI = re.compile(
    r"\b(?:united states|usa|u\.s\.a?\.?|us|uk|united kingdom|england|canada|india|germany|france|spain|poland|romania|"
    r"ukraine|brazil|mexico|australia|singapore|japan|china|ireland|netherlands|turkey|t[uü]rkiye|alabama|alaska|arizona|"
    r"arkansas|california|colorado|connecticut|delaware|florida|georgia|illinois|indiana|iowa|kansas|kentucky|louisiana|"
    r"maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|"
    r"new jersey|new mexico|new york|north carolina|ohio|oklahoma|oregon|pennsylvania|texas|utah|vermont|virginia|"
    r"washington|wisconsin|wyoming)\b", re.I)
_STATE_CS = re.compile(r",\s*(?:" + "|".join(_STATES) + r")\b")
_STRONG = re.compile(_IL_EXPLICIT.pattern + "|" + "|".join(
    _bounded(v) for k, v in CITIES.items()), re.I)
# Places whose names clash with the "IL" abbreviation (Illinois) etc.
_NOT = re.compile(r"illinois|chicago|\bil \d{5}|, il,? (usa|us|united states)", re.I)


def _foreign(loc):
    return bool(_STATE_CS.search(loc) or _FOREIGN_CI.search(loc))


def is_il(location):
    loc = location or ""
    if not loc.strip():
        return False
    explicit = bool(re.search(r"\bisrael\b|ישראל", loc, re.I))
    if _NOT.search(loc) and not explicit:
        return False
    if explicit:
        return True
    # remove the clashing names; what is left decides, unless the text points to another country/state
    plain = _AMBIGUOUS.sub(" ", loc)
    if _STRONG.search(plain):
        return True
    if _AMBIGUOUS.search(loc):
        return not _foreign(loc)
    return False


def region(location):
    for name, rx in _CITY_RX.items():
        if rx.search(location or ""):
            return name
    if re.search(r"remote|hybrid|home", location or "", re.I):
        return "Remote / hybrid"
    if re.search(r"\bcenter\b|central", location or "", re.I):
        return "Center (unspecified)"
    return "Israel (other / unspecified)"


if __name__ == "__main__":
    for t in ["Tel Aviv-Yafo", "Israel - Tel Aviv", "Chicago, IL", "IL - Petah Tikva", "Rehovot,ISR",
              "Migdal Ha'emek, Israel", "Springfield, IL", "Yokneam", "TLV - ISR", "London, UK"]:
        print(f"{t:28s} {is_il(t)!s:6s} {region(t)}")
