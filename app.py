"""
Enquiry Triage Copilot  v2
AI reads the enquiry + customer TDCs -> rules decide the route -> engineer signs off.
Public demo: use fictional / anonymised enquiries only.
"""
import json, re, time, io, csv
from datetime import datetime
import streamlit as st

st.set_page_config(page_title="Enquiry Triage Copilot", page_icon="🔧", layout="wide")

# =============================================================================
# 1. ROUTING TABLE
# =============================================================================
PROCESSES = ["", "SAW", "SMAW", "GMAW", "FCAW", "GTAW"]
TDC_BY_PROCESS = {
    "SAW": "Tanmay (TDC - SAW wire/flux)",
    "SMAW": "Dinesh Giri (TDC - SMAW electrodes)",
    "GMAW": "Ashish Kumar Rai (TDC - GMAW/FCAW)",
    "FCAW": "Ashish Kumar Rai (TDC - GMAW/FCAW)",
    "GTAW": "Alok Gupta (TDC - GTAW)",
}
TDC_HEAD = "Krishnakant Pandey (TDC Head)"
TESTING = "Hariganesh (Testing)"
QUALITY = "Quality Silvassa"
SALES_HEAD = "Vinit Mangrulkar (Sales Head)"
SALES = "Sales"
STATUS_OPTIONS = ["Met", "Near miss", "No data", "Clear fail"]
STATUS_HELP = ("Met = our data meets it · Near miss = we have data at a different condition "
               "(e.g. PWHT 620°C vs 635°C) · No data = test never done · Clear fail = we cannot meet it")


def tdc_for(process):
    return TDC_BY_PROCESS.get((process or "").upper().strip(), TDC_HEAD)

