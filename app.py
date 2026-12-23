"""
Enquiry Triage Copilot  v4
AI reads the enquiry + customer TDCs -> rules decide the route -> engineer signs off.

One codebase, two apps (set APP_MODE in Streamlit secrets):
  demo    - public showcase: guide, fictional samples, session-only history, no rulebook
  private - password protected: full tool, permanent tracker, rulebook, real routing/charges
Confidential details (names, charges) live ONLY in the private app's secrets.
"""
import json, re, time, io, csv, uuid, hmac
from datetime import datetime
from pathlib import Path
import streamlit as st

st.set_page_config(page_title="Enquiry Triage Copilot", page_icon="🔧", layout="wide")


def secret(key, default=None):
    try:
        return st.secrets.get(key, default)
    except Exception:
        return default


MODE = str(secret("APP_MODE", "demo")).lower()
PRIVATE = MODE == "private"
DATA_FILE = Path(__file__).with_name("tracker_data.json")

# =============================================================================
# 0. PASSWORD GATE (private app only)
# =============================================================================
if PRIVATE:
    pw = secret("APP_PASSWORD", "")
    if not pw:
        st.error("Private mode needs APP_PASSWORD in secrets."); st.stop()
    if not st.session_state.get("authed"):
        st.title("🔒 Enquiry Triage Copilot")
        entered = st.text_input("Password", type="password")
        if st.button("Unlock", type="primary"):
            if hmac.compare_digest(entered, str(pw)):
                st.session_state.authed = True; st.rerun()
            else:
                st.error("Wrong password.")
        st.stop()

# =============================================================================
# 1. ROUTING TABLE  (generic defaults; real names come from private secrets)
# =============================================================================
PEOPLE_DEFAULT = {
    "SAW": "TDC - SAW wire/flux", "SMAW": "TDC - SMAW electrodes", "GMAW": "TDC - GMAW/FCAW",
    "FCAW": "TDC - GMAW/FCAW", "GTAW": "TDC - GTAW", "TDC_HEAD": "TDC Head",
    "TESTING": "Testing lab", "QUALITY": "Quality", "SALES_HEAD": "Sales Head",
}
PEOPLE = {**PEOPLE_DEFAULT, **dict(secret("people", {}) or {})}
PROCESSES = ["", "SAW", "SMAW", "GMAW", "FCAW", "GTAW"]
TDC_HEAD, TESTING, QUALITY, SALES_HEAD = (PEOPLE["TDC_HEAD"], PEOPLE["TESTING"],
                                          PEOPLE["QUALITY"], PEOPLE["SALES_HEAD"])
SALES = "Sales"
REGRET_BELOW = float(secret("REGRET_BELOW_LAKH", 5))
SOURCING_FROM = float(secret("SOURCING_FROM_LAKH", 20))
RANGE_OPTIONS = ["Not sure", "Yes", "No"]
STATUS_OPTIONS = ["To check", "Met", "Near miss", "No data", "Clear fail"]
STATUS_HELP = ("**To check** = not reviewed yet · **Met** = our data meets it · **Near miss** = we have data at a "
               "different condition · **No data** = test never done · **Clear fail** = we cannot meet it")
REQ_TYPES = ["PWHT", "Impact", "UTS", "YS", "Elongation", "Hardness", "Chemistry", "IGC",
             "Ferrite number", "Diffusible hydrogen", "Other"]
HINTS = {
    "PWHT": "e.g. data at 620°C for 1 hr", "Impact": "e.g. 47 J at -30°C", "UTS": "e.g. 550 MPa",
    "YS": "e.g. 400 MPa", "Elongation": "e.g. 22%", "Hardness": "e.g. 190 BHN", "Chemistry": "e.g. Mn 1.45%",
    "IGC": "e.g. Practice E - passed", "Ferrite number": "e.g. FN 8-12",
    "Diffusible hydrogen": "e.g. 3.5 ml/100 g", "Other": "our data",
}
TDC_WORDS = r"\b(tdc|tds|technical delivery|technical specification|purchase specification|customer specification|specification)\b"


def tdc_for(process):
    p = (process or "").upper().strip()
    return PEOPLE.get(p, TDC_HEAD) if p in PROCESSES[1:] else TDC_HEAD

# =============================================================================
# 2. TESTING CHARGES  (illustrative defaults; real chart comes from private secrets)
# =============================================================================
CHARGES_DEFAULT = {
    "Mechanical - as welded (3.1)": 15000,
    "Mechanical - after PWHT up to 10 hrs (3.1)": 20000,
    "Mechanical - after PWHT 10-20 hrs (3.1)": 30000,
    "Diffusible hydrogen - Mercury, NABL": 40000,
    "Diffusible hydrogen - Mercury, non-NABL": 10000,
    "IGC Practice A (ASTM A262)": 2000,
    "IGC Practice E (ASTM A262)": 7500,
    "IGC Practice B (ASTM A262)": 10000,
    "IGC Practice C (ASTM A262)": 15000,
    "ASTM G48 Method A": 15000,
    "ASTM G48 Method B": 15000,
    "ASTM G48 Method C": 20000,
    "ASTM G28 Method A (24 hrs)": 10000,
    "ASTM G28 Method A (120 hrs)": 15000,
    "NACE HIC (TM0284)": 40000,
    "NACE SSCC (TM0177)": 50000,
    "CTOD": 150000,
    "ASTM A923 Practice C": 10000,
    "ASTM A923 Practice A": 7500,
}
_ch = dict(secret("charges", {}) or {})
CHARGES = {k: int(v) for k, v in _ch.items()} if _ch else CHARGES_DEFAULT
CHARGES_NOTE = "" if _ch else "Illustrative charges for the demo."
THIRD_PARTY_NOTE = str(secret("THIRD_PARTY_NOTE",
                              "3.2 certificate: third-party inspection charges are extra (agency dependent)."))
