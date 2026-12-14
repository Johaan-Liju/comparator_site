"""
PDF extraction — no external API.
Add-on detection uses canonical term lists provided by domain expert.
"""

import re
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import pdfplumber
import fitz  # PyMuPDF


# ─── insurer catalogue ────────────────────────────────────────────────────────

KNOWN_INSURERS = [
    ("TATA AIG",            [r"tata\s*aig"]),
    ("HDFC ERGO",           [r"hdfc\s*ergo"]),
    ("ICICI Lombard",       [r"icici\s*lombard", r"icici\s+general", r"icici.{0,6}ombard", r"icic.{0,8}ombard"]),
    ("SBI General",         [r"sbi\s+gen(?:eral)?"]),
    ("Bajaj Allianz",       [r"bajaj\s*allianz", r"bajaj\s+general"]),
    ("New India Assurance", [r"new\s+india"]),
    ("National Insurance",  [r"national\s+insurance"]),
    ("Oriental Insurance",  [r"oriental\s+insurance"]),
    ("Royal Sundaram",      [r"royal\s+sundaram"]),
    ("IFFCO Tokio",         [r"iffco.{0,4}tokio"]),
    ("Future Generali",     [r"future\s+generali"]),
    ("Go Digit",            [r"go\s*digit", r"\bdigit\s+insurance\b"]),
    ("Chola MS",            [r"chola(?:mandalam)?\s*ms", r"cholamandalam", r"\bchola\b"]),
    ("Magma HDI",           [r"magma\s*hdi", r"\bmagma\b"]),
    ("Shriram",             [r"shriram\s+gen(?:eral)?"]),
    ("Universal Sompo",     [r"universal\s+sompo"]),
    ("Zuno",                [r"\bzuno\b"]),
    ("Acko",                [r"\backo\b"]),
    ("Navi",                [r"navi\s+gen(?:eral)?"]),
    ("Reliance General",    [r"reliance\s+gen(?:eral)?", r"reliance\s+nippon", r"reliance"]),
    ("IndusInd",            [r"indusind"]),
    ("Liberty General",     [r"liberty\s+gen(?:eral)?"]),
]


# ─── canonical add-on term map ────────────────────────────────────────────────
# Plain-English phrases → compiled to word-boundary regex at runtime.
# Broad matching within add-on sections; false-positive guard via negation list.