# =============================================================================
# 2. TESTING CHARGES CHART 2026-27  (Rs)
# =============================================================================
CHARGES = {
    "Mechanical - as welded (3.1)": 15000,
    "Mechanical - after PWHT up to 10 hrs (3.1)": 22000,
    "Mechanical - after PWHT 10-20 hrs (3.1)": 30000,
    "Diffusible hydrogen - Mercury, NABL": 45000,
    "Diffusible hydrogen - Mercury, non-NABL": 10000,
    "IGC Practice A (ASTM A262)": 2000,
    "IGC Practice E (ASTM A262)": 7000,
    "IGC Practice B (ASTM A262)": 10000,
    "IGC Practice C (ASTM A262)": 15000,
    "ASTM G48 Method A": 15000,
    "ASTM G48 Method B": 15000,
    "ASTM G48 Method C": 20000,
    "ASTM G28 Method A (24 hrs)": 10000,
    "ASTM G28 Method A (120 hrs)": 15000,
    "NACE HIC (TM0284)": 40000,
    "NACE SSCC (TM0177)": 50000,
    "CTOD": 175000,
    "ASTM A923 Practice C": 10000,
    "ASTM A923 Practice A": 7000,
}
AI_TEST_MAP = {  # AI vocabulary -> chart line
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
    """Suggest chart lines from what the AI extracted. Engineer can edit."""
    tests, notes = [], []
    cert = str(item.get("certificate") or "")
    pwht = item.get("pwht") or {}
    if "3.1" in cert or "3.2" in cert:
        if item.get("as_welded_required") or not pwht.get("required"):
            tests.append("Mechanical - as welded (3.1)")
        if pwht.get("required"):
            hrs = pwht.get("hours")
            try:
                hrs = float(hrs) if hrs not in (None, "") else None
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
        notes.append("3.2 certificate: add third-party charges approx Rs 75,000-1,50,000 (agency dependent).")
    return tests, notes


def inr(x):
    s = f"{int(x):,}"
    # Indian grouping
    n = str(int(x)); head, tail = n[:-3], n[-3:]
    if head:
        head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
        return f"{head},{tail}/-"
    return f"{tail}/-"

# =============================================================================
# 3. RULEBOOK v2  (deterministic - the AI never decides)
# =============================================================================
def decide(item, ctx):
    """Return dict(rule, route, owner, reason) for one line item."""
    process = item.get("process", "")

    def out(rule, route, owner, reason):
        return {"rule": rule, "route": route, "owner": owner, "reason": reason}

    if ctx.get("is_npcil"):
        if not ctx.get("tdc_attached"):
            return out("R1", "NPCIL SOP Step 1 - get customer TDS/QAP", SALES,
                       "Nuclear enquiry. SOP needs customer TDS before review.")
        return out("R1", "NPCIL SOP Step 2/3 - QAP comparison and Quality review", QUALITY,
                   "Nuclear enquiry. Follow NPCIL SOP; value rules do not apply.")
    if not ctx.get("tdc_attached"):
        return out("R2", "HOLD - customer TDC needed", SALES,
                   "Cannot check requirements without the customer TDC.")

    in_range = item.get("in_range", "Not sure")
    if in_range == "Not sure":
        return out("R0", "Confirm whether Ador makes this product", tdc_for(process),
                   "Availability not yet confirmed.")

    if in_range == "No":
        pot = item.get("potential_lakh")
        if pot is None:
            return out("R3", "NOT IN RANGE - ask Sales for business potential & repeatability", SALES,
                       "Not in range. Business potential decides regret vs sourcing.")
        if pot < 20:
            return out("R4", "REGRET - not in range, potential below Rs 20 L", SALES,
                       f"Business potential Rs {pot:g} L < Rs 20 L.")
        return out("R5", "Sourcing / development check", tdc_for(process),
                   f"Business potential Rs {pot:g} L >= Rs 20 L.")

    v = item.get("value_lakh")
    statuses = [r.get("status", "No data") for r in item.get("critical_requirements", [])]
    if item.get("perf_shortfall"):
        return out("R12", "Investigate performance shortfall", tdc_for(process),
                   "Test result below customer requirement.")
    if "Clear fail" in statuses:
        return out("R11", "CANNOT MEET - regret this item", SALES,
                   "At least one critical requirement cannot be met.")

    def by_value(why):
        if v is None:
            return out("V?", "Enter quantity and list price to decide", "You",
                       f"{why} Value decides regret vs testing.")
        if v < 5:
            return out("R8", "REGRET - low value, testing not justified", SALES,
                       f"{why} Value Rs {v:g} L < Rs 5 L.")
        if v < 20:
            return out("R9", "TESTING - take permission from Sales Head",
                       f"{TESTING} / {QUALITY}", f"{why} Value Rs {v:g} L (Rs 5-20 L).")
        return out("R10", "PRIORITY TESTING - take permission from Sales Head",
                   f"{TESTING} / {QUALITY}", f"{why} Value Rs {v:g} L >= Rs 20 L.")

    if "No data" in statuses:
        return by_value("Required test data not available.")
    if "Near miss" in statuses:
        if not item.get("customer_rejected"):
            return out("R7", "OFFER WITH DEVIATION - customer to confirm", SALES,
                       "Data exists at a different condition. First response: offer with deviation.")
        return by_value("Customer rejected the deviation.")
    return out("R6", "OFFER - no deviation", SALES, "All critical requirements met.")

# =============================================================================
# 4. AI EXTRACTION (Gemini) - reads email + TDC files, never judges compliance
# =============================================================================
PROMPT = """You extract data from a welding-consumable enquiry: an email plus attached customer TDC documents.
Return ONLY JSON. Rules:
- Do NOT judge whether any product meets requirements. Only extract what the customer asked.
- Use null/"" when not stated. Never invent values.
- One line_item per requested product (merge the email line with its matching TDC by AWS classification).
- Put every technical requirement from the TDC in critical_requirements with the exact phrase in source_text
  and the file name (or "email") in source_doc. type must be one of:
  Impact, PWHT, UTS, YS, Elongation, Hardness, IGC, Ferrite number, Diffusible hydrogen, Chemistry, Other.
- pwht: required true/false, temp as written, hours as a number (minimum hours) or null.
- as_welded_required: true if the TDC asks for as-welded test results.
- certificate: "3.1", "3.2", "2.2" or "".
- tests_required: only tests explicitly asked, from this list:
  ["Diffusible hydrogen","Diffusible hydrogen NABL","IGC Practice A","IGC Practice B","IGC Practice C","IGC Practice E",
   "ASTM G48 A","ASTM G48 B","ASTM G48 C","ASTM G28 A 24h","ASTM G28 A 120h","NACE HIC","NACE SSCC","CTOD",
   "ASTM A923 A","ASTM A923 C"]
- process: one of SAW, SMAW, GMAW, FCAW, GTAW or "".
- is_npcil: true only if NPCIL / nuclear / nuclear project is mentioned.
- tdc_attached: true if TDC/specification files are attached or the full TDC text is in the email.
- missing_information: e.g. "Customer name", "Quantity for item 2", "Customer TDC".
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
    key = st.secrets.get("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("No GEMINI_API_KEY in Streamlit secrets.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    model = st.secrets.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    parts = [PROMPT, "EMAIL:\n" + (email_text or "(no email text)")]
    for f in files or []:
        parts.append(f"ATTACHED FILE: {f.name}")
        parts.append(types.Part.from_bytes(data=f.getvalue(), mime_type=f.type or "application/pdf"))
    resp = client.models.generate_content(
        model=model, contents=parts,
        config={"response_mime_type": "application/json", "temperature": 0})
    return parse_json(resp.text)

# =============================================================================
# 5. FICTIONAL SAMPLES + offline demo extractions
# =============================================================================
SAMPLES = {
    "— write your own —": "",
    "A. Multi-item RFQ with PWHT deviation": """From: Area Sales Engineer (North)
Customer: Demo Boilers Pvt Ltd. Customer TDCs attached.
1. FCAW wire E71T-1C, 1.2 mm, 2000 kg.
2. GTAW wire ER80S-B2, 2.4 mm, 100 kg.
3. GTAW wire ER70S-A1, 1.2 mm, 90 kg.
Kindly suggest suitable products as per attached TDC.""",
    "B. Not in portfolio": """From: Senior Area Sales Engineer (South)
Customer: Demo Engineering Works. TDC attached.
Electrode ENiCrMo-7, 3.15 mm, 30 kg and TIG wire ERNiCrMo-7, 2.4 mm, 5 kg.
Please confirm product and stock.""",
    "C. Nuclear (NPCIL) enquiry": """From: Key Sector Business Manager
Customer: Demo Heavy Industries for NPCIL project. Budgetary offer required.
ERNiCr-3 GTAW wire 0.6 mm on 0.5 kg spools, 150 kg. Minimum UTS 550 MPa.
S2 lot classification. Qualification witnessed by customer and NPCIL.""",
    "D. Small qty, IGC + impact at -196C": """From: Area Sales Engineer
Customer: Demo Filters Ltd. TDC attached.
E308-16 electrode 3.15 mm, 250 kg. IGC as per ASTM A262 Practice E. FN 3-8.
Impact test at -196C. Si max 0.5%. EN 10204 3.1 certificate.""",
}

DEMO = {
    "A. Multi-item RFQ with PWHT deviation": {
        "enquiry_ref": "DEMO-A", "sales_person": "Area Sales Engineer (North)",
        "customer": "Demo Boilers Pvt Ltd", "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"product_requested": "FCAW wire E71T-1C, 1.2 mm", "process": "FCAW",
             "aws_specification": "A5.20", "aws_classification": "E71T-1C", "supplemental_designators": "H4",
             "sizes": "1.2 mm", "quantity_kg": 2000,
             "pwht": {"required": True, "temp": "635±10°C", "hours": 1}, "as_welded_required": True,
             "certificate": "3.1", "third_party_approvals": [], "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT condition at 635±10°C at min.1 Hr", "source_doc": "TDC E71T-1C"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Toughness shall be ≥ 27J at min. -29°C", "source_doc": "TDC E71T-1C"},
                 {"type": "Chemistry", "required_value": "Mn ≤1.60%", "source_text": "Mn Shall be restricted up to 1.60 % max", "source_doc": "TDC E71T-1C"}],
             "other_requirements": ["Lot class T1", "Schedule K", "15 kg spool"]},
            {"product_requested": "GTAW wire ER80S-B2, 2.4 mm", "process": "GTAW",
             "aws_specification": "A5.28", "aws_classification": "ER80S-B2", "sizes": "1.6 / 2.0 / 2.4 mm",
             "quantity_kg": 100, "pwht": {"required": True, "temp": "635±10°C", "hours": 1},
             "as_welded_required": True, "certificate": "3.1", "third_party_approvals": [], "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT condition at 635±10°C at min.1Hr", "source_doc": "TDC ER80S-B2"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Toughness shall be ≥ 27J at min. -29°C", "source_doc": "TDC ER80S-B2"},
                 {"type": "Other", "required_value": "X-factor < 15", "source_text": "Filler metal shall be meet an X Factor of <15", "source_doc": "TDC ER80S-B2"}],
             "other_requirements": ["Lot class S1", "Schedule K"]},
            {"product_requested": "GTAW wire ER70S-A1, 1.2 mm", "process": "GTAW",
             "aws_specification": "A5.28", "aws_classification": "ER70S-A1", "sizes": "1.2 mm",
             "quantity_kg": 90, "pwht": {"required": True, "temp": "650-705°C", "hours": 1},
             "as_welded_required": True, "certificate": "3.1", "third_party_approvals": [], "tests_required": [],
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "650-705°C, min 1 hr", "source_text": "PWHT condition at 650°C to 705°C at min.1Hr", "source_doc": "TDC ER70S-A1"},
                 {"type": "Impact", "required_value": "≥27 J at -30°C", "source_text": "Toughness shall be ≥ 27J at min. -30°C", "source_doc": "TDC ER70S-A1"},
                 {"type": "Chemistry", "required_value": "Mo ≥0.5%", "source_text": "Filler metal Require Min.0.5%MOLYBDENUM", "source_doc": "TDC ER70S-A1"}],
             "other_requirements": ["Lot class S1", "Schedule K", "15 kg spool"]},
        ],
        "missing_information": [],
    },
    "B. Not in portfolio": {
        "enquiry_ref": "DEMO-B", "sales_person": "Senior Area Sales Engineer (South)",
        "customer": "Demo Engineering Works", "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"product_requested": "Electrode ENiCrMo-7, 3.15 mm", "process": "SMAW",
             "aws_classification": "ENiCrMo-7", "sizes": "3.15 mm", "quantity_kg": 30,
             "pwht": {"required": False}, "certificate": "", "tests_required": [], "critical_requirements": []},
            {"product_requested": "TIG wire ERNiCrMo-7, 2.4 mm", "process": "GTAW",
             "aws_classification": "ERNiCrMo-7", "sizes": "2.4 mm", "quantity_kg": 5,
             "pwht": {"required": False}, "certificate": "", "tests_required": [], "critical_requirements": []},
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
    return f"{name} – {q:g} kg" if q else f"{name} – quantity not stated"


def dev_lines(it):
    out = []
    for r in it.get("critical_requirements", []):
        if r.get("status") == "Near miss":
            ours = (r.get("our_value") or "").strip() or "a different condition"
            out.append(f"{r['type']}: customer requires {r.get('required_value','')}; we have data at {ours}.")
        elif r.get("status") == "No data":
            out.append(f"{r['type']}: {r.get('required_value','')} - test data not available.")
        elif r.get("status") == "Clear fail":
            ours = (r.get("our_value") or "").strip()
            out.append(f"{r['type']}: customer requires {r.get('required_value','')}"
                       + (f"; achievable value is {ours}." if ours else "; we cannot meet this."))
    return out


def charge_text(it):
    lines = [f"Rs {inr(CHARGES[t])} {t.replace('Mechanical - ', '').replace(' (3.1)', '')}"
             for t in it.get("tests", []) if t not in it.get("waived", [])]
    return " & ".join(lines)


def build_drafts(data, items, decs, sign):
    SIGN = f"\n\nThanks & Regards,\n{sign}"
    by = {}
    for it, d in zip(items, decs):
        by.setdefault(d["rule"], []).append((it, d))
    drafts = {}

    # ---------------- Sales ----------------
    s = []
    if by.get("R1") and by["R1"][0][1]["owner"] == SALES:
        s.append("This is an NPCIL enquiry. As per the NPCIL SOP, kindly share the customer TDS and QAP "
                 "and create the opportunity in ACT so that we can start the QAP review.")
    if by.get("R2"):
        s.append("Kindly share the customer TDC for this enquiry so that we can review the requirements.")
    if by.get("R6"):
        s.append("Based on the TDC review, the following products meet the customer's requirements "
                 "without any deviations:\n" + "\n".join(f"- {label(it)}" for it, _ in by["R6"]))
    if by.get("R7"):
        blk = ["For the following items, our data differs from the customer's requirement:"]
        for it, _ in by["R7"]:
            blk.append(f"- {label(it)}")
            blk += [f"    {x}" for x in dev_lines(it) if "we have data" in x]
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
                blk += [f"    {x}" for x in dev_lines(it) if "requires" in x and "data at" not in x]
        s.append("\n".join(blk))
    if by.get("R3"):
        s.append("We currently do not have the following products in our range:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R3"])
                 + "\nKindly confirm the business potential and repeatability of this requirement "
                   "so that we can evaluate further.")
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
    notes = sorted({n for it, _ in offered for n in it.get("charge_notes", []) if "3.2" in n})
    s += notes
    ask = []
    if not (data.get("customer") or "").strip():
        ask.append("customer name")
    if any(not it.get("quantity_kg") for it in items):
        ask.append("quantity for each item")
    if ask:
        s.append("Kindly also share the " + " and ".join(ask) + ".")
    if s:
        drafts[f"To: {data.get('sales_person') or 'Sales'}"] = "Dear Sir,\n\n" + "\n\n".join(s) + SIGN

    # ---------------- TDC ----------------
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

    # ---------------- Testing + Sales Head permission ----------------
    tst = by.get("R9", []) + by.get("R10", [])
    if tst:
        blk = []
        for it, d in tst:
            pri = " (PRIORITY)" if d["rule"] == "R10" else ""
            tests = [t for t in it.get("tests", []) if t not in it.get("waived", [])]
            blk.append(f"- {label(it)}{pri}: " + ("; ".join(tests) if tests else "tests as per customer TDC"))
        cust = data.get("customer") or "the customer"
        drafts[f"To: {SALES_HEAD}"] = (
            f"Dear Sir,\n\nFor the enquiry from {cust}, we do not have test data for the items below. "
            "We would like to proceed with testing:\n\n" + "\n".join(blk)
            + "\n\nKindly confirm if we may proceed." + SIGN)
        drafts[f"To: {TESTING} / {QUALITY}"] = (
            "Dear Sir,\n\nKindly take up the following testing:\n\n" + "\n".join(blk)
            + "\n\nPlease confirm the expected timeline for the results." + SIGN)

    # ---------------- Quality (NPCIL) ----------------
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
# 7. UI
# =============================================================================
ss = st.session_state
ss.setdefault("data", None)
ss.setdefault("tracker", [])
ss.setdefault("t_start", None)
ss.setdefault("run", 0)          # changes on every extraction -> fresh widgets
R = ss.run

with st.sidebar:
    sign = st.text_input("Signature", "Riya Gohate\nApplication Engineer - Advance Solutions")
    st.caption("Public demo: use fictional or anonymised enquiries. "
               "Free-tier AI services may retain submitted data.")

st.title("🔧 Enquiry Triage Copilot")
st.caption("AI reads the enquiry + TDCs → rules decide the route → engineer signs off.")

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["1 · Paste & Extract", "2 · Review & Decide", "3 · Email drafts", "4 · Tracker", "Rulebook"])

with tab1:
    pick = st.selectbox("Load a sample enquiry", list(SAMPLES.keys()))
    text = st.text_area("Enquiry email", value=SAMPLES[pick], height=200)
    files = st.file_uploader("Customer TDC / specification (PDF or image, multiple allowed)",
                             type=["pdf", "png", "jpg", "jpeg"], accept_multiple_files=True)
    if st.button("🔍 Extract with AI", type="primary"):
        if not text.strip() and not files:
            st.warning("Paste an email or upload a TDC first.")
        else:
            ss.run += 1                       # clean state for the new enquiry
            ss.t_start = time.time()
            for k in ("li", "decs"):
                ss.pop(k, None)
            try:
                with st.spinner("Reading email and TDCs..."):
                    ss.data = ai_extract(text, files)
                st.success("Extracted. Go to tab 2.")
            except Exception as e:
                if pick in DEMO:
                    ss.data = json.loads(json.dumps(DEMO[pick]))
                    st.info(f"AI not available ({e}). Loaded offline demo extraction for this sample.")
                else:
                    ss.data = None
                    st.error(f"AI not available ({e}).")
            st.rerun()
    if ss.data:
        d = ss.data
        st.markdown(f"**Customer:** {d.get('customer') or '—'} · **From:** {d.get('sales_person') or '—'} · "
                    f"**Items:** {len(d.get('line_items', []))}")
        if d.get("missing_information"):
            st.warning("Missing: " + "; ".join(d["missing_information"]))
        with st.expander("Raw extraction (JSON)"):
            st.json(d)

with tab2:
    d = ss.data
    if not d:
        st.info("Extract an enquiry first.")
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
            title = f"Item {i+1}: {it.get('product_requested','')}"
            with st.expander(title, expanded=True):
                a, b, c, e = st.columns([1, 1, 2, 1])
                it["process"] = a.selectbox("Process", PROCESSES,
                                            index=PROCESSES.index(it.get("process")) if it.get("process") in PROCESSES else 0,
                                            key=k + "p")
                it["in_range"] = b.selectbox("In Ador range?", ["Not sure", "Yes", "No"], key=k + "r")
                q0 = it.get("quantity_kg")
                qv = e.number_input("Qty (kg)", min_value=0.0, step=10.0,
                                    value=float(q0) if q0 else 0.0, key=k + "q")
                it["quantity_kg"] = qv or None

                if it["in_range"] == "No":
                    has = c.checkbox("Business potential known", key=k + "hp")
                    it["potential_lakh"] = (c.number_input("Total business potential (Rs lakh)", min_value=0.0,
                                                           step=1.0, key=k + "pot") if has else None)
                    it["value_lakh"] = None
                else:
                    it["ador_product"] = c.text_input("Ador product", key=k + "ap")
                    rate = c.number_input("List price (Rs/kg)", min_value=0.0, step=50.0, key=k + "rate")
                    it["value_lakh"] = round(qv * rate / 1e5, 2) if (qv and rate) else None
                    if it["value_lakh"] is not None:
                        c.caption(f"Estimated value: Rs {it['value_lakh']:g} lakh")
                    it["potential_lakh"] = None

                if it["in_range"] != "No" and it.get("critical_requirements"):
                    st.markdown("**Requirements from TDC**")
                    for j, r in enumerate(it["critical_requirements"]):
                        x, y, z = st.columns([3, 1, 2])
                        x.markdown(f"**{r.get('type')}**: {r.get('required_value')}  \n"
                                   f"<small>“{r.get('source_text','')}” — {r.get('source_doc') or 'email'}</small>",
                                   unsafe_allow_html=True)
                        r["status"] = y.selectbox("Status", STATUS_OPTIONS, index=0, key=k + f"s{j}",
                                                  label_visibility="collapsed")
                        r["our_value"] = z.text_input("Our data", key=k + f"o{j}", placeholder="our data, e.g. 620°C 1 hr",
                                                      label_visibility="collapsed")
                if it.get("other_requirements"):
                    st.caption("Other: " + " · ".join(map(str, it["other_requirements"])))

                if it["in_range"] == "Yes":
                    sug, notes = default_tests(it)
                    t1, t2 = st.columns(2)
                    it["tests"] = t1.multiselect("Testing charges apply for", list(CHARGES), default=sug, key=k + "t")
                    it["waived"] = t2.multiselect("Already tested - no charge", it["tests"], key=k + "w")
                    it["charge_notes"] = notes
                    for n in notes:
                        st.caption("⚠️ " + n)
                    tot = sum(CHARGES[t] for t in it["tests"] if t not in it["waived"])
                    if it["tests"]:
                        st.caption(f"Chargeable testing: Rs {inr(tot)}")
                    f1, f2 = st.columns(2)
                    it["customer_rejected"] = f1.checkbox("Customer rejected deviation", key=k + "cr")
                    it["perf_shortfall"] = f2.checkbox("Test result below requirement", key=k + "pf")
                else:
                    it["tests"], it["waived"], it["charge_notes"] = [], [], []

                dec = decide(it, ctx)
                decisions.append(dec)
                st.markdown(f"➡️ **{dec['rule']} · {dec['route']}**  \nOwner: {dec['owner']}  \nWhy: {dec['reason']}")
        ss.li, ss.decs = items, decisions

with tab3:
    if not ss.data or not ss.get("decs"):
        st.info("Complete tab 2 first.")
    else:
        pending = [i + 1 for i, dd in enumerate(ss.decs) if dd["rule"] == "V?"]
        if pending:
            st.warning(f"Item(s) {pending}: enter quantity and list price in tab 2 to complete the decision.")
        drafts = build_drafts(ss.data, ss.li, ss.decs, sign)
        for to, body in drafts.items():
            st.subheader(to)
            st.code(body, language=None)
        if st.button("💾 Save to tracker", type="primary"):
            mins = round((time.time() - ss.t_start) / 60, 1) if ss.t_start else None
            for it, dec in zip(ss.li, ss.decs):
                ss.tracker.append({
                    "date": datetime.now().strftime("%d-%b-%Y"),
                    "customer": ss.data.get("customer", ""),
                    "item": it.get("product_requested", ""),
                    "ador_product": it.get("ador_product", ""),
                    "qty_kg": it.get("quantity_kg"),
                    "value_lakh": it.get("value_lakh") or it.get("potential_lakh"),
                    "rule": dec["rule"], "route": dec["route"], "owner": dec["owner"],
                    "status": "Open", "active_minutes": mins})
            st.success(f"Saved. Active handling time: {mins} min.")

with tab4:
    if not ss.tracker:
        st.info("Nothing saved yet.")
    else:
        st.dataframe(ss.tracker, width="stretch")
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(ss.tracker[0].keys()))
        w.writeheader(); w.writerows(ss.tracker)
        st.download_button("⬇️ Download CSV", buf.getvalue(), "enquiry_actions.csv", "text/csv")
        st.caption("Tracker lives in this browser session only.")

with tab5:
    st.markdown("""
| Rule | Condition | Route |
|---|---|---|
| R1 | NPCIL / nuclear | NPCIL SOP (TDS → QAP comparison → Quality) |
| R2 | Customer TDC missing | Hold, ask Sales for TDC |
| R0 | Availability not confirmed | Ask TDC (by process) |
| R3 | Not in range, potential unknown | Ask Sales for business potential & repeatability |
| R4 | Not in range, potential < Rs 20 L | Regret |
| R5 | Not in range, potential ≥ Rs 20 L | TDC sourcing / development |
| R6 | All requirements met | Offer + testing charges |
| R7 | Near miss (data at a different condition) | First response: offer with deviation |
| R8 | No data, or deviation rejected, value < Rs 5 L | Regret |
| R9 | No data, or deviation rejected, Rs 5–20 L | Testing, after Sales Head permission |
| R10 | No data, or deviation rejected, ≥ Rs 20 L | Priority testing, after Sales Head permission |
| R11 | Clear fail | Cannot meet, regret item |
| R12 | Test result below requirement | TDC investigation |

**Value** = quantity × list price (for products in range). **Business potential** is used for products not in range.
**Testing charges** follow the 2026-27 chart. Mechanical 3.1: as welded Rs 15,000; PWHT up to 10 hrs Rs 22,000;
10–20 hrs Rs 30,000. Tests already done are not charged.
""")