AI_TEST_MAP = {
    "Diffusible hydrogen": "Diffusible hydrogen - Mercury, non-NABL",
    "Diffusible hydrogen NABL": "Diffusible hydrogen - Mercury, NABL",
    "IGC Practice A": "IGC Practice A (ASTM A262)", "IGC Practice B": "IGC Practice B (ASTM A262)",
    "IGC Practice C": "IGC Practice C (ASTM A262)", "IGC Practice E": "IGC Practice E (ASTM A262)",
    "ASTM G48 A": "ASTM G48 Method A", "ASTM G48 B": "ASTM G48 Method B", "ASTM G48 C": "ASTM G48 Method C",
    "ASTM G28 A 24h": "ASTM G28 Method A (24 hrs)", "ASTM G28 A 120h": "ASTM G28 Method A (120 hrs)",
    "NACE HIC": "NACE HIC (TM0284)", "NACE SSCC": "NACE SSCC (TM0177)", "CTOD": "CTOD",
    "ASTM A923 A": "ASTM A923 Practice A", "ASTM A923 C": "ASTM A923 Practice C",
}


def default_tests(item):
    tests, notes = [], []
    cert = str(item.get("certificate") or "")
    pwht = item.get("pwht") or {}
    if "3.1" in cert or "3.2" in cert:
        if item.get("as_welded_required") or not pwht.get("required"):
            tests.append("Mechanical - as welded (3.1)")
        if pwht.get("required"):
            try:
                hrs = float(pwht.get("hours")) if pwht.get("hours") not in (None, "") else None
            except (TypeError, ValueError):
                hrs = None
            if hrs is None:
                tests.append("Mechanical - after PWHT up to 10 hrs (3.1)")
                notes.append("PWHT hours not stated - assumed up to 10 hrs.")
            elif hrs <= 10:
                tests.append("Mechanical - after PWHT up to 10 hrs (3.1)")
            elif hrs <= 20:
                tests.append("Mechanical - after PWHT 10-20 hrs (3.1)")
            else:
                notes.append(f"PWHT {hrs:g} hrs is beyond the chart - check charge with {TESTING}.")
    for t in item.get("tests_required") or []:
        line = AI_TEST_MAP.get(t)
        if line and line not in tests:
            tests.append(line)
    if "3.2" in cert:
        notes.append(THIRD_PARTY_NOTE)
    return [t for t in tests if t in CHARGES], notes


def inr(x):
    n = str(int(x)); head, tail = n[:-3], n[-3:]
    if head:
        head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
        return f"{head},{tail}/-"
    return f"{tail}/-"


def chargeable(it):
    rows = [(t, CHARGES[t]) for t in it.get("tests", []) if t in CHARGES and t not in it.get("waived", [])]
    rows += [(o["name"], o["amount"]) for o in it.get("other_tests", []) if o.get("name")]
    return rows

# =============================================================================
# 3. RULEBOOK  (deterministic - the AI never decides)
# =============================================================================
def decide(item, ctx):
    process = item.get("process", "")

    def out(rule, route, owner, reason):
        return {"rule": rule, "route": route, "owner": owner, "reason": reason}

    if ctx.get("is_npcil"):
        if not ctx.get("tdc_attached"):
            return out("R1", "NPCIL SOP Step 1 - get customer TDS/QAP", SALES,
                       "Nuclear enquiry. SOP needs customer TDS before review.")
        return out("R1", "NPCIL SOP Step 2/3 - QAP comparison and Quality review", QUALITY,
                   "Nuclear enquiry. Follow NPCIL SOP; value rules do not apply.")

    in_range = item.get("in_range", "Not sure")
    if in_range == "No":
        pot = item.get("potential_lakh")
        if pot is None:
            return out("R3", "NOT IN RANGE - ask Sales for business potential & repeatability", SALES,
                       "Not in range. Business potential decides regret vs sourcing. No TDC needed yet.")
        if pot < SOURCING_FROM:
            return out("R4", f"REGRET - not in range, potential below Rs {SOURCING_FROM:g} L", SALES,
                       f"Business potential Rs {pot:g} L < Rs {SOURCING_FROM:g} L.")
        return out("R5", "Sourcing / development check", tdc_for(process),
                   f"Business potential Rs {pot:g} L >= Rs {SOURCING_FROM:g} L.")
    if in_range == "Not sure":
        return out("R0", "Confirm whether we make this product", tdc_for(process),
                   "Availability not yet confirmed.")

    if not ctx.get("tdc_attached"):
        return out("R2", "HOLD - customer TDC needed", SALES,
                   "Product available, but requirements cannot be checked without the customer TDC.")

    v = item.get("value_lakh")
    statuses = [r.get("status", "To check") for r in item.get("critical_requirements", [])]
    if item.get("perf_shortfall"):
        return out("R12", "Investigate performance shortfall", tdc_for(process),
                   "Test result below customer requirement.")
    if "Clear fail" in statuses:
        return out("R11", "CANNOT MEET - regret this item", SALES,
                   "At least one critical requirement cannot be met.")
    if "To check" in statuses:
        n = statuses.count("To check")
        return out("CHK", f"Review {n} requirement(s) still marked 'To check'", "You",
                   "Every requirement must be reviewed before a decision.")

    def by_value(why):
        if v is None:
            return out("V?", "Enter quantity and list price to decide", "You",
                       f"{why} Value decides regret vs testing.")
        if v < REGRET_BELOW:
            return out("R8", "REGRET - low value, testing not justified", SALES,
                       f"{why} Value Rs {v:g} L < Rs {REGRET_BELOW:g} L.")
        if v < SOURCING_FROM:
            return out("R9", "TESTING - take permission from Sales Head",
                       f"{TESTING} / {QUALITY}", f"{why} Value Rs {v:g} L.")
        return out("R10", "PRIORITY TESTING - take permission from Sales Head",
                   f"{TESTING} / {QUALITY}", f"{why} Value Rs {v:g} L >= Rs {SOURCING_FROM:g} L.")

    if "No data" in statuses:
        return by_value("Required test data not available.")
    if "Near miss" in statuses:
        if not item.get("customer_rejected"):
            return out("R7", "OFFER WITH DEVIATION - customer to confirm", SALES,
                       "Data exists at a different condition. First response: offer with deviation.")
        return by_value("Customer rejected the deviation.")
    return out("R6", "OFFER - no deviation", SALES, "All critical requirements met.")