ADDON_TERMS: dict[str, list[str]] = {

    # ── core add-ons (always shown) ───────────────────────────────────────────

    "Nil Depreciation": [
        # specific compound phrases first
        "zero dep shield", "zero dep plus", "unlimited zero dep",
        "depreciation reimbursement", "depreciation re-imbursement",
        "depreciation waiver", "dep protection",
        "dep waiver", "dep shield", "depreciation cover", "depreciation protect",
        "zero depreciation", "nil depreciation", "nil dep", "zero dep",
        "bumper to bumper", "bumper-to-bumper", "bumper 2 bumper", "b2b",
        "zero wear and tear",
        "acc dep waiver", "accessory depreciation waiver",
        "zero dep claim", "zero depreciation claim", "depreciation claim",
        "100% depreciation cover", "full invoice value of parts",
        "no depreciation cover", "complete cover plus",
        "total protect cover",
        "parts depreciation protect",                           # Go Digit
        "waiver of reduction in depreciation",                  # Chola
        "full depreciation waiver cover",                       # Chola
        "nil depreciation cover",                               # Magma
        "zero depreciation cover", "zero dep cover",            # Zuno / Acko / Navi
        # catch-all: any mention of depreciation in add-on context
        "depreciation",
    ],

    "Engine Protection": [
        "engine secure", "engine protector", "engine protect",
        "engine guard", "engine gaurd",                         # SBI spells it both ways
        "engine care", "engine cover", "engine covef",  # "covef" = OCR typo for "cover" (Bajaj policy scan)
        "engine safe",                                           # Liberty General
        "engine and gearbox", "engine and gear box protect", "engine and gear box",
        "engine and gear-box protect", "engine & gear box protector",
        "engine & gearbox protect", "engine gearbox protect",
        "engine and gear box protection",                        # IFFCO Tokio
        "gear box protect", "engine damage",
        "hydrostatic lock", "water ingress cover", "engine ingress",
        "consequential engine damage", "consequential damage to engine",  # Magma
        "engine restore",
        "undercarriage damage cover", "engine internal parts cover",
        "engine protect plus",                                  # ICICI
        "engine secure cover",                                  # TATA AIG
        "engine protection",                                     # IndusInd
        "aggravation",                                          # Royal Sundaram (aggravated/consequential loss)
    ],

    "Consumables Cover": [
        "consumable expenses protect", "consumables protection",
        "cover for consumables", "cost of consumable items",     # HDFC ERGO
        "cost of consumables",                                   # Universal Sompo
        "consumable replacement", "consumable expenses",
        "consumables add on", "consumables",
        "consumable cover", "consumables cover",
        "consumable items",                                      # ICICI Lombard
        "consumables protect",
        "nuts bolts", "oil grease", "engine oil cover",
        "fluid replacement", "lubricant cover",
    ],

    "Road Side Assistance": [
        "24x7 spot assistance", "spot assistance", "on spot assistance",
        "road side assistance", "roadside assistance", "road assist",
        "basic road assistance", "basic road assist",            # SBI phrasing
        "basic road-side assistance",                            # SBI alternate
        "car breakdown assistance", "car breakdown cover",       # GoDigit phrasing
        "car breakdown",                                         # GoDigit splits "Breakdown\nAssistance" across lines
        "breakdown assistance", "breakdown cover",
        "roadside assistance cover",                             # Universal Sompo
        "roadside assistance plus",                              # Zuno
        "outstation emergency cover",                            # Acko
        "coverage for disabled vehicle",                         # Chola
        "additional towing charges", "additional towing",        # Oriental / Magma / New India
        "emergency road service", "breakdown assist",
        "breakdown rescue", "towing assistance", "towing service",
        "on call assistance", "flat tyre support", "battery jumpstart",
        "fuel delivery", "emergency mobility", "on road assistance",
        "breakdown support", "emergency assistance cover",       # HDFC ERGO
        "smart save pro",                                        # Royal Sundaram RSA bundle
        # generic RSA abbreviation — word-bounded so doesn't match "persona"
        "rsa",
    ],

    "Return To Invoice": [
        # Keep specific to avoid matching stray "invoice" mentions
        "return to invoice", "return-to-invoice",
        "invoice protection", "invoice return cover", "invoice return",  # Shriram
        "invoice value guarantee", "invoice shield", "invoice gap cover",
        "invoice price protection", "full invoice cover",
        "invoice cover",                                         # Acko
        "new vehicle replacement cover", "replacement cost cover",
        "purchase price protection", "vehicle replacement value plus",
        "vehicle replacement value",                             # Royal Sundaram
        "gap value",                                             # Liberty General
        "reinstatement value basis",                             # Chola
        "coverage of insurance cost",                            # Chola
        "rpi",                                                   # Iffco Tokio abbreviation
        "rti cover", "rti",
    ],

    "Tyre Protection": [
        "tyre secure", "tyre protect", "tyre protection",
        "tyre damage cover", "tyre damage",                      # Future Generali
        "tyre cover", "tyre care",
        "tyre replacement",                                      # IFFCO Tokio
        "tyre guard",                                            # Magma
        "tyre and alloy cover",                                  # Magma
        "tyre and rim secure", "tyre and rim protect",           # SBI / Oriental
        "car tyre protection",                                   # IndusInd
        "tire protect", "tire cover",
        "rim protector", "rim damage cover", "rim secure",       # Tata AIG
        "rim safeguard", "rim protection",                       # Magma / IndusInd
        "alloy wheel cover", "tyre burst",
        "tyre secure cover",                                     # TATA AIG
    ],

    "Emergency Transport & Hotel": [
        "emergency transport & hotel expenses",                  # Tata AIG (with ampersand)
        "emergency transport and hotel expenses",                # Tata AIG (spelled out)
        "emergency transport & hotel", "emergency transport and hotel",
        "transport and hotel",
        "emergency transport and hotel expenses reimbursement",  # New India
        "emergency hotel expenses", "emergency hotel accommodation",  # IndusInd
        "alternate accommodation",
        "emergency travel assistance", "hotel stay expenses",
        "hotel expenses", "emergency transport", "emergency transportation",
        "higher protection and removal costs",                   # HDFC ERGO
        "removal of debris", "debris removal cover",
    ],

    "Personal Belongings Cover": [
        "personal baggage cover", "personal belongings protect",
        "personal belongings cover", "personal effects cover",
        "personal effects",                                      # Oriental Insurance
        "personal items cover", "loss of personal belongings",
        "loss to personal belongings",                           # Go Digit
        "loss to personal",                                      # Go Digit, "Belongings" wraps to next line
        "loss of personal", "belongings cover",
        "smart baggage",                                         # Royal Sundaram
        "loss of baggage",                                       # Royal Sundaram
        "personal belongings",                                   # Shriram / generic
        "personal belongings - damage", "personal belongings theft",  # Acko
        "laptop cover", "mobile cover", "baggage cover",
        "loss of baggage cover", "personal baggage",
        "item protection", "cabin contents",
        "personal belongings including electronic equipment",    # Acko
    ],

    "Key Replacement": [
        "keys and locks replacement cover", "key and locks protect",
        "key and lock protect", "keys and locks protect",
        "lock and key replacement", "key replacement",
        "key protect", "key loss cover", "key care",
        "key replacement cover",
        "key loss",                                              # Liberty General
        "cover for key replacements",                            # SBI General
        "key replacement clause",                                # Universal Sompo
        "theft or loss of keys",                                 # Future Generali
        "loss of key cover",                                     # IFFCO Tokio
        "key & lock protect",                                    # Go Digit (ampersand variant)
        "duplicate vehicle key",                                 # Chola
        "smart key cover", "smart key protection",
        "key loss assistance", "lost key cover", "key fob cover",
        "key and lock cover", "lockset replacement",
    ],

    "Emergency Medical Expenses": [
        "emergency medical expenses", "medical expense cover",
        "medical expense extension",                             # Magma
        "emergency medical assistance",                          # Universal Sompo
        "passenger assist",                                      # Liberty General
        "hospitalisation expense", "hospital cash",
        "ambulance charges", "accidental hospitalisation",
        "emergency medical",
        "eme cover",                                             # ICICI abbreviation
    ],

    "Legal Liability to Paid Driver": [
        # Bajaj: "LL To Person For Operation/Maintenance" / "Legal Liability To Person"
        "ll to person for operation",
        "ll to person",
        "legal liability to person for operation",
        "legal liability to person",
        "legal liability to paid drivers",
        "legal liability to paid driver",
        "legal liability to paid",
        "liability to paid driver",
        "paid driver cover",
        "paid driver liability",
        "cover for paid driver",
        "ll to paid driver",
        # ICICI page 2: just "Paid Driver" listed as add-on line item
        "paid driver",
    ],

    "Personal Accident (Owner Driver)": [
        # Most specific first
        "additional personal accident cover",                    # Magma
        "enhanced personal accident",                            # Royal Sundaram
        "compulsory pa cover for owner driver",
        "compulsory pa for owner driver",
        "compulsory pa cover owner driver",
        "compulsory pa owner driver",
        "compulsory pa for owner",
        "compulsory pa",                      # Bajaj/TATA AIG: "Compulsory PA for owner driver"
        "compulsory personal accident cover",
        "cpa cover",
        "pa cover for owner driver",
        "pa cover for owner",                 # ICICI OCR splits "Driver" to next line
        "pa cover owner driver",
        "pa cover owner",                     # ICICI: "PA Cover - Owner Driver"
        "pa owner driver",
        "pa to owner driver",
        "pa to owner",
        "owner driver pa cover",
        "owner driver personal accident",
        "personal accident owner driver",
        "personal accident for owner",
        "pa benefit owner",
        "pa owner",                           # Zuno: "PA Owner Driver"
    ],

    "IMT 23": [
        "imt 23", "imt23",
        "repair of glass rubber plastic",
        "repair of glass, rubber & plastic",                       # TATA AIG (TA08)
        "repair of glass fibre plastic rubber parts",
        "glass fibre plastic rubber cover",
        "lamps tyres tubes",
        "fitments cover",
    ],

    "NCB Protection": [
        # removed bare "ncb" — it matches "NCB Discount" causing false positives
        "ncb protect", "ncb protector", "ncb protection",
        "no claim bonus protection", "no claim bonus protect",
        "ncb saver", "bonus protection", "bonus protect",
        "bonus retention", "claim shield", "ncb guard",
        "bonus lock", "ncb protector cover",
        "protection of ncb",                                     # Magma
        "ncb retention",                                         # IndusInd
    ],

    "IMT 25 (CNG/LPG)": [
        "imt 25", "imt25", "cng kit", "lpg kit",
        "bi-fuel kit", "bi fuel kit", "cng cover",
        # "cng/lpg" and "cng lpg" removed — too generic, appears in premium table
        # headers of many PDFs regardless of whether CNG kit is actually opted
    ],

    # ── extended add-ons (shown if found in any policy) ───────────────────────

    "Passenger PA Cover": [
        "passenger pa", "passenger personal accident",
        "occupant cover", "pa for occupants",
        "co-passenger cover", "co passenger cover",
        "unnamed passenger cover", "named passenger cover",
        "occupant injury cover", "family passenger cover",
        "additional personal accident",                          # HDFC ERGO / Magma
        "enhanced personal accident",                            # Royal Sundaram
        "enhanced pa cover",
        "accident shield",                                        # Go Digit PA top-up bundle
    ],

    "Glass Cover": [
        "windshield cover", "windshield glass",                  # Royal Sundaram
        "glass damage cover", "glass protection",
        "glass secure", "glass rubber plastic",
        "windscreen protection", "mirror cover",
        "window glass cover", "sunroof cover", "glass cover",
        "windscreen cover", "windshield protect",
    ],

    "Daily Allowance": [
        "daily cash allowance", "daily allowance",
        "daily allowance benefit",                               # IndusInd
        "daily cash allowance benefit",                          # Universal Sompo
        "daily expense reimbursement",                           # Shriram
        "inconvenience allowance",                               # SBI / Future Generali
        "inconvenience cover",                                   # Magma
        "loss of income cover",                                  # Chola
        "conveyance allowance",                                  # Chola
        "alternate transport", "travel assistance",
        "taxi reimbursement", "emergency taxi",
        "daily commute allowance",
        "daily conveyance benefit", "conveyance benefit",        # Go Digit
        "garage cash",                                            # ICICI Lombard
        "loss of use", "down time protection",                   # HDFC ERGO
        "daily cash benefit",
    ],

    "Car Replacement": [
        "replacement vehicle", "courtesy car",
        "substitute vehicle", "car replacement",
        "spare car",                                             # Royal Sundaram
        "vehicle replacement edge",                              # SBI General
        "alternative car benefit",                               # National Insurance
        "hire car cover",                                         # TATA AIG
        "vehicle replacement advantage",                          # Go Digit top-up cover
        "standby vehicle",
    ],

    "Electrical Accessories": [
        "electrical accessories cover", "electrical accessories",
        "electronic accessories cover",
        "music system cover", "audio system cover",
        "electronic device cover",
    ],

    "Non-Electrical Accessories": [
        "non-electrical accessories", "non electrical accessories",
    ],

    "EV Battery Protection": [
        "ev battery cover", "battery secure", "battery protection",
        "charger cover", "charging equipment cover",
        "ev secure", "battery replacement cover", "cable cover",
        "hybrid electric car shield", "ev shield",               # Royal Sundaram
        "ev protect cover",                                      # Royal Sundaram
        "electric surge secure",                                  # TATA AIG
        "battery convenience",                                   # TATA AIG
        "battery protect", "battery protect cover",              # ICICI / Universal Sompo
        "battery guard",                                         # SBI General
        "battery cover",                                         # Magma
        "battery degradation cover", "drive motor cover",
        "ev roadside assistance", "charging point cover",
    ],

    "Loan Protection": [
        "emi protection", "loan shield", "emi secure",
        "instalment protection", "loan cover",
        "finance protection", "loan guard", "emi protector",      # HDFC ERGO
    ],

    "Smart Assistance": [
        "smart save pro",                                        # Royal Sundaram
        "liberty complete assistance",                           # Liberty General bundle
    ],

    "IMT 47": [
        "imt 47", "imt47", "enhanced pa cover",
    ],

    "Power Surge": [
        "hybrid electric car shield",                            # Royal Sundaram
        "ev protect cover",                                      # Royal Sundaram
        "electric surge secure",                                  # TATA AIG
        "power surge cover", "surge protection",
    ],

    "Rim Protection": [
        "rim secure",                                            # TATA AIG
        "rim safeguard",                                         # Magma
        "rim protection",                                        # IndusInd
        "rim damage", "alloy rim cover",
        "tyre and rim secure",                                   # SBI / Universal Sompo
        "tyre and rim protect",                                  # Oriental
    ],

    "Passenger PA Cover for Paid Driver": [
        "pa cover for paid driver",                              # Liberty General
        "pa to paid driver", "pa for paid driver",
        "personal accident for paid driver",
        "personal accident to paid driver",
    ],

    "Voluntary Deductible": [
        "voluntary deductible",                                   # HDFC ERGO / Royal Sundaram
        "voluntary excess",
    ],

    "Pay As You Drive": [
        "pay as you drive", "payd cover", "limit sure-pay as you drive",
        "kilometer based cover", "usage based cover",
    ],

    "Misfuel Cover": [
        "misfuel", "misfuelling", "misfueling", "mis fuel", "mis fuelling", "wrong fuel",   # TATA AIG (TA24)
    ],

    # ICICI's own add-on (repair-quality warranty + alternate travel); no standard equivalent
    "Smart Saver (ICICI)": [
        "smart saver",
    ],

    # ICICI's assistance bundle (legal, medical, travel, lost documents, some roadside);
    # not the same as the plain Road Side Assistance row
    "IL Smart Assist (ICICI)": [
        "il smart assist", "ilsmartassist",
    ],
}

# Which add-ons always appear in the Excel (core set from template)
CORE_ADDONS = [
    "Return To Invoice",
    "Nil Depreciation",
    "Consumables Cover",
    "Engine Protection",
    "Road Side Assistance",
    "Tyre Protection",
    "Emergency Transport & Hotel",
    "Personal Belongings Cover",
    "Key Replacement",
    "Emergency Medical Expenses",
    "Legal Liability to Paid Driver",
    "Personal Accident (Owner Driver)",
    "IMT 23",
    "NCB Protection",
    "IMT 25 (CNG/LPG)",
]

EXTENDED_ADDONS = [k for k in ADDON_TERMS if k not in CORE_ADDONS]