# =============================================================================
# 4. AI EXTRACTION (Gemini) - reads email + documents, never judges compliance
# =============================================================================
PROMPT = """You extract data from a welding-consumable enquiry: an email plus attached customer documents.
Customer documents may be called TDC, TDS, technical specification, technical delivery conditions,
purchase specification, customer specification, QAP or datasheet - treat all of them as the customer TDC.
Return ONLY JSON. Rules:
- Do NOT judge whether any product meets requirements. Only extract what the customer asked.
- Use null/"" when not stated. Never invent values.
- One line_item per requested product (merge the email line with its matching document by AWS classification).
- Put EVERY technical requirement in critical_requirements, including PWHT temperature/time, impact,
  UTS, YS, elongation, hardness, chemistry limits, IGC, ferrite number, diffusible hydrogen, X-factor.
  Copy the exact phrase into source_text and the file name (or "email") into source_doc.
  type must be one of: PWHT, Impact, UTS, YS, Elongation, Hardness, Chemistry, IGC, Ferrite number,
  Diffusible hydrogen, Other.
- pwht: required true/false, temp as written, hours as a number (minimum hours) or null.
- as_welded_required: true if as-welded test results are asked.
- certificate: "3.1", "3.2", "2.2" or "".
- tests_required: only tests explicitly asked, from this list:
  ["Diffusible hydrogen","Diffusible hydrogen NABL","IGC Practice A","IGC Practice B","IGC Practice C","IGC Practice E",
   "ASTM G48 A","ASTM G48 B","ASTM G48 C","ASTM G28 A 24h","ASTM G28 A 120h","NACE HIC","NACE SSCC","CTOD",
   "ASTM A923 A","ASTM A923 C"]
- process: one of SAW, SMAW, GMAW, FCAW, GTAW or "".
- is_npcil: true only if NPCIL / nuclear / nuclear project is mentioned.
- tdc_attached: true if any customer document is attached or its requirements are written in the email.
- missing_information: only "Customer name" or "Quantity for <item>" when not stated.
JSON shape:
{"enquiry_ref":"","sales_person":"","customer":"","is_npcil":false,"tdc_attached":false,
 "line_items":[{"product_requested":"","process":"","aws_specification":"","aws_classification":"",
   "supplemental_designators":"","sizes":"","quantity_kg":null,"competitor_brand_reference":"",
   "pwht":{"required":false,"temp":"","hours":null},"as_welded_required":false,
   "certificate":"","third_party_approvals":[],"tests_required":[],
   "critical_requirements":[{"type":"","required_value":"","source_text":"","source_doc":""}],
   "other_requirements":[]}],
 "missing_information":[]}
"""


def parse_json(text):
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