# Negation markers
_NEGATION = re.compile(
    r"\b(?:not\s+(?:opted|covered|included|applicable|availed|selected|offered)"
    r"|opted\s*:\s*no|included\s*:\s*no|covered\s*:\s*no"
    r"|excluded|declined|rejected|not\s+available)\b",
    re.IGNORECASE,
)
_YES_RE = re.compile(
    r"\b(?:yes|included|opted|covered|available|selected|applicable|availed)\b|[✓✔☑]",
    re.IGNORECASE,
)
_NO_RE = re.compile(
    # "no\b(?!\s*[.\d])" — excludes "No. 1" (number) and "No." abbreviation
    r"(?:\bno\b(?!\s*[.\d])|not\s+included|not\s+opted|not\s+covered|\bnil\b|\bexcluded\b|\bn/a\b|\bna\b|not\s+applicable)|[✗✘☐]",
    re.IGNORECASE,
)


def _expand_term_variants(t: str) -> list[str]:
    """
    For a single term, return it plus automatic & ↔ and and hyphen ↔ space
    variants so we never miss a match due to punctuation differences between
    insurers (e.g. 'Engine & Gear Box' vs 'Engine and Gear Box').
    """
    variants = {t}
    if " & " in t:
        variants.add(t.replace(" & ", " and "))
    if " and " in t:
        variants.add(t.replace(" and ", " & "))
    # hyphen ↔ space (e.g. 'bumper-to-bumper' ↔ 'bumper to bumper')
    if "-" in t:
        variants.add(t.replace("-", " "))
    # also apply & ↔ and on any newly added variants
    for v in list(variants):
        if " & " in v:
            variants.add(v.replace(" & ", " and "))
        if " and " in v:
            variants.add(v.replace(" and ", " & "))
    return list(variants)


def _terms_to_pattern(terms: list[str]) -> re.Pattern:
    """
    Convert plain-English terms to a single regex.
    Auto-expands & ↔ and and hyphen ↔ space variants for every term so that
    punctuation differences between insurers never cause a missed match.
    """
    all_terms: list[str] = []
    for t in terms:
        all_terms.extend(_expand_term_variants(t.strip()))

    parts = []
    for t in all_terms:
        # Words may be split across lines ("Personal" / "Belongings") or joined
        # by a dash ("PA - Owner Driver"), so allow any of those between words.
        escaped = re.escape(t).replace(r"\ ", r"[\s\-–:]+")
        left  = r"\b" if t and re.match(r"\w", t[0])  else ""
        right = r"\b" if t and re.match(r"\w", t[-1]) else ""
        parts.append(left + escaped + right)
    parts.sort(key=len, reverse=True)  # longest/most-specific first
    return re.compile(r"(?:" + "|".join(parts) + r")", re.IGNORECASE)


# Pre-compile at import time
_ADDON_COMPILED: dict[str, re.Pattern] = {
    name: _terms_to_pattern(terms) for name, terms in ADDON_TERMS.items()
}

# Add-ons that should also be searched in the FULL text (not just add-on section)
# because they appear in the Liability / TP section of premium breakdowns
_FULLTEXT_ADDONS = {
    "Legal Liability to Paid Driver",
    "Personal Accident (Owner Driver)",
}

# Signal words for unknown add-on detection
_ADDON_SIGNAL = re.compile(
    r"\b(?:protect(?:ion)?|secure|shield|cover(?:age)?|care|assist(?:ance)?"
    r"|guard|saver|benefit|replacement)\b",
    re.IGNORECASE,
)


# ─── OCR fallback ─────────────────────────────────────────────────────────────
# Tesseract must be installed separately (see README). On Windows the default
# install path is detected automatically; set TESSERACT_CMD env var to override.

import os as _os

def _find_tesseract() -> str | None:
    """Return the tesseract executable path, or None if not found."""
    env = _os.environ.get("TESSERACT_CMD")
    if env:
        return env
    # Common Windows install location
    win_default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if _os.path.isfile(win_default):
        return win_default
    return None  # rely on PATH


_TESSERACT_CMD = _find_tesseract()

# Tesseract starts a thread per CPU it can see. A hosted container sees all the
# host's cores but may get 1 CPU, and the threads then wait on each other: 87s
# instead of 2s for one page. Pages already OCR in parallel, so one thread each.
_os.environ.setdefault("OMP_THREAD_LIMIT", "1")


def _usable_cpus() -> int:
    """CPUs this process may really use. In a container os.cpu_count() counts all the
    host's cores, but the hosting plan may allow only one (its cgroup CPU quota)."""
    # shortcut: reads cgroup v2 only; on a cgroup v1 host this falls back to cpu_count().
    try:
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()
        if quota != "max":
            return max(1, int(quota) // int(period))
    except (OSError, ValueError):
        pass
    return _os.cpu_count() or 1


# Pages OCR'd at once. More than the CPUs only adds memory (one Tesseract process
# each), which on a small plan gets the worker killed.
_OCR_WORKERS = min(4, _usable_cpus())


def _ocr_pdf(path: str) -> tuple[str, list[str]]:
    """
    Render each page at 300 DPI with PyMuPDF and run Tesseract OCR on it.
    Returns (full_text, lines) in the same shape as _pymupdf_lines.
    """
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return "", []

    if _TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = _TESSERACT_CMD

    def ocr(img):
        return _normalize_text(pytesseract.image_to_string(img, lang="eng", config="--oem 3 --psm 6"))

    # Each Tesseract call is its own process, so pages OCR in parallel threads.
    # PyMuPDF is not thread-safe, so pages are rendered here, one batch at a
    # time, keeping only a few full-size page images in memory.
    workers = _OCR_WORKERS
    mat = fitz.Matrix(300 / 72, 300 / 72)  # 300 DPI gives good accuracy without being too slow
    page_texts: list[str] = []
    with fitz.open(path) as doc, ThreadPoolExecutor(workers) as pool:
        for start in range(0, doc.page_count, workers):
            imgs = []
            for i in range(start, min(start + workers, doc.page_count)):
                pix = doc[i].get_pixmap(matrix=mat, colorspace=fitz.csGRAY)
                imgs.append(Image.frombytes("L", (pix.width, pix.height), pix.samples))
            page_texts += pool.map(ocr, imgs)

    all_lines = [ln.strip() for text in page_texts for ln in text.splitlines() if ln.strip()]
    return "\n".join(page_texts), all_lines


def _ocr_image(path: str) -> tuple[str, list[str]]:
    """Run Tesseract OCR on a plain image file (PNG, JPG, etc.)."""
    try:
        import pytesseract
        from PIL import Image, ImageEnhance
    except ImportError:
        return "", []
    if _TESSERACT_CMD:
        pytesseract.pytesseract.tesseract_cmd = _TESSERACT_CMD

    def _run_ocr(img):
        raw = pytesseract.image_to_string(img, lang="eng", config="--oem 3 --psm 3")
        return _normalize_text(raw)

    try:
        img = Image.open(path).convert("RGB")
        # Scale up so Tesseract has enough resolution (target ~300 DPI equivalent)
        w, h = img.size
        if max(w, h) < 2000:
            scale = max(2, 2000 // max(w, h))
            img = img.resize((w * scale, h * scale), Image.LANCZOS)
        # Greyscale + mild contrast boost
        gray = img.convert("L")
        gray = ImageEnhance.Contrast(gray).enhance(2.0)
        text = _run_ocr(gray)
        if len(text.split()) < 5:
            # Fallback: binarize with threshold
            bw = gray.point(lambda p: 255 if p > 128 else 0, "1")
            text = _run_ocr(bw)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return text, lines
    except Exception:
        return "", []


def _text_is_sparse(text: str, lines: list[str], num_pages: int) -> bool:
    """True when the PDF yielded so little text it's likely image-based."""
    if not text.strip():
        return True
    # Fewer than 15 meaningful words per page → treat as image-only
    word_count = len(re.findall(r"\b[a-zA-Z]{3,}\b", text))
    return word_count < max(15, num_pages * 15)


# ─── PDF text extraction ──────────────────────────────────────────────────────

def _normalize_text(text: str) -> str:
    """Remove soft hyphens and normalize non-breaking spaces."""
    text = text.replace("\u00ad", "")  # soft hyphen
    text = text.replace("\xa0", " ")    # non-breaking space
    return text


def _pymupdf_lines(path: str) -> tuple[str, list[str]]:
    doc = fitz.open(path)
    all_lines: list[str] = []
    full_pages: list[str] = []

    for page in doc:
        words = page.get_text("words")
        if not words:
            full_pages.append(_normalize_text(page.get_text("text")))
            continue

        line_map: dict[tuple, list] = defaultdict(list)
        for w in words:
            x0, y0, x1, y1, text_w, bn, ln, wn = w
            line_map[(bn, ln, round(y0))].append((x0, text_w))

        page_lines = []
        for key in sorted(line_map.keys()):
            parts = sorted(line_map[key], key=lambda p: p[0])
            line = " ".join(p[1] for p in parts).strip()
            if line:
                page_lines.append(_normalize_text(line))

        all_lines.extend(page_lines)
        full_pages.append(_normalize_text(page.get_text("text")))

    doc.close()
    return "\n".join(full_pages), all_lines


def _plumber_extract(path: str) -> tuple[str, list[list[list[str]]]]:
    """Layout text, and every table on every page (each its own list of rows).
    One pass on purpose: parsing a page is most of pdfplumber's cost, and text
    and tables reuse the same parsed page."""
    parts, tables = [], []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            t = page.extract_text(layout=True, x_tolerance=3, y_tolerance=3)
            if t:
                parts.append(_normalize_text(t))
            for table in page.extract_tables():
                rows = [[_normalize_text(str(c or "")).strip() for c in row] for row in table if row]
                if rows:
                    tables.append(rows)
            # Free the parsed page now: pdfplumber otherwise keeps every page until
            # the end, and a long policy schedule then needs ~500 MB.
            page.close()
    return "\n".join(parts), tables


def _plumber_readable_copy(path: str) -> tuple[str | None, str | None]:
    """pdfplumber is stricter than PyMuPDF. Bajaj's portal, for one, emits PDFs
    with blank lines before the %PDF header, which pdfplumber rejects outright
    ("No /Root object"). Return (path pdfplumber can read, temp file to delete):
    the original if it opens, else a copy re-saved by PyMuPDF, else (None, None)."""
    try:
        with pdfplumber.open(path) as pdf:
            len(pdf.pages)
        return path, None
    except Exception:
        pass
    fd, tmp = tempfile.mkstemp(suffix=".pdf")
    _os.close(fd)
    try:
        doc = fitz.open(path)
        doc.save(tmp, garbage=3, deflate=True)
        doc.close()
        with pdfplumber.open(tmp) as pdf:
            len(pdf.pages)
        return tmp, tmp
    except Exception:
        try:
            _os.remove(tmp)
        except OSError:
            pass
        return None, None


# ─── helpers ──────────────────────────────────────────────────────────────────

def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())

def _parse_number(s: str) -> float | None:
    raw = re.sub(r"[^\d.]", "", s)
    try:
        v = float(raw)
        return v if v > 0 else None
    except ValueError:
        return None


_MONTH_MAP = {
    'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
    'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
    'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12',
}
_MONTH_PAT = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May"
    r"|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?"
    r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)