def ai_extract(email_text, files):
    key = secret("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("No GEMINI_API_KEY in Streamlit secrets.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    model = secret("GEMINI_MODEL", "gemini-3.5-flash-lite")
    parts = [PROMPT, "EMAIL:\n" + (email_text or "(no email text)")]
    for f in files or []:
        parts.append(f"ATTACHED FILE: {f.name}")
        parts.append(types.Part.from_bytes(data=f.getvalue(), mime_type=f.type or "application/pdf"))
    resp = client.models.generate_content(
        model=model, contents=parts,
        config={"response_mime_type": "application/json", "temperature": 0})
    return parse_json(resp.text)


def normalise(data, email_text, files):
    data.setdefault("line_items", [])
    if files:
        data["tdc_attached"] = True
        data["tdc_files"] = [f.name for f in files]
    elif not data.get("tdc_attached"):
        data["tdc_attached"] = False
    if data["tdc_attached"]:
        data["missing_information"] = [m for m in data.get("missing_information", [])
                                       if not re.search(TDC_WORDS + r"|tdc", m, re.I)]
    for it in data["line_items"]:
        reqs = it.setdefault("critical_requirements", [])
        pw = it.get("pwht") or {}
        if pw.get("required") and not any(r.get("type") == "PWHT" for r in reqs):
            hrs = pw.get("hours")
            reqs.insert(0, {"type": "PWHT",
                            "required_value": f"{pw.get('temp','')}" + (f", min {hrs:g} hr" if isinstance(hrs, (int, float)) else ""),
                            "source_text": "PWHT condition from document", "source_doc": "TDC"})
        for r in reqs:
            r.setdefault("id", uuid.uuid4().hex[:8])
            r.setdefault("origin", "AI")
            r.setdefault("status", "To check")
        it.setdefault("other_tests", [])
    return data

# =============================================================================
# 5. FICTIONAL SAMPLES + offline demo extractions
# =============================================================================
SAMPLES = {
    "— write your own —": "",
    "A. Multi-item RFQ with PWHT deviation": """From: Area Sales Engineer (North)
Customer: Demo Boilers Pvt Ltd. Customer TDC requirements below.
1. FCAW wire E71T-1C, 1.2 mm, 2000 kg. As-welded and PWHT 635±10°C min 1 hr. Impact ≥27 J at -29°C. Mn max 1.60%. EN 10204 3.1 certificate.
2. GTAW wire ER80S-B2, 2.4 mm, 100 kg. As-welded and PWHT 635±10°C min 1 hr. Impact ≥27 J at -29°C. X-factor <15. EN 10204 3.1 certificate.
3. GTAW wire ER70S-A1, 1.2 mm, 90 kg. PWHT 650-705°C min 1 hr. Impact ≥27 J at -30°C. Mo min 0.5%. EN 10204 3.1 certificate.
Kindly suggest suitable products.""",
    "B. Not in portfolio": """From: Senior Area Sales Engineer (South)
Customer: Demo Engineering Works.
1. SMAW electrode ENiCrMo-7, 3.15 mm - 30 kg
2. GTAW filler wire ERNiCrMo-7, 2.4 mm - 5 kg
Kindly suggest suitable products and confirm availability.""",
    "C. Nuclear (NPCIL) enquiry": """From: Key Sector Business Manager
Customer: Demo Heavy Industries for NPCIL project. Budgetary offer required.
ERNiCr-3 GTAW wire 0.6 mm on 0.5 kg spools, 150 kg. Minimum UTS 550 MPa.
S2 lot classification. Qualification witnessed by customer and NPCIL.""",
    "D. Small qty, IGC + impact at -196C": """From: Area Sales Engineer
Customer: Demo Filters Ltd. TDC requirements below.
E308-16 electrode 3.15 mm, 250 kg. IGC as per ASTM A262 Practice E. FN 3-8.
Impact test at -196C. Si max 0.5%. EN 10204 3.1 certificate.""",
}

DEMO = {
    "A. Multi-item RFQ with PWHT deviation": {
        "enquiry_ref": "DEMO-A", "sales_person": "Area Sales Engineer (North)",
        "customer": "Demo Boilers Pvt Ltd", "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"product_requested": "FCAW wire E71T-1C, 1.2 mm", "process": "FCAW",
             "aws_classification": "E71T-1C", "quantity_kg": 2000,
             "pwht": {"required": True, "temp": "635±10°C", "hours": 1}, "as_welded_required": True,
             "certificate": "3.1", "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT 635±10°C min 1 hr", "source_doc": "email"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Impact ≥27 J at -29°C", "source_doc": "email"},
                 {"type": "Chemistry", "required_value": "Mn ≤1.60%", "source_text": "Mn max 1.60%", "source_doc": "email"}]},
            {"product_requested": "GTAW wire ER80S-B2, 2.4 mm", "process": "GTAW",
             "aws_classification": "ER80S-B2", "quantity_kg": 100,
             "pwht": {"required": True, "temp": "635±10°C", "hours": 1}, "as_welded_required": True,
             "certificate": "3.1", "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT 635±10°C min 1 hr", "source_doc": "email"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Impact ≥27 J at -29°C", "source_doc": "email"},
                 {"type": "Other", "required_value": "X-factor < 15", "source_text": "X-factor <15", "source_doc": "email"}]},
            {"product_requested": "GTAW wire ER70S-A1, 1.2 mm", "process": "GTAW",
             "aws_classification": "ER70S-A1", "quantity_kg": 90,
             "pwht": {"required": True, "temp": "650-705°C", "hours": 1}, "as_welded_required": False,
             "certificate": "3.1", "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "650-705°C, min 1 hr", "source_text": "PWHT 650-705°C min 1 hr", "source_doc": "email"},
                 {"type": "Impact", "required_value": "≥27 J at -30°C", "source_text": "Impact ≥27 J at -30°C", "source_doc": "email"},
                 {"type": "Chemistry", "required_value": "Mo ≥0.5%", "source_text": "Mo min 0.5%", "source_doc": "email"}]},
        ],
        "missing_information": [],
    },
    "B. Not in portfolio": {
        "enquiry_ref": "DEMO-B", "sales_person": "Senior Area Sales Engineer (South)",
        "customer": "Demo Engineering Works", "is_npcil": False, "tdc_attached": False,
        "line_items": [
            {"product_requested": "SMAW electrode ENiCrMo-7, 3.15 mm", "process": "SMAW",
             "aws_classification": "ENiCrMo-7", "quantity_kg": 30, "pwht": {"required": False},
             "certificate": "", "tests_required": [], "critical_requirements": []},
            {"product_requested": "GTAW filler wire ERNiCrMo-7, 2.4 mm", "process": "GTAW",
             "aws_classification": "ERNiCrMo-7", "quantity_kg": 5, "pwht": {"required": False},
             "certificate": "", "tests_required": [], "critical_requirements": []},
        ],
        "missing_information": [],
    },
    "D. Small qty, IGC + impact at -196C": {
        "enquiry_ref": "DEMO-D", "sales_person": "Area Sales Engineer",
        "customer": "Demo Filters Ltd", "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"product_requested": "E308-16 electrode 3.15 mm", "process": "SMAW",
             "aws_classification": "E308-16", "quantity_kg": 250, "pwht": {"required": False},
             "certificate": "3.1", "tests_required": ["IGC Practice E"],
             "critical_requirements": [
                 {"type": "IGC", "required_value": "ASTM A262 Practice E", "source_text": "IGC as per ASTM A262 Practice E", "source_doc": "email"},
                 {"type": "Ferrite number", "required_value": "FN 3-8", "source_text": "FN 3-8", "source_doc": "email"},
                 {"type": "Impact", "required_value": "Impact test at -196°C", "source_text": "Impact test at -196C", "source_doc": "email"},
                 {"type": "Chemistry", "required_value": "Si ≤0.5%", "source_text": "Si max 0.5%", "source_doc": "email"}]},
        ],
        "missing_information": [],
    },
}

# =============================================================================
# 6. EMAIL DRAFTS (fixed templates -> no invented claims)
# =============================================================================
def label(it):
    ador = (it.get("ador_product") or "").strip()
    cls = it.get("aws_classification") or ""
    name = ador.upper() if ador else (it.get("product_requested") or "Item")
    if ador and cls:
        name += f" ({cls})"
    q = it.get("quantity_kg")
    return f"{name} – {q:g} kg" if q else name


def dev_lines(it, kinds):
    out = []
    for r in it.get("critical_requirements", []):
        s_ = r.get("status")
        if s_ not in kinds:
            continue
        ours = (r.get("our_value") or "").strip()
        if s_ == "Near miss":
            out.append(f"{r['type']}: customer requires {r.get('required_value','')}; "
                       f"our data: {ours or 'at a different condition'}.")
        elif s_ == "No data":
            out.append(f"{r['type']}: {r.get('required_value','')} - test data not available.")
        elif s_ == "Clear fail":
            out.append(f"{r['type']}: customer requires {r.get('required_value','')}"
                       + (f"; achievable value is {ours}." if ours else "; we cannot meet this."))
    return out


def charge_text(it):
    return " & ".join(f"Rs {inr(a)} {n.replace('Mechanical - ', '').replace(' (3.1)', '')}"
                      for n, a in chargeable(it))