_DATE_NUMERIC  = re.compile(r"\b(\d{1,2})[/\-](\d{1,2})[/\-](\d{2,4})\b")
_DATE_WORD_MDY = re.compile(rf"\b({_MONTH_PAT})\s+(\d{{1,2}})[,\s]+(\d{{4}})\b", re.I)
# Also dash-separated: GoDigit "07-Dec-2024", Bajaj "22-November-2019"
_DATE_WORD_DMY = re.compile(rf"\b(\d{{1,2}})[\s\-]+({_MONTH_PAT})[,.\s\-]+(\d{{4}})\b", re.I)


_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?:T|\b)")


def _parse_date_str(s: str) -> str | None:
    """Return the first date found in *s* as DD/MM/YYYY, or None."""
    # SBI: "Policy Period : 2026-06-11T00:00:00 to 2027-06-10T23:59:59"
    m = _DATE_ISO.search(s)
    if m:
        y, mo, d = m.groups()
        return f"{d}/{mo}/{y}"
    m = _DATE_NUMERIC.search(s)
    if m:
        d, mo, y = m.groups()
        y = "20" + y if len(y) == 2 else y
        return f"{d.zfill(2)}/{mo.zfill(2)}/{y}"
    m = _DATE_WORD_MDY.search(s)
    if m:
        month, d, y = m.groups()
        mo = _MONTH_MAP.get(month[:3].lower(), "??")
        return f"{d.zfill(2)}/{mo}/{y}"
    m = _DATE_WORD_DMY.search(s)
    if m:
        d, month, y = m.groups()
        mo = _MONTH_MAP.get(month[:3].lower(), "??")
        return f"{d.zfill(2)}/{mo}/{y}"
    return None


# ─── KV dict from lines ───────────────────────────────────────────────────────

def _build_kv(lines: list[str]) -> dict[str, str]:
    kv: dict[str, str] = {}
    n = len(lines)
    for i, line in enumerate(lines):
        # TATA AIG 3-line pattern: "Label\n:\nValue" — must be checked FIRST
        # because a bare ":" also satisfies '":" in line' below
        if line.strip() == ":":
            if i > 0 and i + 1 < n:
                label = _norm(lines[i - 1].strip())
                value = _clean(lines[i + 1])
                if label and value and len(label) < 80:
                    kv[label] = value
        elif ":" in line:
            parts = line.split(":", 1)
            label = _norm(parts[0].strip())
            value = _clean(parts[1].strip())
            if label and len(label) < 80:
                if value:
                    kv[label] = value
                elif i + 1 < n:
                    # Value on next line (e.g. "Client Name:\n Vijaykumar Bandi")
                    nv = _clean(lines[i + 1])
                    if nv and ":" not in lines[i + 1]:
                        kv[label] = nv
        else:
            m = re.match(r"^(.+?)\s{3,}(.+)$", line)
            if m:
                label = _norm(m.group(1).strip())
                value = _clean(m.group(2).strip())
                if label and value:
                    kv[label] = value
    return kv