def build_drafts(data, items, decs, sign):
    SIGN = f"\n\nThanks & Regards,\n{sign}"
    by = {}
    for it, d in zip(items, decs):
        by.setdefault(d["rule"], []).append((it, d))
    drafts = {}
    cust_known = bool((data.get("customer") or "").strip())

    s = []
    if by.get("R1") and by["R1"][0][1]["owner"] == SALES:
        s.append("This is an NPCIL enquiry. As per the NPCIL SOP, kindly share the customer TDS and QAP "
                 "and create the opportunity in the CRM so that we can start the QAP review.")
    if by.get("R2"):
        s.append("Kindly share the customer TDC for the following items so that we can review the requirements:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R2"]))
    if by.get("R6"):
        s.append("Based on the TDC review, the following products meet the customer's requirements "
                 "without any deviations:\n" + "\n".join(f"- {label(it)}" for it, _ in by["R6"]))
    if by.get("R7"):
        blk = ["For the following items, our data differs from the customer's requirement:"]
        for it, _ in by["R7"]:
            blk.append(f"- {label(it)}")
            blk += [f"    {x}" for x in dev_lines(it, ["Near miss"])]
        blk.append("Kindly confirm with the customer whether this is acceptable.")
        s.append("\n".join(blk))
    regret = by.get("R8", []) + by.get("R11", [])
    if regret:
        blk = ["Kindly regret the following items:"]
        for it, d in regret:
            why = ("considering the low quantity and the additional testing required"
                   if d["rule"] == "R8" else "we cannot meet the requirement")
            blk.append(f"- {label(it)}: {why}.")
            if d["rule"] == "R11":
                blk += [f"    {x}" for x in dev_lines(it, ["Clear fail"])]
        s.append("\n".join(blk))
    if by.get("R3"):
        asks = []
        if not cust_known:
            asks.append("customer name")
        if any(not it.get("quantity_kg") for it, _ in by["R3"]):
            asks.append("quantity")
        asks.append("business potential and repeatability of this requirement")
        s.append("We currently do not have the following products in our range:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R3"])
                 + f"\nKindly confirm the {', '.join(asks[:-1]) + ' and ' if len(asks) > 1 else ''}{asks[-1]} "
                   "so that we can evaluate the feasibility.")
    if by.get("R4"):
        s.append("We currently do not have the following products in our range. Considering the business "
                 "potential, kindly regret these items:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R4"])
                 + "\nIf this becomes a recurring requirement, please let us know.")
    offered = by.get("R6", []) + by.get("R7", [])
    ch = [(it, charge_text(it)) for it, _ in offered if charge_text(it)]
    if ch:
        s.append("Testing charges (EN 10204 3.1 certificate):\n"
                 + "\n".join(f"- {(it.get('ador_product') or it.get('product_requested')).upper()}: {t}"
                             for it, t in ch))
    s += sorted({n for it, _ in offered for n in it.get("charge_notes", []) if "3.2" in n})
    others = [it for it, d in zip(items, decs) if d["rule"] != "R3" and d["owner"] == SALES]
    ask = []
    if not cust_known and not by.get("R3"):
        ask.append("customer name")
    if any(not it.get("quantity_kg") for it in others):
        ask.append("quantity for each item")
    if ask and s:
        s.append("Kindly also share the " + " and ".join(ask) + ".")
    if s:
        drafts[f"To: {data.get('sales_person') or 'Sales'}"] = "Dear Sir,\n\n" + "\n\n".join(s) + SIGN

    tdc = {}
    for rule in ("R0", "R5", "R12"):
        for it, d in by.get(rule, []):
            tdc.setdefault(d["owner"], []).append((rule, it))
    for owner, rows in tdc.items():
        blk = []
        for rule, it in rows:
            if rule == "R0":
                blk.append(f"- {label(it)}: kindly confirm whether we have a suitable product.")
            elif rule == "R5":
                blk.append(f"- {label(it)}: not in our current range. Business potential approx "
                           f"Rs {it.get('potential_lakh'):g} lakh. Kindly check sourcing / development feasibility.")
            else:
                blk.append(f"- {label(it)}: test result is below the customer's requirement. Kindly review and "
                           "advise whether it can be improved, or suggest a suitable alternative.")
        cust = data.get("customer") or "the customer"
        drafts[f"To: {owner}"] = (f"Dear Sir,\n\nWith reference to the enquiry from {cust}:\n\n"
                                  + "\n".join(blk) + "\n\nRequest your priority response." + SIGN)

    tst = by.get("R9", []) + by.get("R10", [])
    if tst:
        blk = []
        for it, d in tst:
            pri = " (PRIORITY)" if d["rule"] == "R10" else ""
            tests = [n for n, _ in chargeable(it)]
            blk.append(f"- {label(it)}{pri}: " + ("; ".join(tests) if tests else "tests as per customer TDC"))
        cust = data.get("customer") or "the customer"
        drafts[f"To: {SALES_HEAD}"] = (
            f"Dear Sir,\n\nFor the enquiry from {cust}, we do not have test data for the items below. "
            "We would like to proceed with testing:\n\n" + "\n".join(blk)
            + "\n\nKindly confirm if we may proceed." + SIGN)
        drafts[f"To: {TESTING} / {QUALITY}"] = (
            "Dear Sir,\n\nKindly take up the following testing:\n\n" + "\n".join(blk)
            + "\n\nPlease confirm the expected timeline for the results." + SIGN)

    q = [it for it, d in by.get("R1", []) if d["owner"] == QUALITY]
    if q:
        blk = []
        for it in q:
            blk.append(f"- {label(it)}")
            blk += [f"    {r['type']}: {r.get('required_value','')}" for r in it.get("critical_requirements", [])]
            blk += [f"    {o}" for o in it.get("other_requirements", [])]
        drafts[f"To: {QUALITY}"] = (
            f"Dear Sir,\n\nNPCIL enquiry from {data.get('customer') or 'the customer'}. Kindly review the customer "
            "TDS/QAP against our standard QAP and confirm whether we can meet the following:\n\n"
            + "\n".join(blk) + "\n\nPlease highlight any deviations or additional testing required." + SIGN)
    return drafts

# =============================================================================
# 7. STORAGE  private: file on server (survives refresh) | demo: this browser session only
# =============================================================================
def load_store():
    if not PRIVATE:
        return st.session_state.setdefault("demo_store", [])
    try:
        return json.loads(DATA_FILE.read_text())
    except Exception:
        return []


def save_store(rows):
    if PRIVATE:
        DATA_FILE.write_text(json.dumps(rows, default=str))
    else:
        st.session_state.demo_store = rows

# =============================================================================
# 8. UI
# =============================================================================
ss = st.session_state
ss.setdefault("data", None)
ss.setdefault("t_start", None)
ss.setdefault("run", 0)
ss.setdefault("msg", None)
ss.setdefault("open_id", None)
store = load_store()
R = ss.run


def new_enquiry():
    ss.run += 1
    ss.data, ss.t_start, ss.open_id, ss.msg = None, None, None, None
    for k in ("li", "decs"):
        ss.pop(k, None)


with st.sidebar:
    st.caption("🔒 Private workspace" if PRIVATE else "🌐 Public demo")
    default_sign = (secret("SIGNATURE", "Riya Gohate\nApplication Engineer - Advance Solutions")
                    if PRIVATE else "Application Engineer")
    sign = st.text_area("Signature", default_sign, height=80)
    if st.button("🆕 New enquiry", width="stretch"):
        new_enquiry(); st.rerun()
    st.caption(f"Saved enquiries: {len(store)}")
    if PRIVATE:
        st.caption("Use anonymised data unless your AI plan and company policy allow real customer data.")
        if st.button("Lock", width="stretch"):
            ss.authed = False; st.rerun()
    else:
        st.caption("All samples are fictional. Anything you save stays in your browser session only.")

st.title("🔧 Enquiry Triage Copilot")
st.caption("AI reads the enquiry + TDCs → rules decide the route → engineer signs off.")
if not PRIVATE:
    with st.expander("👋 First time here? Try it in 60 seconds", expanded=ss.data is None):
        st.markdown("""
1. **Tab 1:** choose **Sample A** in *Load a sample enquiry* → click **Extract with AI**.
2. **Tab 2:** set *In range?* = **Yes** for each item, type any product name and a list price (e.g. 300 Rs/kg).
3. Mark each requirement **Met**, **Near miss** (type e.g. "620°C 1 hr") or **No data** and watch the route change.
4. **Tab 3:** ready-to-send emails → **Save** → see it in **Tab 4**.

Also try **Sample B** (set *In range?* = **No**) and **Sample D**. All samples and people are fictional.
""")
if ss.open_id:
    st.info(f"Editing saved enquiry {ss.open_id}. Click 'Update' in tab 3 to save changes, or 'New enquiry' to start fresh.")

tab_names = ["1 · Paste & Extract", "2 · Review & Decide", "3 · Email drafts", "4 · Tracker"]
if PRIVATE:
    tab_names.append("Rulebook")
tabs = st.tabs(tab_names)

# ---------------------------------------------------------------- TAB 1
with tabs[0]:
    pick = st.selectbox("Load a sample enquiry", list(SAMPLES.keys()), key=f"{R}pick")
    text = st.text_area("Enquiry email", value=SAMPLES[pick], height=200, key=f"{R}-{pick}-txt")
    files = st.file_uploader("Customer TDC / TDS / specification (PDF or image, multiple allowed)",
                             type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=True, key=f"{R}files")
    if st.button("🔍 Extract with AI", type="primary"):
        if not text.strip() and not files:
            st.warning("Paste an email or upload a TDC first.")
        else:
            ss.run += 1
            ss.t_start, ss.open_id = time.time(), None
            for k in ("li", "decs"):
                ss.pop(k, None)
            try:
                with st.spinner("Reading email and documents..."):
                    ss.data = normalise(ai_extract(text, files), text, files)
                ss.msg = ("success", "Extracted. Go to tab 2 · Review & Decide.")
            except Exception as e:
                if pick in DEMO:
                    ss.data = normalise(json.loads(json.dumps(DEMO[pick])), text, files)
                    ss.msg = ("info", "AI is busy right now - loaded a saved extraction for this sample. Go to tab 2.")
                else:
                    ss.data = None
                    ss.msg = ("error", f"AI not available ({e}). Try Sample A, B or D.")
            st.rerun()
    if ss.msg:
        getattr(st, ss.msg[0])(ss.msg[1])
    if ss.data:
        d = ss.data
        tdc_txt = ("✅ " + ", ".join(d.get("tdc_files", []))) if d.get("tdc_files") else \
                  ("✅ in email" if d.get("tdc_attached") else "❌ not provided")
        st.markdown(f"**Customer:** {d.get('customer') or '—'} · **From:** {d.get('sales_person') or '—'} · "
                    f"**Items:** {len(d.get('line_items', []))} · **TDC:** {tdc_txt}")
        if d.get("missing_information"):
            st.warning("Missing: " + "; ".join(d["missing_information"]))
        if PRIVATE:
            with st.expander("Raw extraction (JSON)"):
                st.json(d)