def _kv_lookup(kv: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        # exact match
        if key in kv:
            return kv[key]
        # substring match only for labels ≥5 chars (avoids "a"⊂"clientname" false hits)
        for k, v in kv.items():
            if len(k) >= 5 and len(key) >= 5:
                if key in k or k in key:
                    return v
    return None


# ─── field extractors ─────────────────────────────────────────────────────────

def _detect_insurer(text: str) -> str:
    # Quotes and policies also name the *previous* insurer ("Previous Insurer: TATA
    # AIG"), so the first catalogue entry found is not the issuer. The issuer is named
    # most often (header, footer, T&C); ties go to the earliest mention.
    t = text.lower()
    found = {}
    for name, patterns in KNOWN_INSURERS:
        starts = {m.start() for p in patterns for m in re.finditer(p, t)}  # set: overlapping patterns count once
        if starts:
            found[name] = (len(starts), -min(starts))
    return max(found, key=found.get) if found else "N/A"


def _detect_plan_coverage(text: str) -> str:
    t = text.lower()
    # Checked first: OD-only documents still mention "package policy" in
    # boilerplate (GoDigit voluntary-deductible text), so a comprehensive match
    # alone is not proof. These phrases only appear on stand-alone OD covers.
    if re.search(
        r"stand[\s\-]*alone\s+own\s+damage|stand[\s\-]*alone\s+od\b|\bsaod\b"
        r"|own\s+damage\s+only|\bod\s+only\b"
        r"|1\s*years?\s*od\s*\+\s*0\s*years?\b",          # ICICI: "Tenure 1 year OD + 0 year TP"
        t,
    ):
        return "Own Damage Only"
    if re.search(r"\bcomprehensive\b|\bpackage\s+policy\b|\bod\s*\+\s*tp\b", t):
        return "Comprehensive (Own Damage + Third Party Liability)"
    if re.search(
        r"(?:four|two|two)\s+wheeler\s+package|private\s+car\s+package"
        r"|motor\s+package|bundled\s+policy",
        t,
    ):
        return "Comprehensive (Own Damage + Third Party Liability)"
    if re.search(r"own\s+damage\s+only|standalone\s+od|\bsaod\b", t):
        return "Own Damage Only"
    if re.search(r"third\s+party\s+only|tp\s+only|\bliability\s+only\b", t):
        return "Third Party Only"
    return "N/A"


# Prefix must be a real state/UT code, else dates like "ON 01-OCT-2022" pass as a registration.
_STATE_CODES = ("AN|AP|AR|AS|BR|CG|CH|DD|DL|DN|GA|GJ|HP|HR|JH|JK|KA|KL|LA|LD|MH|ML|MN|MP|MZ"
                "|NL|OD|OR|PB|PY|RJ|SK|TN|TR|TS|UA|UK|UP|WB")
_VEH_REG = re.compile(rf"\b((?:{_STATE_CODES})[\s\-]?\d{{2}}[\s\-]?[A-Z]{{1,3}}[\s\-]?\d{{1,4}})\b")
_CIN     = re.compile(r"\b[A-Z]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b")


def _find_registration(full_text: str, kv: dict[str, str]) -> str:
    val = _kv_lookup(kv,
        "vehicleregistrationno", "vehicleregno", "registrationno",
        "vehicleno", "regnno", "regnumber", "vehicleregistrationnumber",
        "registrationmark",
    )
    if val:
        val = _CIN.sub("", val).strip()
        m = _VEH_REG.search(val)
        if m:
            return _clean(m.group(1))

    for line in full_text.splitlines():
        if _CIN.search(line):
            continue
        m = _VEH_REG.search(line)
        if m:
            return _clean(m.group(1))
    return "N/A"


def _find_amount(
    lines: list[str],
    table_rows: list[list[str]],
    primary_patterns: list[str],
    fallback_patterns: list[str],
    min_value: float = 100.0,
    search_window: int = 4,
) -> float | None:
    NUMBER_RE = re.compile(r"[\d,]+(?:\.\d{1,2})?")
    CURRENCY  = re.compile(r"(?:rs\.?|inr|₹)\s*", re.I)

    def _nums(text: str) -> list[float]:
        text = CURRENCY.sub("", text)
        out = []
        for n in NUMBER_RE.findall(text):
            v = _parse_number(n)
            if v and v >= min_value:
                out.append(v)
        return out

    for pat_list in [primary_patterns, fallback_patterns]:
        for pat in pat_list:
            compiled = re.compile(pat, re.I)
            for i, line in enumerate(lines):
                m = compiled.search(line)
                if m:
                    # Search text AFTER the match first (avoids picking up
                    # numbers that appear before the label on the same line,
                    # e.g. "Net Premium 75442 Total Premium 89022")
                    after = line[m.end():]
                    after_nums = _nums(after)
                    if after_nums:
                        return after_nums[0]
                    # Fallback: wider window including subsequent lines
                    snippet = " ".join(lines[i+1:i+search_window])
                    nums = _nums(snippet)
                    if nums:
                        return nums[0]
            for row in table_rows:
                for ci, cell in enumerate(row):
                    if compiled.search(cell):
                        rest = " ".join(row[ci+1:])
                        nums = _nums(rest)
                        if nums:
                            return nums[0]
    return None


# ─── layout-aware lookups ─────────────────────────────────────────────────────
# Many quotes print a row of labels with the values in the row underneath
# (Tata vehicle details, SBI vehicle + premium summary, Bajaj vehicle block).
# Line-by-line reading separates labels from values, so read the tables too.

def _header_row_pairs(tables: list[list[list[str]]]) -> list[tuple[str, str]]:
    pairs = []
    for tbl in tables:
        for r in range(len(tbl) - 1):
            head, vals = tbl[r], tbl[r + 1]
            labels = [(i, c) for i, c in enumerate(head)
                      if c and re.search(r"[A-Za-z]{3}", c) and not re.search(r"\d{4}", c)]
            if len(labels) < 2:
                continue
            for i, lab in labels:
                if i < len(vals) and vals[i] and _norm(vals[i]) != _norm(lab):
                    pairs.append((_clean(lab), _clean(vals[i])))
    return pairs


def _pair_lookup(pairs: list[tuple[str, str]], pattern: str, valid=None) -> str | None:
    rx = re.compile(pattern, re.I)
    for lab, val in pairs:
        if rx.search(lab) and (valid is None or valid(val)):
            return val
    return None


def _next_line_value(lines: list[str], label_pattern: str) -> str | None:
    """Value printed on the line after a line holding only its label
    (GoDigit: "Make" ⏎ "BMW", Bajaj: "Customer Name" ⏎ "VIVIAN PHILIP LEWIS")."""
    rx = re.compile(label_pattern, re.I)
    for i, line in enumerate(lines[:-1]):
        if rx.fullmatch(line.strip()):
            # A wrapped label ("Model/Vehicle Variant (Sub-" ⏎ "Type)") ends on the next line.
            j = i + 2 if line.count("(") > line.count(")") else i + 1
            return _clean(lines[j]) if j < len(lines) else None
    return None


_MODEL_REJECT = re.compile(
    r"insurance|agent|details|fuel|engine|chass?is|hire|reward|trailer|registration|\bno\.?\s*$"
    r"|\bidv\b|premium|cubic|seating|address|location|\byear\b|\bmodel\b|\bmake\b"
    r"|cng|lpg|electrical|^\W*no\W*$|^[\d\W]+$",
    re.I,
)


def _valid_model(s: str | None) -> bool:
    if not s:
        return False
    s = _clean(s)
    return (2 <= len(s) <= 80 and re.search(r"[A-Za-z]{2}", s) is not None
            and not _MODEL_REJECT.search(s) and _detect_insurer(s) == "N/A")


def _find_vehicle_model(pairs, kv, lines) -> str:
    make = model = variant = None
    # 1. header-row tables (Tata "Make, Model & Variant"; SBI MAKE / MODEL)
    make = _pair_lookup(pairs, r"^(?:vehicle\s+)?make$|^manufacturer$", _valid_model)
    model = _pair_lookup(pairs, r"model", _valid_model)
    variant = _pair_lookup(pairs, r"variant|sub[\s\-]*type", _valid_model)
    # 2. label line followed by its value (GoDigit)
    make = make or _next_line_value(lines, r"(?:vehicle\s+)?make")
    model = model or _next_line_value(lines, r"model\s*/?\s*vehicle\s+variant.*|(?:vehicle\s+)?model")
    # 3. ICICI (OCR merges two columns): "Manufacturer - BMW X3 XDRIVE Insured declared ..."
    if not model:
        for i, line in enumerate(lines):
            m = re.match(r"manufacturer\s*[-:]?\s*(.+?)(?:\s+insured\s+declared.*)?$", line.strip(), re.I)
            if m:
                model = m.group(1)
                if i + 1 < len(lines):
                    m2 = re.match(r"model\s+(.+?)(?:\s+value\s*\(idv\).*)?$", lines[i + 1].strip(), re.I)
                    if m2:
                        model = f"{model} {m2.group(1)}"
                break
    make = make if _valid_model(make) else None
    model = model if _valid_model(model) else None
    variant = variant if _valid_model(variant) else None
    if model:
        if variant and variant.lower() != model.lower():
            if variant.lower().startswith(model.split()[0].lower()):
                model = variant                       # Bajaj: "X3 Series" + "X3 xDrive 20d"
            elif variant.lower() not in model.lower():
                model = f"{model} {variant}"
        if make and make.lower() not in model.lower():
            model = f"{make} {model}"
        return _clean(model)
    # 4. older generic key/value lookup, validated
    val = _kv_lookup(kv,
        "manufacturemodel", "makemodel", "makemodelvariant", "vehiclemodel", "makeofvehicle",
        "vehiclemakemodel", "modeldescription", "vehicledescription", "carmake", "carmodel",
    )
    if _valid_model(val):
        return _clean(re.sub(r"^[^\w]+", "", val))
    return _clean(make) if make else "N/A"


_NAME_REJECT = re.compile(
    r"clause|photograph|required|address|details|insurance|insurer|policy|premium"
    r"|broking|broker|\bsir\b|madam|customer|vehicle|number|signature|agent"
    r"|intermediary|\bdate\b|\bname\b|valid|quote|thank",
    re.I,
)


def _valid_name(s: str | None) -> bool:
    if not s or s == "N/A":
        return False
    s = _clean(s)
    return (3 <= len(s) <= 60 and not re.search(r"[^A-Za-z .&'\-]", s)
            and len(s.split()) <= 7 and not _NAME_REJECT.search(s)
            and _detect_insurer(s) == "N/A")


def _tidy_name(s: str) -> str:
    s = re.sub(r"^(?:mr|mrs|ms|miss|dr|m/s)\.?\s*", "", _clean(s), flags=re.I)
    return _clean(s)


def _find_insured_name(kv, pairs, lines, full_text) -> str:
    label = r"(?:customer|client|insured|proposer|policy\s*holder)(?:'?s)?\s*(?:full\s+)?name\s*:?"
    candidates = [
        _kv_lookup(kv,
            "clientname", "nameofinsured", "insuredname", "policyholder", "proposername",
            "nameofpolicyholder", "customersname", "customername", "nameoftheinsured",
            "namedinsured", "policyownername", "nameofproposer", "proposedinsured",
            "applicantname", "insuredfirstname", "customersfullname"),
        _next_line_value(lines, label),
        _pair_lookup(pairs, label, _valid_name),
    ]
    # GoDigit greets the customer: "Hi VIVIAN PHILIP LEWIS"
    for line in lines:
        m = re.match(r"hi[,\s]+([A-Za-z][A-Za-z .&'\-]{2,59})$", line.strip(), re.I)
        if m:
            candidates.append(m.group(1))
            break
    m = re.search(r"\bDear\s+(?:Mr\.?|Mrs\.?|Ms\.?|Dr\.?)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,3})", full_text)
    if m:
        candidates.append(m.group(1))
    for c in candidates:
        if c:
            c = _tidy_name(re.sub(r"\s+\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}.*", "", c))
            if _valid_name(c):
                return c
    return "N/A"


def _to_date(s: str | None) -> date | None:
    d = _parse_date_str(s or "")
    if not d:
        return None
    try:
        dd, mm, yy = (int(x) for x in d.split("/"))
        return date(yy, mm, dd)
    except ValueError:
        return None


def _first_date_after(lines: list[str], pattern: str, window: int = 4) -> date | None:
    rx = re.compile(pattern, re.I)
    for i, line in enumerate(lines):
        m = rx.search(line)
        if m:
            d = _to_date(" ".join([line[m.end():]] + lines[i + 1:i + window]))
            if d:
                return d
    return None


def _find_expiring_date(full_text: str, lines: list[str]) -> str:
    """Expiry date of the customer's CURRENT policy.

    Quotes describe the NEW policy, so its start date minus one day is the
    current policy's expiry (ICICI "Policy Start Date 07/12/2024" → 06/12/2024).
    A policy document's own end date is the expiry."""
    fmt = lambda d: d.strftime("%d/%m/%Y")
    explicit = _first_date_after(lines,
        r"(?:previous|prev\.?|existing|current|old)\s+policy\s+(?:expiry|end|expiring|to)\s*(?:date)?")
    if explicit:
        return fmt(explicit)
    is_quote = re.search(r"\bquot(?:e|ation)", full_text[:3000], re.I) is not None
    start_pats = [r"policy\s+start\s+date", r"inception\s+date", r"risk\s+start\s+date",
                  r"period\s+for\s+own\s+damage\s+cover", r"period\s+for\s+third\s+party",
                  r"policy\s+period", r"period\s+of\s+insurance", r"cover\s+start\s+date"]
    end_pats = [r"policy\s+end\s+date", r"policy\s+expiry\s+date", r"\bexpiry\s+date",
                r"policy\s+to\s+date", r"period\s+of\s+insurance.*?\bto\b", r"policy\s+period.*?\bto\b"]
    if is_quote:
        for pat in start_pats:
            d = _first_date_after(lines, pat)
            if d:
                return fmt(d - timedelta(days=1))
        # Labels can sit far from their values (GoDigit prints the period dates
        # in a separate block), but a policy period is unmistakable: a start
        # date followed later by the same date next year minus one day.
        seen = [d for d in (_to_date(l) for l in lines) if d]
        for i, start in enumerate(seen):
            try:
                end = start.replace(year=start.year + 1) - timedelta(days=1)
            except ValueError:
                end = start.replace(year=start.year + 1, day=28)
            if end in seen[i + 1:]:
                return fmt(start - timedelta(days=1))
        for pat in end_pats:
            d = _first_date_after(lines, pat)
            if d:
                try:
                    return fmt(d.replace(year=d.year - 1))
                except ValueError:                         # 29 Feb
                    return fmt(d.replace(year=d.year - 1, day=28))
    else:
        for pat in end_pats:
            d = _first_date_after(lines, pat)
            if d:
                return fmt(d)
    return "N/A"


_LABEL_LINE = re.compile(r"[A-Za-z]{3,}")
_CURRENCY_TOKENS = re.compile(r"rs\.?|inr|₹|\(`\)|`|\(\s*\)", re.I)


def _find_premium(lines, plumber_lines, table_rows, pairs,
                  primary_patterns, fallback_patterns, min_value=1000.0):
    """Like _find_amount, but checks the most reliable layouts first:
    1. label and amount on the same line (pdfplumber keeps GoDigit's
       "Final Premium (`) 102181.18" together; PyMuPDF splits it),
    2. label in a table header row with the amount underneath (SBI),
    3. label cell followed by amount cells in a table row,
    4. amount on the next few lines, stopping at the next label. Without the
       stop, Tata's "Total Premium" section heading picked up the pre-GST
       "NET PREMIUM" printed beneath it."""
    number_re = re.compile(r"[\d,]+(?:\.\d{1,2})?")

    def nums(text):
        out = []
        for n in number_re.findall(_CURRENCY_TOKENS.sub(" ", text)):
            v = _parse_number(n)
            if v and v >= min_value:
                out.append(v)
        return out

    for pat_list in (primary_patterns, fallback_patterns):
        for pat in pat_list:
            rx = re.compile(pat, re.I)
            for src in (plumber_lines, lines):
                for line in src:
                    m = rx.search(line)
                    if m:
                        found = nums(line[m.end():])
                        if found:
                            return found[0]
            for lab, val in pairs:
                if rx.search(lab):
                    found = nums(val)
                    if found:
                        return found[0]
            for row in table_rows:
                for ci, cell in enumerate(row):
                    if rx.search(cell):
                        found = nums(" ".join(row[ci + 1:]))
                        if found:
                            return found[0]
            for i, line in enumerate(lines):
                if rx.search(line):
                    for nxt in lines[i + 1:i + 4]:
                        if _LABEL_LINE.search(_CURRENCY_TOKENS.sub(" ", nxt)):
                            break
                        found = nums(nxt)
                        if found:
                            return found[0]
    return None


# ─── add-on section isolation ─────────────────────────────────────────────────

_SECTION_START = re.compile(
    # Not "Total Premium with Addon": ICICI prints that total after the add-on list.
    r"(?<!with\s)(?:"
    # Standard headers
    r"add[\s\-]*on[s]?\s*(?:opted|covered|selected|availed|details?|list|schedule|covers?|premium)?|"
    r"optional\s+(?:covers?|benefits?)|"
    r"endorsement\s+(?:details?|schedule)|"
    r"selected\s+add[\s\-]*on[s]?|"
    r"additional\s+(?:covers?|benefits?)|"
    # TATA AIG: "Section - I ADD ON COVERS(C)"
    r"section\s*[-–]\s*i\s+add|"
    r"add\s*on\s*covers?\s*\(?[a-z]\)?|"
    # ICICI: "Own Damage- Add-on Covers"  (soft hyphens already removed)
    r"own\s+damage\s*.*\s*add\s*on|"
    r"third\s+party\s*.*\s*add\s*on|"
    # Bajaj: "Add-on Description"
    r"add[\s\-]*on\s+description|"
    # Zuno: "Add ons" as section header
    r"^add\s+ons?\s*$"
    r")",
    re.IGNORECASE | re.MULTILINE,
)

_SECTION_END = re.compile(
    r"(?:terms\s+and\s+conditions|signature|declaration|claim\s+procedure|"
    r"policy\s+wording|general\s+exclusion|important\s+notice|"
    r"important\s+note|note\s*:|disclaimer|"
    r"for\s+quote\s+purposes\s+only|"
    r"all\s+about\s+your\s+money)",     # Go Digit — ends section before premium table
    re.IGNORECASE,
)


def _isolate_addon_section(full_text: str) -> str:
    m = _SECTION_START.search(full_text)
    if not m:
        return ""
    end_m = _SECTION_END.search(full_text, m.end())
    end = end_m.start() if end_m else min(m.start() + 5000, len(full_text))
    section = full_text[m.start():end]
    # If the section start fired on a summary line (e.g. "Total Premium with Addon")
    # rather than a real add-on header, the captured section will be tiny. Fall back
    # to full text so add-on items before the spurious match are still scanned.
    if len(section) < 300:
        return ""
    return section


# ─── Bajaj plan-name → add-on mapping ────────────────────────────────────────
# Bajaj bundles add-ons into named packages. When a Plan Name is present we can
# infer the exact add-on set without relying on keyword scanning (which would
# fire on the full package catalogue printed in every Bajaj quote).
# List is sorted longest-first so "daw+" is always tested before "daw".

_BAJAJ_PLAN_ADDONS: list[tuple[str, list[str]]] = sorted([
    ("eco assure repair protection", [
        "Road Side Assistance", "Engine Protection", "EV Battery Protection",
        "Consumables Cover", "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure drivesmart prestige", [
        "Road Side Assistance", "Nil Depreciation", "Engine Protection",
        "Daily Allowance", "Passenger PA Cover",
        "Key Replacement", "Personal Belongings Cover", "Consumables Cover",
    ]),
    ("drive assure drivesmart premium", [
        "Road Side Assistance", "Nil Depreciation", "Engine Protection",
        "Passenger PA Cover", "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure drivesmart classic", [
        "Road Side Assistance", "Passenger PA Cover",
        "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure economy plus", [
        "Road Side Assistance", "Nil Depreciation", "Engine Protection",
        "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure welcome plus", [
        "Road Side Assistance", "Nil Depreciation",
        "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure prime plus", [
        "Road Side Assistance", "Key Replacement", "Personal Belongings Cover",
    ]),
    ("drive assure economy", [
        "Road Side Assistance", "Nil Depreciation", "Engine Protection",
    ]),
    ("drive assure welcome", [
        "Road Side Assistance", "Nil Depreciation",
    ]),
    ("dae+", [
        "Road Side Assistance", "Nil Depreciation", "Engine Protection",
        "Key Replacement", "Personal Belongings Cover",
    ]),
    ("daw+", [
        "Road Side Assistance", "Nil Depreciation",
        "Key Replacement", "Personal Belongings Cover",
    ]),
    ("dae", ["Road Side Assistance", "Nil Depreciation", "Engine Protection"]),
    ("daw", ["Road Side Assistance", "Nil Depreciation"]),
], key=lambda x: len(x[0]), reverse=True)

# Top-up cover text fragment → canonical add-on key
_BAJAJ_TOPUP_MAP: list[tuple[str, str]] = [
    ("consumable",          "Consumables Cover"),
    ("vehicle replacement", "Car Replacement"),
    ("conveyance",          "Daily Allowance"),
    ("accident shield",     "Passenger PA Cover"),
    ("depreciation",        "Nil Depreciation"),
    ("engine",              "Engine Protection"),
    ("tyre",                "Tyre Protection"),
    ("ncb",                 "NCB Protection"),
    ("return to invoice",   "Return To Invoice"),
    ("rpi",                 "Return To Invoice"),
    ("key",                 "Key Replacement"),
]

_BAJAJ_TOPUP_LINE = re.compile(
    r"top[\s\-]*up\s+cover\s*\d*\s*[:.]?\s*(.+)", re.IGNORECASE
)


def _apply_bajaj_plan_addons(plan_name: str, full_text: str, addons: dict[str, str]) -> None:
    """Set add-ons from Bajaj's "Plan Name" line, which names the chosen package
    and any chosen top-up covers, before or after it:
        "Consumable Expeness ,Drive Assure Welcome ,"
        "Drive Assure Economy Plus and Consumable Expeness"
    The "Top up Covers Details:" block further down is the same catalogue on
    every Bajaj quote, so it must not count as chosen covers."""
    # "DRIVE ASSURE - ECONOMY" and "Drive Assure Economy" are the same package
    plan_lower = re.sub(r"[^a-z0-9+]+", " ", plan_name.lower()).strip()

    for key, addon_list in _BAJAJ_PLAN_ADDONS:
        if key in plan_lower:
            for addon in addon_list:
                addons[addon] = "Yes"
            break
    for fragment, addon in _BAJAJ_TOPUP_MAP:
        if fragment in plan_lower:
            addons[addon] = "Yes"

    # "Top up Cover N: <cover>" outside the catalogue (inline or on the next line)
    _topup_header = re.compile(r"top[\s\-]*up\s+cover\s*\d*\s*[:.]\s*$", re.I)
    text_lines = full_text.splitlines()
    in_catalogue = False
    for i, line in enumerate(text_lines):
        stripped = line.strip()
        if re.search(r"top[\s\-]*up\s+covers?\s+details", stripped, re.I):
            in_catalogue = True
            continue
        if in_catalogue:
            # Not "For help...": that page footer can fall inside the catalogue.
            if re.search(r"important\s+notes?", stripped, re.I):
                in_catalogue = False
            continue
        m = _BAJAJ_TOPUP_LINE.match(stripped)
        if m:
            cover_text = m.group(1).lower()
        elif _topup_header.match(stripped) and i + 1 < len(text_lines):
            cover_text = text_lines[i + 1].strip().lower()
        else:
            continue
        for fragment, addon in _BAJAJ_TOPUP_MAP:
            if fragment in cover_text:
                addons[addon] = "Yes"
                break


# ─── add-on detection ─────────────────────────────────────────────────────────

def _detect_addons(
    full_text: str,
    lines: list[str],
    table_rows: list[list[str]],
) -> tuple[dict[str, str], list[str]]:

    results: dict[str, str] = {name: "No" for name in ADDON_TERMS}
    extras:  list[str] = []

    addon_section = _isolate_addon_section(full_text)
    search_text   = addon_section if addon_section else full_text

    def _negated(m: re.Match, text: str) -> bool:
        # 50-char window avoids false negation from unrelated "Not Applicable"
        # text that appears in adjacent columns/fields (e.g. Hypothecation details)
        ctx = text[max(0, m.start()-40): min(len(text), m.end()+50)]
        return bool(_NEGATION.search(ctx))

    # ── Pass 1: keyword presence in add-on section ────────────────────────────
    for name, pattern in _ADDON_COMPILED.items():
        # PA and Legal Liability appear in Liability section → always search full text
        scope = full_text if name in _FULLTEXT_ADDONS else search_text
        m = pattern.search(scope)
        if m and not _negated(m, scope):
            results[name] = "Yes"

    # ── Pass 2: table rows with explicit Yes/No ───────────────────────────────
    all_rows = list(table_rows)
    for line in lines:
        if "|" in line:
            all_rows.append([c.strip() for c in line.split("|") if c.strip()])

    for row in all_rows:
        row_joined = " ".join(row)
        for name, pattern in _ADDON_COMPILED.items():
            if pattern.search(row_joined):
                for ci, cell in enumerate(row):
                    if pattern.search(cell):
                        rest = " ".join(row[ci+1:])
                        if _YES_RE.search(rest):
                            results[name] = "Yes"
                        elif _NO_RE.search(rest):
                            results[name] = "No"
                        break

    # ── Pass 3: line-by-line explicit Yes/No ──────────────────────────────────
    for line in lines:
        for name, pattern in _ADDON_COMPILED.items():
            m = pattern.search(line)
            if m:
                after = line[m.end():]
                if _YES_RE.search(after):
                    results[name] = "Yes"
                elif _NO_RE.search(after):
                    results[name] = "No"

    # ── Pass 4: unknown add-on candidates ────────────────────────────────────
    section_lines = (addon_section or full_text).splitlines()
    for line in section_lines:
        line_s = line.strip()
        if not line_s or len(line_s) < 4 or len(line_s) > 80:
            continue
        matched_known = any(p.search(line_s) for p in _ADDON_COMPILED.values())
        if matched_known:
            continue
        if _ADDON_SIGNAL.search(line_s):
            clean = re.sub(r"^[\s\d\.\-\*\•]+", "", line_s).strip()
            if clean and clean not in extras:
                extras.append(clean)

    return results, extras


# ─── Royal Sundaram multi-plan resolver ──────────────────────────────────────
# RS comparison quotes list Plan A / B / C as side-by-side columns. The add-on
# names are all bundled into one multi-line table cell; subsequent empty-label
# rows carry the per-plan values.  We detect the selected plan, find its column,
# and use the column values to decide which add-ons are active.

_RS_ADDON_NAMES: list[tuple[str, str]] = [
    (r"depreciation\s*waiver",              "Nil Depreciation"),
    (r"windshield\s*glass",                  "Glass Cover"),
    (r"facilities\s*in\s*lieu\s*of\s*spare", "Car Replacement"),
    (r"full\s*invoice\s*price",              "Return To Invoice"),
    (r"loss\s*of\s*baggage",                 "Personal Belongings Cover"),
    (r"ncb\s*protector",                     "NCB Protection"),
    (r"aggravation\s*cover",                 "Engine Protection"),
    (r"key\s*replacement",                   "Key Replacement"),
    (r"tyre\s*cover",                        "Tyre Protection"),
    (r"roadside\s*assistance",               "Road Side Assistance"),
    (r"smart\s*save\s*pro",                  "Smart Assistance"),
    (r"hybrid\s*electric\s*car\s*shield",    "EV Battery Protection"),
    (r"consumables",                         "Consumables Cover"),
    (r"smart\s*use",                         None),   # pay-as-you-drive; ignore
]


def _rs_resolve_plan(
    lines: list[str],
    table_rows: list[list[str]],
    addons: dict[str, str],
) -> float | None:
    """
    Detect the selected Royal Sundaram plan (A/B/C), find its column in the
    premium table, mark add-ons accordingly.  Returns the selected plan's total
    premium (float) if found, else None (caller keeps existing premium value).
    """
    # 1. Detect selected plan from consecutive lines "Plan" → "Plan C"
    selected_plan: str | None = None
    for i, line in enumerate(lines):
        if re.search(r"^plan$", line.strip(), re.I) and i + 1 < len(lines):
            m = re.match(r"plan\s+([abc])\b", lines[i + 1].strip(), re.I)
            if m:
                selected_plan = m.group(1).upper()
                break

    if not selected_plan:
        return None

    # 2. Find the column index for the selected plan in the header row
    #    Header looks like: [..., 'PlanA', ..., 'PlanB', ..., 'PlanC\n(Recommended)']
    plan_col: int | None = None
    for row in table_rows:
        for ci, cell in enumerate(row):
            cell_norm = re.sub(r"\s+", "", cell).upper()
            if re.match(rf"PLAN{selected_plan}\b", cell_norm):
                plan_col = ci
                break
        if plan_col is not None:
            break

    if plan_col is None:
        return None

    def _cell_val(row: list[str], col: int) -> float:
        if col < len(row):
            raw = re.sub(r"[^\d.]", "", row[col].replace(",", ""))
            try:
                v = float(raw)
                return v if v > 0 else 0.0
            except ValueError:
                return 0.0
        return 0.0

    # 3. Find the big multi-line add-on names row (contains "depreciation waiver")
    addon_row_idx: int | None = None
    for ri, row in enumerate(table_rows):
        if row and re.search(r"depreciation\s*waiver", row[0], re.I):
            addon_row_idx = ri
            break

    # 4. Reset all add-ons, then set from selected plan column
    for k in addons:
        addons[k] = "No"

    if addon_row_idx is not None:
        big_row = table_rows[addon_row_idx]
        addon_name_lines = [ln for ln in big_row[0].split("\n") if ln.strip()]

        # Values: item 1 is in big_row itself; items 2-N are in the next rows
        value_rows = [big_row]
        ri = addon_row_idx + 1
        while ri < len(table_rows):
            r = table_rows[ri]
            # Stop at rows that have label text (section totals, liability header)
            if r[0].strip():
                break
            value_rows.append(r)
            ri += 1

        for idx, name_cell in enumerate(addon_name_lines):
            if idx >= len(value_rows):
                break
            val = _cell_val(value_rows[idx], plan_col)
            if val > 0:
                for term_re, addon_key in _RS_ADDON_NAMES:
                    if addon_key and re.search(term_re, name_cell, re.I):
                        addons[addon_key] = "Yes"
                        break

    # 5. PA Cover for Owner Driver — in the liability block
    #    Header cell contains "Under Section III (Owner Driver)"; it's the 2nd
    #    value row after the "Personal Accident Benefits" header row.
    pa_header_idx: int | None = None
    for ri, row in enumerate(table_rows):
        if row and re.search(r"personal\s*accident\s*benefits", row[0], re.I):
            pa_header_idx = ri
            break

    if pa_header_idx is not None:
        # The header cell lists items a) b) c) … inline. Collect value rows by
        # skipping any all-empty rows immediately after the header (gap rows).
        header_cell = table_rows[pa_header_idx][0]
        items = re.findall(r"[a-z]\)", header_cell)

        # Gather value rows: skip rows where plan_col has no value at all
        val_rows: list[list[str]] = []
        for _ri in range(pa_header_idx + 1, len(table_rows)):
            r = table_rows[_ri]
            if r[0].strip():
                break  # hit a new labelled section
            # Only count rows that have at least one non-empty cell beyond col 0
            if any(c.strip() for c in r[1:]):
                val_rows.append(r)
            if len(val_rows) >= len(items):
                break

        b_idx = next((i for i, t in enumerate(items) if t == "b)"), None)
        if b_idx is not None and b_idx < len(val_rows):
            if _cell_val(val_rows[b_idx], plan_col) > 0:
                addons["Personal Accident (Owner Driver)"] = "Yes"
        e_idx = next((i for i, t in enumerate(items) if t == "e)"), None)
        if e_idx is not None and e_idx < len(val_rows):
            if _cell_val(val_rows[e_idx], plan_col) > 0:
                addons["Legal Liability to Paid Driver"] = "Yes"

    # 6. Return the selected plan's total premium.
    # The "TOTAL PREMIUM PAYABLE" row may use a compact 4-column layout
    # [label, PlanA, PlanB, PlanC] rather than the 13-column add-on layout.
    plan_order = {"A": 1, "B": 2, "C": 3}
    compact_col = plan_order.get(selected_plan, 3)
    for row in table_rows:
        if row and re.search(r"total\s*premium\s*payable", row[0], re.I):
            # Try compact layout first (4 cols), then full-width layout
            for col_try in (compact_col, plan_col):
                val = _cell_val(row, col_try)
                if val > 1000:
                    return val

    return None


# ─── public entry point ───────────────────────────────────────────────────────

_FILENAME_BRANDS = [
    ("icici", "ICICI Lombard"), ("tata", "TATA AIG"), ("bajaj", "Bajaj Allianz"),
    ("digit", "Go Digit"), ("hdfc", "HDFC ERGO"), ("sbi", "SBI General"),
    ("royal", "Royal Sundaram"), ("iffco", "IFFCO Tokio"), ("new india", "New India Assurance"),
    ("newindia", "New India Assurance"), ("zuno", "Zuno"), ("acko", "Acko"), ("akco", "Acko"),
    ("reliance", "Reliance General"), ("chola", "Chola MS"), ("future", "Future Generali"),
    ("magma", "Magma HDI"), ("shriram", "Shriram"), ("sompo", "Universal Sompo"),
    ("national", "National Insurance"), ("oriental", "Oriental Insurance"), ("navi", "Navi"),
    ("liberty", "Liberty General"), ("indusind", "IndusInd"),
]


def extract_policy_data(path: str, filename: str | None = None) -> dict:
    """*filename*: the name the user gave the file, used as a last resort to
    identify the insurer when the PDF only shows it as a logo image."""
    # ── Image file support (PNG, JPG, etc.) ──────────────────────────────────
    ext = _os.path.splitext(path)[1].lower()
    if ext in ('.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.tif'):
        full_text, lines = _ocr_image(path)
        if not full_text.strip():
            raise ValueError("No text extracted from image — check Tesseract is installed.")
        full_text_py = full_text
        plumber      = ""
        tables       = []
        table_rows   = []
    else:
        full_text_py, lines_py = _pymupdf_lines(path)
        with fitz.open(path) as doc_tmp:
            num_pages = doc_tmp.page_count

        # ── OCR for image-based PDFs ───────────────────────────────────────
        # Decided from PyMuPDF's text: pdfplumber reads the same text layer, so
        # on a scanned PDF parsing it too only costs time.
        ocr_text, ocr_lines = "", []
        if _text_is_sparse(full_text_py, lines_py, num_pages):
            ocr_text, ocr_lines = _ocr_pdf(path)

        if ocr_text.strip():
            full_text, lines, plumber, tables = ocr_text, ocr_lines, "", []
        else:
            plumber_path, plumber_tmp = _plumber_readable_copy(path)
            try:
                plumber, tables = _plumber_extract(plumber_path) if plumber_path else ("", [])
            finally:
                if plumber_tmp:
                    try:
                        _os.remove(plumber_tmp)
                    except OSError:
                        pass

            # Full text: use whichever is richer (pdfplumber captures layout text better)
            full_text = plumber if len(plumber) > len(full_text_py) else full_text_py

            # Lines: ALWAYS use PyMuPDF — pdfplumber layout mode merges table columns
            # onto one line, causing false Yes/No matches and wrong KV field values.
            lines = lines_py if lines_py else [l for l in plumber.splitlines() if l.strip()]
        table_rows = [row for table in tables for row in table]

        if not full_text.strip():
            raise ValueError("No text extracted — PDF may be scanned/image-only and Tesseract is not installed.")

    kv = _build_kv(lines)
    pairs = _header_row_pairs(tables)
    for row in table_rows:
        # Process every adjacent pair of columns so 4-column layouts
        # (col0=key, col1=val, col2=key, col3=val) are fully captured.
        for j in range(0, len(row) - 1, 2):
            label = _norm(row[j].rstrip(":"))
            value = _clean(row[j + 1])
            if label and value:
                kv.setdefault(label, value)

    # ── header fields ─────────────────────────────────────────────────────────
    vehicle_model = _find_vehicle_model(pairs, kv, lines)
    insured_name  = _find_insured_name(kv, pairs, lines, full_text)

    registration_number = _find_registration(full_text, kv)
    expiry_date         = _find_expiring_date(full_text, lines)
    # Pdfplumber sometimes merges words without spaces ("RoyalSundaram"), so
    # always check the PyMuPDF text as a fallback for insurer detection.
    insurer             = _detect_insurer(full_text)
    if insurer == "N/A":
        insurer = _detect_insurer(full_text_py)
    if insurer == "N/A":
        # Last resort: the file name (staff name files "ICICI Quote.pdf" etc.)
        _fname = (filename or _os.path.basename(path)).lower()
        for _ins_name, _ins_pats in KNOWN_INSURERS:
            if any(re.search(p, _fname, re.I) for p in _ins_pats):
                insurer = _ins_name
                break
        else:
            for _word, _ins_name in _FILENAME_BRANDS:
                if _word in _fname:
                    insurer = _ins_name
                    break
    plan_coverage       = _detect_plan_coverage(full_text)

    # ── IDV — require large value (car IDVs are typically > 1 lakh) ──────────
    # Wide window (10 lines) handles multi-column tables where IDV header and
    # value land on separate lines (TATA AIG layout).
    idv = _find_amount(lines, table_rows,
        primary_patterns=[
            r"total\s+idv\b",
            r"insured\s+declared\s+value\s*\(?idv\)?",
            r"\bidv\s+of\s+vehicle\b",
            # ICICI OCR layout: "Insured declared Rs/₹/2 4855218" (₹ may OCR as digit)
            r"insured\s+declared\s+(?:rs\.?|inr|₹)",
            r"insured\s+declared\b",  # catch when ₹ OCRs as digit or is absent
            r"\bidv\b",
        ],
        fallback_patterns=[r"sum\s+insured\b", r"declared\s+value\b"],
        min_value=50000,
        search_window=10,   # look further ahead for table-format PDFs
    )

    # ── Premium — prefer the RSA-inclusive final total (Tata AIG pattern) ───────
    # Tata AIG PDFs show "TOTAL PREMIUM ₹X" then "Final Premium With Road Side
    # Assistance ₹Y". We want Y (the actual amount paid), so check the most
    # specific/final phrase first before falling back to bare "total premium".
    # Go Digit PDFs: "Final Premium 146967.07" appears inline only in pdfplumber
    # layout text, not in PyMuPDF lines. Include plumber lines as a fallback search
    # source so the value is found when pymupdf line-search fails.
    plumber_lines = [l.strip() for l in plumber.splitlines() if l.strip()] if plumber else []
    premium = _find_premium(lines, plumber_lines, table_rows, pairs,
        primary_patterns=[
            r"final\s+premium\s+with\s+road\s+side\s+assistance",  # Tata AIG
            r"total\s+premium\s+payable",
            r"final\s+premium\b",
            r"amount\s+payable\b",
            r"total\s+premium\b",
        ],
        fallback_patterns=[
            r"net\s+premium\s+payable",
            r"total\s+amount\s+(?:due|payable)",
            r"(?:gross|net)\s+premium(?!\s+payable)",
            r"^\s*premium\b",       # New India image: bare "PREMIUM 101685.00"
        ],
        min_value=1000,
    )

    addons, extras = _detect_addons(full_text, lines, table_rows)

    # ── Bajaj plan-based add-on resolution ───────────────────────────────────
    # Bajaj quotes print every available package in the add-on section, so the
    # keyword scanner marks everything as Yes. We override that completely:
    # reset to No, then re-derive from Plan Name + top-up cover lines only.
    if insurer == "Bajaj Allianz":
        plan_name = _kv_lookup(kv, "planname", "plan", "addoncover", "addoncoverpackage") or ""
        if not plan_name:
            # Bajaj uses "Plan Name**" (no colon) so the KV builder misses it.
            # Scan lines directly: find "Plan Name..." then take the next line.
            for _i, _line in enumerate(lines):
                if re.search(r"plan\s*name", _line.strip(), re.I) and _i + 1 < len(lines):
                    _candidate = lines[_i + 1].strip().rstrip(",").strip()
                    if _candidate:
                        plan_name = _candidate
                        break
        plan_name_clean = re.sub(r"[^a-z0-9\s]", "", plan_name.lower()).strip()
        for k in addons:
            addons[k] = "No"
        if plan_name_clean:
            _apply_bajaj_plan_addons(plan_name, full_text, addons)
        else:
            # Bajaj policy document (not a quote): add-ons listed in note
            # "Add On Includes Zero Depreciation Cover, Consumables Cover, ..."
            _note_m = re.search(r"add[\s\-]*on\s+includes?\s+", full_text, re.I)
            if _note_m:
                # Grab up to 600 chars after the marker (may span multiple OCR lines)
                _note_text = full_text[_note_m.end():_note_m.end() + 600]
                for _addon_name, _addon_pat in _ADDON_COMPILED.items():
                    if _addon_pat.search(_note_text):
                        addons[_addon_name] = "Yes"

    # ── Royal Sundaram multi-plan quote resolution ────────────────────────────
    # RS quotes show Plan A / Plan B / Plan C side-by-side in one table.
    # Generic keyword scanning fires on all three columns. Override: reset to No,
    # detect the selected plan, then read only that column's values.
    if insurer == "Royal Sundaram":
        rs_premium = _rs_resolve_plan(lines, table_rows, addons)
        if rs_premium is not None:
            premium = rs_premium

    return {
        "product":               "Motor Insurance",
        "vehicle_model":         _clean(vehicle_model),
        "policy_expiring_date":  _clean(expiry_date),
        "insured_name":          _clean(insured_name),
        "registration_number":   _clean(registration_number),
        "insurer":               insurer,
        "policy_type":           "Motor Insurance",
        "plan_coverage":         plan_coverage,
        "idv":                   idv,
        "total_premium":         premium,
        "addons":                addons,
        "extras":                extras,
    }