# ---------------------------------------------------------------- TAB 2
with tabs[1]:
    d = ss.data
    if not d:
        st.info("Extract an enquiry first (tab 1), or open a saved one (tab 4).")
    else:
        c1, c2, c3 = st.columns(3)
        d["customer"] = c1.text_input("Customer", d.get("customer") or "", key=f"{R}cust")
        d["is_npcil"] = c2.checkbox("NPCIL / nuclear", value=bool(d.get("is_npcil")), key=f"{R}np")
        d["tdc_attached"] = c3.checkbox("Customer TDC available", value=bool(d.get("tdc_attached")), key=f"{R}tdc")
        ctx = {"is_npcil": d["is_npcil"], "tdc_attached": d["tdc_attached"]}
        st.caption(STATUS_HELP)

        items, decisions = d.get("line_items", []), []
        for i, it in enumerate(items):
            k = f"{R}-{i}-"
            with st.expander(f"Item {i+1}: {it.get('product_requested','')}", expanded=True):
                a, b, c, e = st.columns([1, 1, 2, 1])
                it["process"] = a.selectbox("Process", PROCESSES,
                                            index=PROCESSES.index(it.get("process")) if it.get("process") in PROCESSES else 0,
                                            key=k + "p")
                it["in_range"] = b.selectbox("In range?", RANGE_OPTIONS,
                                             index=RANGE_OPTIONS.index(it.get("in_range", "Not sure")), key=k + "r")
                q0 = it.get("quantity_kg")
                qv = e.number_input("Qty (kg)", min_value=0.0, step=10.0,
                                    value=float(q0) if q0 else 0.0, key=k + "q")
                it["quantity_kg"] = qv or None

                if it["in_range"] == "No":
                    has = c.checkbox("Business potential known", value=it.get("potential_lakh") is not None, key=k + "hp")
                    it["potential_lakh"] = (c.number_input("Total business potential (Rs lakh)", min_value=0.0, step=1.0,
                                                           value=float(it.get("potential_lakh") or 0), key=k + "pot")
                                            if has else None)
                    it["value_lakh"] = None
                else:
                    it["ador_product"] = c.text_input("Our product", value=it.get("ador_product", ""), key=k + "ap")
                    it["rate"] = c.number_input("List price (Rs/kg)", min_value=0.0, step=50.0,
                                                value=float(it.get("rate") or 0), key=k + "rate")
                    it["value_lakh"] = round(qv * it["rate"] / 1e5, 2) if (qv and it["rate"]) else None
                    if it["value_lakh"] is not None:
                        c.caption(f"Estimated value: Rs {it['value_lakh']:g} lakh")
                    it["potential_lakh"] = None

                if it["in_range"] != "No":
                    reqs = it.setdefault("critical_requirements", [])
                    st.markdown("**Requirements**")
                    if not reqs:
                        st.caption("No requirements extracted. Add any the AI missed below.")
                    remove = None
                    for r in reqs:
                        rid = r.setdefault("id", uuid.uuid4().hex[:8])
                        x, y, z, dl = st.columns([3, 1.2, 2, 0.4])
                        tag = "✍️ manual" if r.get("origin") == "Manual" else (r.get("source_doc") or "email")
                        x.markdown(f"**{r.get('type')}**: {r.get('required_value')}  \n"
                                   f"<small>“{r.get('source_text','')}” — {tag}</small>", unsafe_allow_html=True)
                        cur = r.get("status", "To check")
                        r["status"] = y.selectbox("Status", STATUS_OPTIONS,
                                                  index=STATUS_OPTIONS.index(cur) if cur in STATUS_OPTIONS else 0,
                                                  key=k + f"s{rid}", label_visibility="collapsed")
                        r["our_value"] = z.text_input("Our data", value=r.get("our_value", ""), key=k + f"o{rid}",
                                                      placeholder=HINTS.get(r.get("type"), "our data"),
                                                      label_visibility="collapsed")
                        if dl.button("✕", key=k + f"del{rid}", help="Remove this requirement"):
                            remove = rid
                    if remove:
                        it["critical_requirements"] = [r for r in reqs if r.get("id") != remove]
                        st.rerun()
                    with st.popover("➕ Add requirement the AI missed"):
                        nt = st.selectbox("Type", REQ_TYPES, key=k + "nt")
                        nv = st.text_input("Customer requirement", key=k + "nv", placeholder="e.g. 635±10°C, min 1 hr")
                        ns = st.text_input("Where in the TDC (optional)", key=k + "ns", placeholder="e.g. clause 6")
                        if st.button("Add", key=k + "nadd") and nv.strip():
                            reqs.append({"id": uuid.uuid4().hex[:8], "type": nt, "required_value": nv.strip(),
                                         "source_text": ns.strip() or "added by engineer", "source_doc": "",
                                         "origin": "Manual", "status": "To check"})
                            st.rerun()
                if it.get("other_requirements"):
                    st.caption("Other: " + " · ".join(map(str, it["other_requirements"])))

                if it["in_range"] == "Yes":
                    sug, notes = default_tests(it)
                    t1, t2 = st.columns(2)
                    it["tests"] = t1.multiselect("Testing charges apply for (add any missing test)", list(CHARGES),
                                                 default=[t for t in (it["tests"] if it.get("tests_set") else sug) if t in CHARGES],
                                                 key=k + "t")
                    it["waived"] = t2.multiselect("Already tested - no charge", it["tests"],
                                                  default=[w for w in it.get("waived", []) if w in it["tests"]],
                                                  key=k + "w")
                    with st.popover("➕ Add a test not in the chart"):
                        on = st.text_input("Test name", key=k + "on")
                        oa = st.number_input("Charge (Rs)", min_value=0, step=1000, key=k + "oa")
                        if st.button("Add test", key=k + "oadd") and on.strip():
                            it.setdefault("other_tests", []).append({"name": on.strip(), "amount": int(oa)})
                            st.rerun()
                    for oi, o in enumerate(it.get("other_tests", [])):
                        o1, o2 = st.columns([5, 1])
                        o1.caption(f"Extra test: {o['name']} – Rs {inr(o['amount'])}")
                        if o2.button("✕", key=k + f"odel{oi}"):
                            it["other_tests"].pop(oi); st.rerun()
                    it["tests_set"] = True
                    it["charge_notes"] = notes
                    for n in notes:
                        st.caption("⚠️ " + n)
                    rows = chargeable(it)
                    if rows:
                        st.caption("Chargeable testing: " + " + ".join(f"Rs {inr(a)}" for _, a in rows)
                                   + f" = **Rs {inr(sum(a for _, a in rows))}**"
                                   + (f" · {CHARGES_NOTE}" if CHARGES_NOTE else ""))
                    f1, f2 = st.columns(2)
                    it["customer_rejected"] = f1.checkbox("Customer rejected deviation",
                                                          value=bool(it.get("customer_rejected")), key=k + "cr")
                    it["perf_shortfall"] = f2.checkbox("Test result below requirement",
                                                       value=bool(it.get("perf_shortfall")), key=k + "pf")

                dec = decide(it, ctx)
                decisions.append(dec)
                st.markdown(f"➡️ **{dec['rule']} · {dec['route']}**  \nOwner: {dec['owner']}  \nWhy: {dec['reason']}")
        ss.li, ss.decs = items, decisions
        st.success("Done reviewing? Open **3 · Email drafts** at the top.")

# ---------------------------------------------------------------- TAB 3
with tabs[2]:
    if not ss.data or not ss.get("decs"):
        st.info("Complete tab 2 first.")
    else:
        pending = [i + 1 for i, dd in enumerate(ss.decs) if dd["owner"] == "You"]
        if pending:
            st.warning(f"Item(s) {pending} still need your input in tab 2 (requirements 'To check' or list price).")
        drafts = build_drafts(ss.data, ss.li, ss.decs, sign)
        for to, body in drafts.items():
            st.subheader(to)
            st.code(body, language=None)
        label_btn = "💾 Update saved enquiry" if ss.open_id else "💾 Save to tracker"
        if st.button(label_btn, type="primary"):
            mins = round((time.time() - ss.t_start) / 60, 1) if ss.t_start else None
            rec = {"id": ss.open_id or uuid.uuid4().hex[:6].upper(),
                   "saved": datetime.now().strftime("%d-%b-%Y %H:%M"),
                   "customer": ss.data.get("customer", ""), "sales_person": ss.data.get("sales_person", ""),
                   "items": len(ss.li), "rules": "; ".join(dd["rule"] for dd in ss.decs),
                   "status": "Open", "active_minutes": mins,
                   "snapshot": json.loads(json.dumps(ss.data, default=str)), "decisions": ss.decs}
            old = next((r for r in store if r["id"] == rec["id"]), None)
            if old:
                rec["status"] = old.get("status", "Open")
                rec["active_minutes"] = old.get("active_minutes") if mins is None else mins
                store = [rec if r["id"] == rec["id"] else r for r in store]
            else:
                store.append(rec)
            save_store(store)
            ss.open_id = rec["id"]
            st.success(f"Saved as {rec['id']}. Active handling time: {rec['active_minutes']} min. See **4 · Tracker**.")

# ---------------------------------------------------------------- TAB 4
STATUSES = ["Open", "Waiting for Sales", "Waiting for TDC/Quality", "Quoted", "Regretted", "Closed"]
with tabs[3]:
    if not PRIVATE:
        st.caption("Demo: saved enquiries are visible only to you and disappear when you close the tab.")
    if not store:
        st.info("Nothing saved yet.")
    else:
        table = [{k: r[k] for k in ("id", "saved", "customer", "items", "rules", "status", "active_minutes")}
                 for r in store]
        st.dataframe(table, width="stretch", hide_index=True)
        sel = st.selectbox("Select enquiry", [r["id"] for r in store],
                           format_func=lambda i: next(f"{r['id']} · {r['customer'] or '—'} · {r['saved']}"
                                                      for r in store if r["id"] == i))
        rec = next(r for r in store if r["id"] == sel)
        b1, b2, b3 = st.columns(3)
        if b1.button("📂 Open / edit", width="stretch"):
            ss.run += 1
            ss.data = json.loads(json.dumps(rec["snapshot"]))
            ss.open_id, ss.t_start, ss.msg = rec["id"], None, ("info", f"Opened {rec['id']}. Go to tab 2.")
            st.rerun()
        new_status = b2.selectbox("Status", STATUSES, index=STATUSES.index(rec.get("status", "Open")),
                                  key=f"st-{sel}", label_visibility="collapsed")
        if new_status != rec.get("status"):
            rec["status"] = new_status; save_store(store); st.rerun()
        if PRIVATE:
            with b3.popover("🗑️ Delete", use_container_width=True):
                st.write(f"Delete {sel} permanently?")
                if st.checkbox("Yes, I'm sure", key=f"cf-{sel}") and st.button("Delete", key=f"dl-{sel}"):
                    store = [r for r in store if r["id"] != sel]; save_store(store)
                    if ss.open_id == sel:
                        ss.open_id = None
                    st.rerun()

        rows = []
        for r in store:
            for it, dec in zip(r["snapshot"].get("line_items", []), r.get("decisions", [])):
                rows.append({"id": r["id"], "saved": r["saved"], "customer": r["customer"],
                             "item": it.get("product_requested", ""), "our_product": it.get("ador_product", ""),
                             "qty_kg": it.get("quantity_kg"),
                             "value_lakh": it.get("value_lakh") or it.get("potential_lakh"),
                             "rule": dec["rule"], "route": dec["route"], "owner": dec["owner"],
                             "status": r.get("status"), "active_minutes": r.get("active_minutes")})
        if rows:
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
            st.download_button("⬇️ Download item list (CSV)", buf.getvalue(), "enquiry_actions.csv", "text/csv")

    if PRIVATE:
        st.divider()
        st.markdown("**Backup**")
        st.caption("Saved enquiries survive refresh. The free server can reset when the app sleeps or is "
                   "updated, so download a backup at the end of each session.")
        if store:
            st.download_button("⬇️ Download full backup (JSON)", json.dumps(store, default=str),
                               f"triage_backup_{datetime.now():%Y%m%d_%H%M}.json", "application/json")
        up = st.file_uploader("Restore from backup", type=["json"], key="restore")
        if up is not None and st.button("♻️ Restore"):
            try:
                incoming = json.loads(up.getvalue())
                ids = {r["id"] for r in store}
                store += [r for r in incoming if r.get("id") not in ids]
                save_store(store)
                st.success(f"Restored. {len(store)} enquiries saved."); st.rerun()
            except Exception as e:
                st.error(f"Could not read backup: {e}")

# ---------------------------------------------------------------- RULEBOOK (private only)
if PRIVATE:
    with tabs[4]:
        st.markdown(f"""
| Order | Rule | Condition | Route |
|---|---|---|---|
| 1 | R1 | NPCIL / nuclear | NPCIL SOP (TDS → QAP comparison → Quality) |
| 2 | R3 | Not in range, potential unknown | Ask Sales for customer name / qty (if missing), business potential & repeatability |
| 2 | R4 | Not in range, potential < Rs {SOURCING_FROM:g} L | Regret |
| 2 | R5 | Not in range, potential ≥ Rs {SOURCING_FROM:g} L | TDC sourcing / development |
| 3 | R0 | Availability not confirmed | Ask TDC (by process) |
| 4 | R2 | In range but customer TDC missing | Hold, ask Sales for TDC |
| 5 | R12 | Test result below requirement | TDC investigation |
| 5 | R11 | Clear fail | Cannot meet, regret item |
| 5 | CHK | Any requirement still 'To check' | Engineer reviews first |
| 6 | R8/R9/R10 | No data, or deviation rejected | < Rs {REGRET_BELOW:g} L regret · up to Rs {SOURCING_FROM:g} L testing · above: priority testing (Sales Head permission) |
| 6 | R7 | Near miss | First response: offer with deviation |
| 6 | R6 | All requirements met | Offer + testing charges |
""")
        st.markdown("**Routing**")
        st.table([{"Role": k, "Person": v} for k, v in PEOPLE.items()])
        st.markdown("**Testing charges**")
        st.table([{"Test": k, "Rs": inr(v)} for k, v in CHARGES.items()])
