"""
Enquiry Triage Copilot - PUBLIC DEMO (same logic as private v5.1)
AI reads the enquiry + customer documents -> rules decide the route -> engineer signs off.
Fictional data only. Names, routing and testing charges are illustrative.
"""
import json, re, time, io, csv, uuid, random
from zoneinfo import ZoneInfo
from datetime import datetime
import streamlit as st

st.set_page_config(page_title="Enquiry Triage Copilot - Demo", page_icon="🔧", layout="wide")
VERSION = "Demo v5.1 · fictional data only"
IST = ZoneInfo("Asia/Kolkata")


def now_ist():
    return datetime.now(IST)


def secret(key, default=None):
    try:
        return st.secrets.get(key, default)
    except Exception:
        return default


# =============================================================================
# 1. ROUTING TABLE (generic roles in the demo)
# =============================================================================
PROCESSES = ["", "SAW", "SMAW", "GMAW", "FCAW", "GTAW", "Gouging / cutting", "Other"]
CATEGORIES = ["Welding consumable", "M&R (Maintenance & Repair)", "Not a welding consumable", "Not sure"]
ENQ_TYPES = ["Standard / equivalent product (no TDC needed)", "Customer TDC compliance review"]
UOMS = ["kg", "tonne", "nos / coil / spool", "box / packet", "metre", "piece", "other"]
ROLES = ["Other", "Wire", "Electrode", "Flux", "Wire-flux combination"]
ACTIONS = ["Regret if clear fail", "Request customer waiver", "Customer acceptance then testing"]
TDC_BY_PROCESS = {
    "SAW": "TDC specialist - SAW wire/flux",
    "SMAW": "TDC specialist - SMAW electrodes",
    "GMAW": "TDC specialist - GMAW/FCAW",
    "FCAW": "TDC specialist - GMAW/FCAW",
    "GTAW": "TDC specialist - GTAW",
}
TDC_HEAD = "TDC Head"
TESTING = "Testing team"
QUALITY = "Quality team"
SALES_HEAD = "Sales Head"
MR_TEAM = "M&R team"
SALES = "Sales"
RANGE_OPTIONS = ["Not sure", "Yes", "No"]
STATUS_OPTIONS = ["To check", "Met", "Near miss", "No data", "Clear fail"]
STATUS_HELP = ("**To check** = not reviewed yet · **Met** = our data meets it · **Near miss** = we have data at a "
               "different condition · **No data** = test never done · **Clear fail** = we cannot meet it")
REQ_TYPES = ["PWHT", "Impact", "UTS", "YS", "Elongation", "Hardness", "Chemistry", "IGC",
             "Ferrite number", "Diffusible hydrogen", "Radiography / X-ray quality", "PREN", "Corrosion",
             "Lateral expansion", "Intermetallic phases", "Other"]
HINTS = {
    "PWHT": "e.g. data at 620°C for 1 hr", "Impact": "e.g. 47 J at -30°C", "UTS": "e.g. 550 MPa",
    "YS": "e.g. 400 MPa", "Elongation": "e.g. 22%", "Hardness": "e.g. 190 BHN", "Chemistry": "e.g. Mn 1.45%",
    "IGC": "e.g. Practice E - passed", "Ferrite number": "e.g. FN 8-12",
    "Diffusible hydrogen": "e.g. 3.5 ml/100 g (tested)", "Other": "our data",
}
TDC_WORDS = r"\b(tdc|tds|technical delivery|technical specification|purchase specification|customer specification|specification)\b"


def tdc_for(process):
    return TDC_BY_PROCESS.get((process or "").strip(), TDC_HEAD)


# =============================================================================
# 2. TESTING CHARGES - ILLUSTRATIVE demo values only, not a real price list
# =============================================================================
CHARGES = {
    "Mechanical - as welded (3.1)": 10000,
    "Mechanical - after PWHT up to 10 hrs (3.1)": 15000,
    "Mechanical - after PWHT 10-20 hrs (3.1)": 20000,
    "Diffusible hydrogen - Mercury, NABL": 30000,
    "Diffusible hydrogen - Mercury, non-NABL": 8000,
    "IGC Practice A (ASTM A262)": 2000,
    "IGC Practice E (ASTM A262)": 5000,
    "IGC Practice B (ASTM A262)": 8000,
    "IGC Practice C (ASTM A262)": 10000,
    "ASTM G48 Method A": 10000,
    "ASTM G48 Method B": 10000,
    "ASTM G48 Method C": 15000,
    "ASTM G28 Method A (24 hrs)": 8000,
    "ASTM G28 Method A (120 hrs)": 12000,
    "NACE HIC (TM0284)": 30000,
    "NACE SSCC (TM0177)": 35000,
    "CTOD": 100000,
    "ASTM A923 Practice C": 8000,
    "ASTM A923 Practice A": 5000,
}
THREE_TWO_NOTE = "3.2 certificate: third-party inspection charges are extra (agency dependent)."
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
        notes.append(THREE_TWO_NOTE)
    return tests, notes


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


def qty_kg(it):
    """Kg only when it is genuinely known: UOM kg/tonne, or count x confirmed pack weight."""
    q = it.get("quantity")
    if not q:
        return None
    if it.get("uom") == "kg":
        return float(q)
    if it.get("uom") == "tonne":
        return float(q) * 1000
    if it.get("uom") in ("nos / coil / spool", "box / packet") and it.get("pack_kg"):
        return float(q) * float(it["pack_kg"])
    return None


def qty_text(it):
    q = it.get("quantity")
    if not q:
        return ""
    u = it.get("uom") or ""
    s = f"{q:g} {u.split(' /')[0]}"
    if u == "tonne":
        s += f" ({q*1000:g} kg)"
    if it.get("pack_kg") and u != "kg":
        s += f" × {it['pack_kg']:g} kg"
    return s


# =============================================================================
# 3. RULEBOOK (deterministic - the AI never decides)
# =============================================================================
def numeric_advisory(req):
    """Conservative warnings only; never auto-approve compliance."""
    required = str(req.get("required_value") or "")
    ours = str(req.get("our_value") or "")
    status = req.get("status")
    if not ours or status in (None, "To check"):
        return ""
    if re.search(r"\b(will not meet|cannot meet|does not meet|fail(?:ed)?)\b", ours, re.I) and status == "Met":
        return "Entered data says it will NOT meet, but status is Met."
    typ = req.get("type", "")
    if typ == "Ferrite number":
        ranges = []
        for t in (required, ours):
            m = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)", t, re.I)
            ranges.append((float(m[1]), float(m[2])) if m else None)
        if all(ranges):
            (lo, hi), (a, b) = ranges
            if a >= lo and b <= hi and status == "Near miss":
                return "Available FN range is within the requested range. Check whether Met is appropriate."
            if (a < lo or b > hi) and status == "Met":
                return "Available FN range extends outside the requested range. Review status."
    if typ == "Impact" and status == "Met":
        temp = re.search(r"(?:at|@)\s*(-?\d+(?:\.\d+)?)\s*°?\s*C", ours, re.I)
        energy = re.search(r"(\d+(?:\.\d+)?)\s*J\b", ours, re.I)
        if temp and not energy:
            return "Impact temperature alone is insufficient: enter the measured Joules and certificate evidence."
    return ""


def mismatch_warning(it):
    """Flag only clear wire/electrode vs process clashes, using the classification and the
    file names the requirements came from."""
    proc = it.get("process", "")
    cls = str(it.get("aws_classification") or "").strip().upper()
    docs = " ".join(str(r.get("source_doc") or "") for r in it.get("critical_requirements", []))
    if proc == "SMAW":
        if cls.startswith("ER"):
            return f"Classification {cls} is a wire (ER) but the process is SMAW. Check the customer item."
        if re.search(r"(?<![A-Za-z])ER\d{3}", docs, re.I):
            return "Requirements were taken from a wire (ER) document for an SMAW electrode. Check the source."
    if proc == "GTAW":
        if re.match(r"E(?!R)\d", cls):
            return f"Classification {cls} is an electrode (E) but the process is GTAW. Check the customer item."
        if re.search(r"(?<![A-Za-z])E(?!R)\d{3}", docs):
            return "Requirements were taken from an electrode (E) document for a GTAW wire. Check the source."
    return ""


def group_key(it):
    """Repeated lines = same classification + process. Never merges quantities or sizes."""
    return (str(it.get("aws_classification") or "").upper().strip(),
            str(it.get("process") or "").upper().strip())


def apply_group_review(source, target):
    """Copy only the reviewed technical assessment; never quantity, size or unit."""
    import copy
    target["critical_requirements"] = copy.deepcopy(source.get("critical_requirements", []))
    for r in target["critical_requirements"]:
        r["id"] = uuid.uuid4().hex[:8]
    target["in_range"] = source.get("in_range", target.get("in_range", "Not sure"))
    target["ador_product"] = source.get("ador_product", "")
    target["rate"] = source.get("rate", target.get("rate"))
    target["equivalence_evidence"] = source.get("equivalence_evidence", "")
    target["classification_difference"] = bool(source.get("classification_difference"))
    target["extraction_complete"] = bool(source.get("extraction_complete"))
    target["advisories_acknowledged"] = bool(source.get("advisories_acknowledged"))
    target["commercial_action"] = source.get("commercial_action", "Regret if clear fail")
    target["verified"] = bool(source.get("verified")) if source.get("size") == target.get("size") else False


def decide(item, ctx):
    process = item.get("process", "")

    def out(rule, route, owner, reason):
        return {"rule": rule, "route": route, "owner": owner, "reason": reason}

    cat = item.get("category", "Not sure")
    if cat == "Not a welding consumable":
        return out("R14", "OUTSIDE SCOPE - not a welding consumable", SALES,
                   "Not in the consumables portfolio. No business potential, TDC or testing needed.")
    if cat.startswith("M&R"):
        return out("R15", "REFER TO M&R", SALES,
                   f"Maintenance & Repair product - handled by {MR_TEAM}, not by Application/TDC.")
    if cat == "Not sure":
        return out("C0", "Classify this item first", "You",
                   "Choose: welding consumable, M&R, or not a welding consumable.")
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
                       "Welding consumable that Ador does not make. Potential decides regret vs sourcing.")
        if pot < 20:
            return out("R4", "REGRET - not in range, potential below Rs 20 L", SALES,
                       f"Business potential Rs {pot:g} L < Rs 20 L.")
        return out("R5", "Sourcing / development check", tdc_for(process),
                   f"Business potential Rs {pot:g} L >= Rs 20 L.")
    if in_range == "Not sure":
        return out("R0", "Confirm whether Ador makes this product", tdc_for(process),
                   "Availability not yet confirmed.")
    if mismatch_warning(item) and not item.get("mismatch_confirmed"):
        return out("MIS", "Classification / process mismatch - check the item", "You", mismatch_warning(item))
    if item.get("quantity_warning") and not item.get("quantity_confirmed"):
        return out("QTY", "Confirm original quantity and unit", "You", item["quantity_warning"])
    if not (item.get("ador_product") or "").strip():
        return out("P0", "Enter the Ador product", "You", "Product is in range but not yet named.")
    standard = ctx.get("enq_type", ENQ_TYPES[0]) == ENQ_TYPES[0]
    if not standard and not ctx.get("tdc_attached"):
        return out("R2", "HOLD - customer TDC needed", SALES,
                   "TDC compliance review selected, but no customer TDC available. "
                   "If the customer only needs the AWS classification, switch the enquiry type to Standard.")
    v = item.get("value_lakh")
    statuses = [r.get("status", "To check") for r in item.get("critical_requirements", [])]
    if item.get("perf_shortfall"):
        return out("R12", "Investigate performance shortfall", tdc_for(process),
                   "Test result below customer requirement.")
    if "Clear fail" in statuses:
        if item.get("commercial_action") == "Request customer waiver":
            return out("R16", "NONCOMPLIANT - request customer waiver", SALES,
                       "Technical failure remains. Disclose every failed requirement; no unconditional offer.")
        return out("R11", "CANNOT MEET - regret this item", SALES,
                   "At least one critical requirement cannot be met.")
    if any(numeric_advisory(r) for r in item.get("critical_requirements", [])) and not item.get("advisories_acknowledged"):
        return out("CON", "Resolve / acknowledge contradictory evidence", "You",
                   "Review warnings on the requirement rows; confirm the evidence before proceeding.")
    if "To check" in statuses:
        n = statuses.count("To check")
        return out("CHK", f"Review {n} requirement(s) still marked 'To check'", "You",
                   "Every requirement must be reviewed before a decision.")

    def by_value(why):
        if v is None:
            return out("V?", "Enter quantity in kg (or pack weight) and list price", "You",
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
        if item.get("commercial_action") == "Customer acceptance then testing":
            return out("R17", "CUSTOMER ACCEPTANCE -> permission -> testing", SALES,
                       "Disclose untested requirements; obtain customer acceptance and timeline, "
                       "then Sales Head permission before testing.")
        return by_value("Required test data not available.")
    if "Near miss" in statuses:
        if not item.get("customer_rejected"):
            return out("R7", "OFFER WITH DEVIATION - customer to confirm", SALES,
                       "Data exists at a different condition. First response: offer with deviation.")
        return by_value("Customer rejected the deviation.")
    if not standard and not item.get("extraction_complete"):
        return out("DOC", "Check TDC requirement completeness", "You",
                   "Confirm all clauses (chemistry, IGC, PREN, impact, certificate, approvals) were captured.")
    if item.get("classification_difference") and not item.get("equivalence_evidence"):
        return out("EQV", "Record equivalence evidence / customer approval", "You",
                   "Requested and offered classifications differ. Verify AWS/ASME applicability and document the basis.")
    if not item.get("verified"):
        why = ("No requirements were extracted. " if not statuses else "") + \
              "Tick 'I checked classification, size and all requirements' to confirm."
        return out("VER", "Confirm technical check before offering", "You", why)
    if standard:
        return out("R13", "OFFER - standard / equivalent product", SALES,
                   "Engineer confirmed classification, size and stated requirements. No TDC needed.")
    return out("R6", "OFFER - no deviation", SALES, "Engineer confirmed all TDC requirements are met.")


# =============================================================================
# 4. DOCUMENT READING + AI EXTRACTION
# =============================================================================
def excel_to_text(f):
    """Read .xlsx/.xls directly (visible sheets only) so column relationships are preserved."""
    name = f.name.lower()
    out = []
    data = f.getvalue()
    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        for ws in wb.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            rows = []
            for r in ws.iter_rows(values_only=True):
                cells = ["" if c is None else str(c).strip() for c in r]
                if any(cells):
                    rows.append(" | ".join(cells).rstrip(" |"))
            if rows:
                out.append(f"### Sheet: {ws.title}\n" + "\n".join(rows))
    else:
        import xlrd
        wb = xlrd.open_workbook(file_contents=data)
        for sh in wb.sheets():
            if getattr(sh, "visibility", 0) != 0:
                continue
            rows = []
            for i in range(sh.nrows):
                cells = [str(c).strip() for c in sh.row_values(i)]
                if any(cells):
                    rows.append(" | ".join(cells).rstrip(" |"))
            if rows:
                out.append(f"### Sheet: {sh.name}\n" + "\n".join(rows))
    return "\n\n".join(out)[:80000]


PROMPT = """You extract data from a welding-consumable enquiry: an email thread plus attached customer documents
(PDF, image or Excel converted to text). Return ONLY JSON.

READ THE THREAD CORRECTLY
- The thread may contain: the customer's original RFQ, an internal Ador forward (Sales / Sales Support / CMO),
  and earlier Ador replies. Extract requirements ONLY from the customer's RFQ and customer documents.
- Ignore any Ador product names written in earlier Ador replies or annotated/handwritten on documents.
  Never fill an Ador product. Leave product matching to the engineer.
- Ignore portal boilerplate (Ariba / e-procurement login, payment terms, GST, incoterms, disclaimers).
  For portal RFQs and Excel workbooks, the items are in the item/commercial table and its long text columns.
- customer: the buying company named in the RFQ (signature / letterhead / RFQ header), never an email domain.
  end_user: the plant / company the material is for, if different (e.g. dealer buying for a steel plant).
- sales_person: the Ador person who forwarded the enquiry.

ONE line_item PER REQUESTED ITEM (every item, including non-welding items)
- item_no: the customer's item / Sl. No. as written.
- description: the customer's item description (short).
- customer_spec: ALL specification text for that item combined from every column / long text
  (e.g. "MAKE-ADOR (ER70S6 OR ER71T1)", "E7018, UTS 540 MPa, YS 420 MPa, MAKE: SUPERON/EQUIVALENT").
- aws_classification: the FULL classification exactly as written for THAT item incl. supplementary designators
  (e.g. "E7018-1 H4", "E7018 H4R", "ER5356"). If alternatives are given, keep all: "ER70S-6 / E71T-1". Never shorten.
  Take it from the item's own description. If the item is an SMAW electrode (e.g. "SMAW ELECTRODE E316L"),
  the classification is the electrode (E316L-XX), even if an attached document is for the wire (ER316L).
- aws_specification: e.g. "AWS A5.1".
- size: diameter / length as written (e.g. "3.15 x 350 mm"). If no diameter is stated (e.g. flux), leave size "".
  Never copy a quantity into size.
- quantity: number exactly as written. uom: one of "kg", "tonne", "nos / coil / spool", "box / packet", "metre", "piece", "other".
  Apply the QUANTITY COLUMN HEADING unit to EVERY row (e.g. Initial Purchase Quantity (Tons) -> tonne for all rows).
  Preserve original quantity and unit, do NOT mix 5 tonnes with 5 kg.
  pack_kg: pack weight in kg only if stated (e.g. "COIL 15KG" -> 15). Never convert metres to kg.
- category:
  "Welding consumable" = arc welding electrodes, wires, fluxes, TIG/MIG fillers, gouging carbons.
  "M&R (Maintenance & Repair)" = hard-facing / surfacing / repair consumables (e.g. EN 14700 hardfacing).
  "Not a welding consumable" = wire rope, cable, spring wire, locking wire, raw material, tools, spares, brazing rods.
  "Not sure" if unclear.
- product_role: one of "Wire", "Electrode", "Flux", "Wire-flux combination", "Other".
  F7A4-EH10K is a wire-flux combination classification, NOT a classification of a flux alone.
  Never assign a combination classification as the AWS class of a standalone flux.
- process: SAW, SMAW, GMAW, FCAW, GTAW, "Gouging / cutting", "Other" or "". Do not guess SAW for coils/hardfacing.
- critical_requirements: every technical requirement actually stated: PWHT, impact, UTS, YS, elongation, hardness,
  chemistry limits, IGC, ferrite number, diffusible hydrogen VALUE (only if a ml/100 g value is stated),
  radiography / X-ray quality, X-factor, PREN, IGC/ASTM A262, corrosion ASTM G48 / A923, lateral expansion,
  intermetallic phases. Copy the exact phrase into source_text and the file name or "email" into source_doc.
  type must be one of: PWHT, Impact, UTS, YS, Elongation, Hardness, Chemistry, IGC, Ferrite number,
  Diffusible hydrogen, Radiography / X-ray quality, PREN, Corrosion, Lateral expansion, Intermetallic phases, Other.
  Hydrogen designators like H4, H4R, H8 are part of aws_classification, NOT a diffusible-hydrogen requirement.
  - For every attached customer specification, extract ALL applicable clauses for that item, including IGC practice,
    actual chemistry limits, PREN, impact temperatures AND energies, lateral expansion, intermetallic phases.
    Certificates, original test certificate, approvals and inspection go into certificate / other_requirements.
    "NA" means not applicable; do not invent a test requirement from NA.
- referenced_documents: documents mentioned but not attached (e.g. "QAP", "drawing", "TDS").
- pwht {required, temp, hours}, as_welded_required, certificate ("3.1","3.2","2.2",""),
  tests_required (only explicitly asked, from: ["Diffusible hydrogen","Diffusible hydrogen NABL","IGC Practice A",
  "IGC Practice B","IGC Practice C","IGC Practice E","ASTM G48 A","ASTM G48 B","ASTM G48 C","ASTM G28 A 24h",
  "ASTM G28 A 120h","NACE HIC","NACE SSCC","CTOD","ASTM A923 A","ASTM A923 C"]),
  other_requirements: application / remarks (e.g. "for BQ cooler shell"), documentation asked (e.g. "sample MTC").

ENQUIRY LEVEL
- enquiry_type: "Customer TDC compliance review" ONLY if a customer TDC / technical specification with test
  requirements (PWHT, impact, testing, certificates) is provided; otherwise "Standard / equivalent product (no TDC needed)".
- is_npcil: true only if NPCIL / nuclear is mentioned. tdc_attached: true if a customer technical document is provided.
- missing_information: only "Customer name" or "Quantity for item <item_no>" when truly not stated.
Use null / "" when not stated. Never invent values.

JSON shape:
{"enquiry_ref":"","sales_person":"","customer":"","end_user":"","enquiry_type":"","is_npcil":false,"tdc_attached":false,
 "line_items":[{"item_no":"","description":"","customer_spec":"","category":"","process":"","aws_specification":"",
   "aws_classification":"","size":"","quantity":null,"uom":"","pack_kg":null,"product_role":"","competitor_brand_reference":"",
   "pwht":{"required":false,"temp":"","hours":null},"as_welded_required":false,"certificate":"",
   "tests_required":[],"critical_requirements":[{"type":"","required_value":"","source_text":"","source_doc":""}],
   "referenced_documents":[],"other_requirements":[]}],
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
    parts = [PROMPT, "EMAIL THREAD:\n" + (email_text or "(no email text)")]
    for f in files or []:
        n = f.name.lower()
        if n.endswith((".xlsx", ".xlsm", ".xls")):
            parts.append(f"ATTACHED EXCEL FILE: {f.name}\n{excel_to_text(f)}")
        else:
            parts.append(f"ATTACHED FILE: {f.name}")
            parts.append(types.Part.from_bytes(data=f.getvalue(), mime_type=f.type or "application/pdf"))
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model=model, contents=parts,
                config={"response_mime_type": "application/json", "temperature": 0})
            return parse_json(resp.text)
        except Exception as exc:
            msg = str(exc).lower()
            transient = any(x in msg for x in ("503", "unavailable", "429", "resource_exhausted", "high demand"))
            if not transient or attempt == 2:
                raise
            time.sleep((2, 5)[attempt] + random.random())


def normalise(data, files, email_text=""):
    """Code-side safety net after AI extraction."""
    header_tonnes = bool(re.search(r"(?:purchase\s+)?quantity\s*\(\s*(?:tons?|tonnes?|mt)\s*\)", email_text or "", re.I))
    data.setdefault("line_items", [])
    if files:
        data["tdc_files"] = [f.name for f in files]
    data["tdc_attached"] = bool(data.get("tdc_attached") or files)
    if data.get("enquiry_type") not in ENQ_TYPES:
        data["enquiry_type"] = ENQ_TYPES[0]
    if re.fullmatch(r"[\w.-]+\.(com|in|co\.in|net|org)", (data.get("customer") or "").strip(), re.I):
        data["customer"] = ""
    for n, it in enumerate(data["line_items"], 1):
        it.setdefault("item_no", str(n))
        it["item_no"] = str(it.get("item_no") or n)
        if it.get("category") not in CATEGORIES:
            it["category"] = "Not sure"
        if it.get("uom") not in UOMS:
            u = str(it.get("uom") or "").lower()
            it["uom"] = ("tonne" if any(x in u for x in ("ton", "mt", "tonne"))
                         else "kg" if "kg" in u or "kilo" in u
                         else "metre" if "met" in u or u == "m"
                         else "box / packet" if "box" in u or "pack" in u
                         else "nos / coil / spool" if any(w in u for w in ("no", "coil", "spool"))
                         else "piece" if "pc" in u or "piece" in u
                         else "kg" if not u else "other")
        try:
            it["quantity"] = float(it["quantity"]) if it.get("quantity") not in (None, "") else None
        except (TypeError, ValueError):
            it["quantity"] = None
        try:
            it["pack_kg"] = float(it["pack_kg"]) if it.get("pack_kg") not in (None, "") else None
        except (TypeError, ValueError):
            it["pack_kg"] = None
        if it.get("process") not in PROCESSES:
            it["process"] = ""
        if it["category"] != "Welding consumable":
            it["in_range"] = "No" if it["category"] != "Not sure" else "Not sure"
        sz = str(it.get("size") or "").strip()
        if sz and it.get("quantity") is not None:
            m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mm)?", sz, re.I)
            if m and float(m[1]) == float(it["quantity"]):
                it["size"] = ""
        reqs = it.setdefault("critical_requirements", [])
        reqs[:] = [r for r in reqs if not (r.get("type") == "Diffusible hydrogen"
                   and re.fullmatch(r"\s*H\d{1,2}R?\s*", str(r.get("required_value") or ""), re.I))]
        pw = it.get("pwht") or {}
        if pw.get("required") and not any(r.get("type") == "PWHT" for r in reqs):
            hrs = pw.get("hours")
            reqs.insert(0, {"type": "PWHT",
                            "required_value": f"{pw.get('temp', '')}" + (f", min {hrs:g} hr" if isinstance(hrs, (int, float)) else ""),
                            "source_text": "PWHT condition from document", "source_doc": "TDC"})
        for r in reqs:
            r.setdefault("id", uuid.uuid4().hex[:8])
            r.setdefault("origin", "AI")
            r.setdefault("status", "To check")
        for old in ("tps_no", "tps_rev", "item_code", "batch_no", "tps_mismatch_confirmed"):
            it.pop(old, None)
        it.setdefault("other_tests", [])
        it.setdefault("referenced_documents", [])
        it.setdefault("ador_product", "")
        if it.get("product_role") not in ROLES:
            it["product_role"] = "Other"
        it.setdefault("commercial_action", "Regret if clear fail")
        if header_tonnes and it.get("uom") == "kg" and it.get("quantity") is not None and it["quantity"] < 100:
            it["quantity_warning"] = "RFQ quantity heading says tonnes, but this line was extracted as kg. Confirm 5 tonnes vs 5 kg."
        it.setdefault("quantity_confirmed", False)
        it.setdefault("mismatch_confirmed", False)
        it.setdefault("advisories_acknowledged", False)
        it.setdefault("classification_difference", False)
        it.setdefault("equivalence_evidence", "")
    have_qty = {it["item_no"] for it in data["line_items"] if it.get("quantity")}
    data["missing_information"] = [
        m for m in data.get("missing_information", [])
        if not (data["tdc_attached"] and re.search(TDC_WORDS + r"|tdc", m, re.I))
        and not any(m.lower().startswith("quantity") and re.search(rf"\b{re.escape(k)}\b", m) for k in have_qty)]
    if all(it.get("quantity") for it in data["line_items"]):
        data["missing_information"] = [m for m in data["missing_information"] if not m.lower().startswith("quantity")]
    return data


# =============================================================================
# 5. SAMPLES (fictional)
# =============================================================================
SAMPLES = {
    "— write your own —": "",
    "A. Multi-item TDC review with PWHT deviation": """From: Area Sales Engineer (North)
Customer: Demo Boilers Pvt Ltd. Customer TDC requirements below.
1. FCAW wire E71T-1C, 1.2 mm, 2000 kg. As-welded and PWHT 635±10°C min 1 hr. Impact ≥27 J at -29°C. Mn max 1.60%. EN 10204 3.1 certificate.
2. GTAW wire ER80S-B2, 2.4 mm, 100 kg. As-welded and PWHT 635±10°C min 1 hr. Impact ≥27 J at -29°C. X-factor <15. EN 10204 3.1 certificate.
Kindly suggest suitable products.""",
    "B. Not in portfolio (welding consumable Ador doesn't make)": """From: Senior Area Sales Engineer (South)
Customer: Demo Engineering Works.
1. SMAW electrode ENiCrMo-7, 3.15 mm - 30 kg
2. GTAW filler wire ERNiCrMo-7, 2.4 mm - 5 kg
Kindly suggest suitable Ador products and confirm availability.""",
    "C. Nuclear (NPCIL) enquiry": """From: Key Sector Business Manager
Customer: Demo Heavy Industries for NPCIL project. Budgetary offer required.
ERNiCr-3 GTAW wire 0.6 mm on 0.5 kg spools, 150 kg. Minimum UTS 550 MPa.
S2 lot classification. Qualification witnessed by customer and NPCIL.""",
    "D. Mixed RFQ - 1 welding item + non-welding items": """From: Area Business Manager
Customer: Demo Aero Traders. RFQ 9001.
1. ER5356 aluminium welding wire 1.6 mm (1 m rods) - 58 kg
2. Steel wire rope 7x19, 3.2 mm dia - 2380 metre
3. Silver brazing rod 1/16" - 3 kg
4. Steel locking wire 20G - 8 kg
Please provide sample mill test certificate.""",
    "E. Standard equivalent + M&R + boxes/coils": """From: Sales Support
Customer: Demo Constructions Ltd - Metro project. Please suggest Ador equivalent.
1. Hard facing coil 15 kg, EN 14700 S Fe8 - 50 nos
2. MIG welding coil 15 kg, MAKE-ADOR (ER70S6 OR ER71T1) - 20 nos
3. Welding rod E7018 3.15 x 350 mm - 25 box
4. Gouging rod 6 mm - 15 box""",
    "F. Duplex TDC - deviation, waiver & conditional testing": """From: Area Sales Engineer
Customer: Demo Process Equipment Pvt Ltd. Customer TDC requirements below.
1. SMAW electrode E2209-15, 3.15 x 350 mm - 2000 kg.
Impact >= 54 J at -40°C. Ferrite 30-65 FN. PREN >= 35.
Corrosion test ASTM G48 Method A. EN 10204 3.1 certificate.""",
    "G. Quantity table in tonnes + SAW flux": """From: Sales Support
Customer: Demo Steel Projects Ltd. Please suggest Ador equivalents.
Process | Electrode / Filler | Diameter (mm) | Initial Purchase Quantity (Tons)
FCAW | E71T-1C (Wire) | 1.2 | 3
SAW | F7A4-EH10K (Wire) | 4 | 5
FLUX | SUITABLE FLUX | - | 6.5""",
}

_PW = {"required": True, "temp": "635±10°C", "hours": 1}
DEMO = {
    "A. Multi-item TDC review with PWHT deviation": {
        "enquiry_ref": "", "sales_person": "Area Sales Engineer (North)", "customer": "Demo Boilers Pvt Ltd",
        "enquiry_type": ENQ_TYPES[1], "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"item_no": "1", "description": "FCAW wire 1.2 mm", "category": "Welding consumable", "process": "FCAW",
             "product_role": "Wire", "aws_classification": "E71T-1C", "size": "1.2 mm", "quantity": 2000, "uom": "kg",
             "certificate": "3.1", "as_welded_required": True, "pwht": dict(_PW),
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT 635±10°C min 1 hr", "source_doc": "email"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Impact ≥27 J at -29°C", "source_doc": "email"},
                 {"type": "Chemistry", "required_value": "Mn max 1.60%", "source_text": "Mn max 1.60%", "source_doc": "email"}]},
            {"item_no": "2", "description": "GTAW wire 2.4 mm", "category": "Welding consumable", "process": "GTAW",
             "product_role": "Wire", "aws_classification": "ER80S-B2", "size": "2.4 mm", "quantity": 100, "uom": "kg",
             "certificate": "3.1", "as_welded_required": True, "pwht": dict(_PW),
             "critical_requirements": [
                 {"type": "PWHT", "required_value": "635±10°C, min 1 hr", "source_text": "PWHT 635±10°C min 1 hr", "source_doc": "email"},
                 {"type": "Impact", "required_value": "≥27 J at -29°C", "source_text": "Impact ≥27 J at -29°C", "source_doc": "email"},
                 {"type": "Other", "required_value": "X-factor < 15", "source_text": "X-factor <15", "source_doc": "email"}]},
        ], "missing_information": []},
    "B. Not in portfolio (welding consumable Ador doesn't make)": {
        "enquiry_ref": "DEMO-B", "sales_person": "Senior Area Sales Engineer (South)",
        "customer": "Demo Engineering Works", "enquiry_type": ENQ_TYPES[0], "is_npcil": False, "tdc_attached": False,
        "line_items": [
            {"item_no": "1", "description": "SMAW electrode 3.15 mm", "process": "SMAW", "category": "Welding consumable",
             "product_role": "Electrode", "aws_classification": "ENiCrMo-7", "size": "3.15 mm", "quantity": 30, "uom": "kg"},
            {"item_no": "2", "description": "GTAW filler wire 2.4 mm", "process": "GTAW", "category": "Welding consumable",
             "product_role": "Wire", "aws_classification": "ERNiCrMo-7", "size": "2.4 mm", "quantity": 5, "uom": "kg"},
        ], "missing_information": []},
    "C. Nuclear (NPCIL) enquiry": {
        "enquiry_ref": "", "sales_person": "Key Sector Business Manager", "customer": "Demo Heavy Industries",
        "end_user": "NPCIL project", "enquiry_type": ENQ_TYPES[1], "is_npcil": True, "tdc_attached": False,
        "line_items": [
            {"item_no": "1", "description": "GTAW wire 0.6 mm on 0.5 kg spools", "category": "Welding consumable",
             "process": "GTAW", "product_role": "Wire", "aws_classification": "ERNiCr-3", "size": "0.6 mm",
             "quantity": 150, "uom": "kg",
             "critical_requirements": [{"type": "UTS", "required_value": "min 550 MPa", "source_text": "Minimum UTS 550 MPa", "source_doc": "email"}],
             "other_requirements": ["S2 lot classification", "Qualification witnessed by customer and NPCIL"]},
        ], "missing_information": []},
    "D. Mixed RFQ - 1 welding item + non-welding items": {
        "enquiry_ref": "RFQ 9001", "sales_person": "Area Business Manager", "customer": "Demo Aero Traders",
        "enquiry_type": ENQ_TYPES[0], "is_npcil": False, "tdc_attached": False,
        "line_items": [
            {"item_no": "1", "description": "Aluminium welding wire 1.6 mm (1 m rods)", "customer_spec": "ER5356, 1 m rods",
             "category": "Welding consumable", "process": "GTAW", "product_role": "Wire", "aws_classification": "ER5356",
             "size": "1.6 mm x 1 m", "quantity": 58, "uom": "kg", "other_requirements": ["Sample mill test certificate requested"]},
            {"item_no": "2", "description": "Steel wire rope 7x19, 3.2 mm", "category": "Not a welding consumable",
             "quantity": 2380, "uom": "metre"},
            {"item_no": "3", "description": "Silver brazing rod 1/16\"", "category": "Not a welding consumable",
             "quantity": 3, "uom": "kg"},
            {"item_no": "4", "description": "Steel locking wire 20G", "category": "Not a welding consumable",
             "quantity": 8, "uom": "kg"},
        ], "missing_information": []},
    "E. Standard equivalent + M&R + boxes/coils": {
        "enquiry_ref": "", "sales_person": "Sales Support", "customer": "Demo Constructions Ltd",
        "enquiry_type": ENQ_TYPES[0], "is_npcil": False, "tdc_attached": False,
        "line_items": [
            {"item_no": "1", "description": "Hard facing coil 15 kg", "customer_spec": "EN 14700 S Fe8",
             "category": "M&R (Maintenance & Repair)", "quantity": 50, "uom": "nos / coil / spool", "pack_kg": 15},
            {"item_no": "2", "description": "MIG welding coil 15 kg", "customer_spec": "MAKE-ADOR (ER70S6 OR ER71T1)",
             "category": "Welding consumable", "process": "GMAW", "product_role": "Wire",
             "aws_classification": "ER70S-6 / E71T-1", "quantity": 20, "uom": "nos / coil / spool", "pack_kg": 15},
            {"item_no": "3", "description": "Welding rod E7018 3.15 x 350 mm", "category": "Welding consumable",
             "process": "SMAW", "product_role": "Electrode", "aws_classification": "E7018", "size": "3.15 x 350 mm",
             "quantity": 25, "uom": "box / packet"},
            {"item_no": "4", "description": "Gouging rod 6 mm", "category": "Welding consumable",
             "process": "Gouging / cutting", "size": "6 mm", "quantity": 15, "uom": "box / packet"},
        ], "missing_information": []},
    "F. Duplex TDC - deviation, waiver & conditional testing": {
        "enquiry_ref": "", "sales_person": "Area Sales Engineer", "customer": "Demo Process Equipment Pvt Ltd",
        "enquiry_type": ENQ_TYPES[1], "is_npcil": False, "tdc_attached": True,
        "line_items": [
            {"item_no": "1", "description": "SMAW electrode 3.15 x 350 mm", "category": "Welding consumable", "process": "SMAW",
             "product_role": "Electrode", "aws_classification": "E2209-15", "size": "3.15 x 350 mm", "quantity": 2000, "uom": "kg",
             "certificate": "3.1", "tests_required": ["ASTM G48 A"],
             "critical_requirements": [
                 {"type": "Impact", "required_value": "≥54 J at -40°C", "source_text": "Impact >= 54 J at -40°C", "source_doc": "email"},
                 {"type": "Ferrite number", "required_value": "30-65 FN", "source_text": "Ferrite 30-65 FN", "source_doc": "email"},
                 {"type": "PREN", "required_value": "≥35", "source_text": "PREN >= 35", "source_doc": "email"},
                 {"type": "Corrosion", "required_value": "ASTM G48 Method A", "source_text": "Corrosion test ASTM G48 Method A", "source_doc": "email"}]},
        ], "missing_information": []},
    "G. Quantity table in tonnes + SAW flux": {
        "enquiry_ref": "", "sales_person": "Sales Support", "customer": "Demo Steel Projects Ltd",
        "enquiry_type": ENQ_TYPES[0], "is_npcil": False, "tdc_attached": False,
        "line_items": [
            {"item_no": "1", "description": "E71T-1C (Wire)", "category": "Welding consumable", "process": "FCAW",
             "product_role": "Wire", "aws_classification": "E71T-1C", "size": "1.2 mm", "quantity": 3, "uom": "tonne"},
            {"item_no": "2", "description": "F7A4-EH10K (Wire)", "category": "Welding consumable", "process": "SAW",
             "product_role": "Wire", "aws_classification": "F7A4-EH10K", "size": "4 mm", "quantity": 5, "uom": "tonne"},
            {"item_no": "3", "description": "Suitable flux", "customer_spec": "Flux to suit F7A4-EH10K wire",
             "category": "Welding consumable", "process": "SAW", "product_role": "Flux", "aws_classification": "",
             "quantity": 6.5, "uom": "tonne"},
        ], "missing_information": []},
}


# =============================================================================
# 6. EMAIL DRAFTS + EXCEL MAPPING
# =============================================================================
def cust_label(it):
    cls = it.get("aws_classification") or ""
    desc = it.get("description") or it.get("product_requested") or "Item"
    return f"Item {it.get('item_no')}: {desc}" + (f" ({cls})" if cls and cls not in desc else "")


def label(it):
    ador = (it.get("ador_product") or "").strip()
    cls = it.get("aws_classification") or ""
    if ador:
        s = f"Item {it.get('item_no')}: {ador.upper()}" + (f", {cls}" if cls else "")
    else:
        s = cust_label(it)
    q = qty_text(it)
    return f"{s} – {q}" if q else s


def dev_lines(it, kinds):
    out = []
    for r in it.get("critical_requirements", []):
        st_ = r.get("status")
        if st_ not in kinds:
            continue
        ours = (r.get("our_value") or "").strip()
        if st_ == "Near miss":
            out.append(f"{r['type']}: customer requires {r.get('required_value', '')}; "
                       f"our data: {ours or 'at a different condition'}.")
        elif st_ == "No data":
            out.append(f"{r['type']}: {r.get('required_value', '')} - test data not available.")
        elif st_ == "Clear fail":
            out.append(f"{r['type']}: customer requires {r.get('required_value', '')}"
                       + (f"; achievable value is {ours}." if ours else "; we cannot meet this."))
    return out


def charge_text(it):
    return " & ".join(f"Rs {inr(a)} {n.replace('Mechanical - ', '').replace(' (3.1)', '')}"
                      for n, a in chargeable(it))


def nums(rows):
    ns = [str(it.get("item_no")) for it, _ in rows]
    return ("Item No. " + ns[0]) if len(ns) == 1 else ("Item Nos. " + ", ".join(ns[:-1]) + " and " + ns[-1])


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
                 "and create the opportunity in ACT so that we can start the QAP review.")
    if by.get("R2"):
        s.append("Kindly share the customer TDC for the following items so that we can review the requirements:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R2"]))
    offer = by.get("R13", []) + by.get("R6", [])
    if offer:
        head = ("Based on the TDC review, we can offer the following without any deviation:"
                if not by.get("R13") else "We can offer the following against the requirement:")
        s.append(head + "\n" + "\n".join(f"- {label(it)}" for it, _ in offer))
    if by.get("R16"):
        blk = ["The following proposed products do NOT meet all customer requirements. "
               "Please request written customer acceptance before proceeding:"]
        for it, _ in by["R16"]:
            blk.append(f"- {label(it)}")
            blk.extend("    " + x for x in dev_lines(it, ["Clear fail", "Near miss", "No data"]))
        s.append("\n".join(blk))
    if by.get("R17"):
        blk = ["Testing is pending for the following items. First obtain customer acceptance of all deviations "
               "and the required timeline:"]
        for it, _ in by["R17"]:
            blk.append(f"- {label(it)}")
            blk.extend("    " + x for x in dev_lines(it, ["No data", "Near miss", "Clear fail"]))
        blk.append("Only after acceptance, seek Sales Head permission before arranging testing.")
        s.append("\n".join(blk))
    if by.get("R7"):
        blk = ["For the following items, our data differs from the customer's requirement:"]
        for it, _ in by["R7"]:
            blk.append(f"- {label(it)}")
            blk += [f"    {x}" for x in dev_lines(it, ["Near miss"])]
        blk.append("Kindly confirm with the customer whether this is acceptable.")
        s.append("\n".join(blk))
    if by.get("R15"):
        s.append(f"{nums(by['R15'])} " + ("is a Maintenance & Repair (M&R) product"
                 if len(by["R15"]) == 1 else "are Maintenance & Repair (M&R) products")
                 + f" and will be handled by the {MR_TEAM}:\n"
                 + "\n".join(f"- {cust_label(it)}" for it, _ in by["R15"]))
    if by.get("R14"):
        s.append(f"{nums(by['R14'])} " + ("is not a welding consumable and does"
                 if len(by["R14"]) == 1 else "are not welding consumables and do")
                 + " not fall under our regular consumables portfolio.")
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
        if any(not it.get("quantity") for it, _ in by["R3"]):
            asks.append("quantity")
        asks.append("business potential and repeatability of this requirement")
        s.append("We currently do not have the following products in our range:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R3"])
                 + f"\nKindly confirm the {', '.join(asks[:-1]) + ' and ' if len(asks) > 1 else ''}{asks[-1]}.")
    if by.get("R4"):
        s.append("We currently do not have the following products in our range. Considering the business "
                 "potential, kindly regret these items:\n"
                 + "\n".join(f"- {label(it)}" for it, _ in by["R4"]))
    offered = offer + by.get("R7", [])
    ch = [(it, charge_text(it)) for it, _ in offered if charge_text(it)]
    if ch:
        s.append("Testing charges:\n"
                 + "\n".join(f"- {(it.get('ador_product') or cust_label(it)).upper()}: {t}" for it, t in ch))
    s += sorted({n for it, _ in offered for n in it.get("charge_notes", []) if "3.2" in n})
    others = [it for it, d in zip(items, decs) if d["rule"] not in ("R3", "R14", "R15") and d["owner"] == SALES]
    ask = []
    if not cust_known and not by.get("R3"):
        ask.append("customer name")
    if any(not it.get("quantity") for it in others):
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
            spec = f" [{it.get('customer_spec')}]" if it.get("customer_spec") else ""
            if rule == "R0":
                blk.append(f"- {label(it)}{spec}: kindly confirm whether we have a suitable product.")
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
            blk += [f"    {r['type']}: {r.get('required_value', '')}" for r in it.get("critical_requirements", [])]
            blk += [f"    {o}" for o in it.get("other_requirements", [])]
        drafts[f"To: {QUALITY}"] = (
            f"Dear Sir,\n\nNPCIL enquiry from {data.get('customer') or 'the customer'}. Kindly review the customer "
            "TDS/QAP against our standard QAP and confirm whether we can meet the following:\n\n"
            + "\n".join(blk) + "\n\nPlease highlight any deviations or additional testing required." + SIGN)
    return drafts


def mapping_xlsx(data, items, decs):
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Product mapping"
    head = ["Item No", "Customer description", "Customer specification", "AWS classification", "Size",
            "Quantity", "UOM", "Category", "Product role", "Suggested Ador product", "Deviations / remarks", "Route"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1F4E78")
    for it, d in zip(items, decs):
        rem = dev_lines(it, ["Near miss", "No data", "Clear fail"])
        if d["rule"] == "R14":
            rem = ["Not a welding consumable - outside regular portfolio"]
        elif d["rule"] == "R15":
            rem = [f"M&R product - {MR_TEAM}"]
        ws.append([it.get("item_no"), it.get("description"), it.get("customer_spec"), it.get("aws_classification"),
                   it.get("size"), it.get("quantity"), it.get("uom"), it.get("category"), it.get("product_role"),
                   (it.get("ador_product") or "").upper() or ("M&R" if d["rule"] == "R15" else ""),
                   "; ".join(rem), f"{d['rule']} · {d['route']}"])
    for col, w in zip("ABCDEFGHIJKL", [8, 32, 40, 20, 14, 10, 14, 22, 14, 26, 40, 40]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


# =============================================================================
# 7. STORAGE - demo: this browser session only, nothing written to the server
# =============================================================================
def load_store():
    return st.session_state.setdefault("demo_store", [])


def save_store(rows):
    st.session_state["demo_store"] = rows


# =============================================================================
# 8. UI
# =============================================================================
PAGES = ["1 · Paste & Extract", "2 · Review & Decide", "3 · Email drafts", "4 · Tracker (this session)"]
ss = st.session_state
for k, v in {"data": None, "t_start": None, "run": 0, "msg": None, "open_id": None}.items():
    ss.setdefault(k, v)
store = load_store()
R = ss.run


def new_enquiry():
    ss.run += 1
    ss.data, ss.t_start, ss.open_id, ss.msg = None, None, None, None
    for k in ("li", "decs"):
        ss.pop(k, None)
    ss["_goto"] = PAGES[0]


def go(page):
    ss["_goto"] = page


def step_button(label, page, key, primary=True):
    st.button(label, key=key, type="primary" if primary else "secondary", on_click=go, args=(page,))


if "_goto" in ss:
    ss["nav"] = ss.pop("_goto")
ss.setdefault("nav", PAGES[0])

with st.sidebar:
    st.markdown("🌐 **Public demo**")
    st.caption(VERSION)
    sign = st.text_area("Signature", "Application Engineer (demo)", height=70)
    if st.button("🆕 New enquiry", width="stretch"):
        new_enquiry(); st.rerun()
    st.caption(f"Enquiries saved in this session: {len(store)}")
    st.caption("Fictional data only. Saved enquiries clear when you close the tab. "
               "Names, routing and charges are illustrative.")

st.title("🔧 Enquiry Triage Copilot")
st.caption("AI reads the enquiry + documents → fixed business rules decide the route → the engineer reviews and signs off.")
with st.expander("👋 How to test this in 2 minutes", expanded=not ss.data):
    st.markdown("""
1. **Step 1** – pick a sample (try **D**, **F** or **G**) and click **Extract**. Samples load instantly without an AI call.
2. **Step 2** – review each line item. Set *In Ador range?* to **Yes**, type any product name, review the requirement
   statuses and tick **I checked…**. Watch the route (R-code) change as you decide.
3. **Step 3** – see the email drafts the rules produce, and download the Excel product mapping.
4. **Step 4** – saved enquiries for this session.

Use the **Next →** button at the bottom of each step to move on.

**Try this in sample F:** set *PREN* to **Clear fail** → route R11 (regret). Then choose *Request customer waiver* → R16.
Set *Corrosion* to **No data** and choose *Customer acceptance then testing* → R17.

**Sample G** shows a quantity table in tonnes and a SAW flux that must not take the wire-flux classification.

You can also paste your own fictional enquiry and click Extract (uses AI; may be slow at peak times).
""")
if ss.open_id:
    st.info(f"Editing saved enquiry {ss.open_id}. Click 'Update' in step 3 to save changes, or 'New enquiry' to start fresh.")
page = st.radio("Step", PAGES, horizontal=True, key="nav", label_visibility="collapsed")
st.divider()

# ---------------------------------------------------------------- STEP 1
if page == PAGES[0]:
    pick = st.selectbox("Load a sample enquiry", list(SAMPLES.keys()), key=f"{R}pick")
    txt_key = f"_txt-{R}-{pick}"
    text = st.text_area("Enquiry email (paste the whole thread)", value=ss.get(txt_key, SAMPLES[pick]),
                        height=200, key=f"{R}-{pick}-txt")
    ss[txt_key] = text
    files = st.file_uploader("Customer documents: RFQ / TDC / TDS / specification (PDF, image, Excel - multiple allowed)",
                             type=["pdf", "png", "jpg", "jpeg", "xlsx", "xlsm", "xls"],
                             accept_multiple_files=True, key=f"{R}files")
    if st.button("🔍 Extract", type="primary"):
        if not text.strip() and not files:
            st.warning("Paste an email or upload a document first.")
        else:
            ss.run += 1
            ss[f"_txt-{ss.run}-{pick}"] = text
            ss.t_start, ss.open_id = time.time(), None
            for k in ("li", "decs"):
                ss.pop(k, None)
            try:
                if pick in DEMO and text.strip() == SAMPLES[pick].strip() and not files:
                    ss.data = normalise(json.loads(json.dumps(DEMO[pick])), None, text)
                    ss.msg = ("success", "Sample loaded (pre-extracted, no AI call).")
                else:
                    with st.spinner("Reading email and documents..."):
                        ss.data = normalise(ai_extract(text, files), files, text)
                    ss.msg = ("success", "Extracted.")
            except Exception as e:
                if pick in DEMO:
                    ss.data = normalise(json.loads(json.dumps(DEMO[pick])), None, text)
                    ss.msg = ("info", "AI not available right now. Loaded the offline demo extraction for this sample.")
                else:
                    ss.data = None
                    ss.msg = ("error", "AI is busy or unavailable right now. Please try again in a minute, or use one of the samples.")
            st.rerun()
    if ss.msg:
        getattr(st, ss.msg[0])(ss.msg[1])
    if ss.data:
        d = ss.data
        cust = d.get("customer") or "— not found, enter in step 2"
        if d.get("end_user"):
            cust += f" (for {d['end_user']})"
        st.markdown(f"**Customer:** {cust} · **From:** {d.get('sales_person') or '—'} · "
                    f"**Items:** {len(d.get('line_items', []))} · **Type:** {d.get('enquiry_type')} · "
                    f"**Documents:** {', '.join(d.get('tdc_files', [])) or 'none'}")
        if d.get("missing_information"):
            st.warning("Missing: " + "; ".join(d["missing_information"]))
        with st.expander("Raw extraction (JSON)"):
            st.json(d)
        step_button("Next: Review & Decide →", PAGES[1], "next1")

# ---------------------------------------------------------------- STEP 2
elif page == PAGES[1]:
    d = ss.data
    if not d:
        st.info("Extract an enquiry first (step 1), or open a saved one (step 4).")
    else:
        c1, c2, c3, c4 = st.columns([2, 2, 1, 1])
        d["customer"] = c1.text_input("Customer", d.get("customer") or "", key=f"{R}cust")
        d["enquiry_type"] = c2.selectbox("Enquiry type", ENQ_TYPES, index=ENQ_TYPES.index(d.get("enquiry_type", ENQ_TYPES[0])),
                                         key=f"{R}et", help="Standard = customer needs the product as per AWS / equivalent. "
                                         "TDC review = customer TDC with test / PWHT / certificate requirements.")
        d["is_npcil"] = c3.checkbox("NPCIL / nuclear", value=bool(d.get("is_npcil")), key=f"{R}np")
        d["tdc_attached"] = c4.checkbox("Customer TDC available", value=bool(d.get("tdc_attached")), key=f"{R}tdc")
        ctx = {"is_npcil": d["is_npcil"], "tdc_attached": d["tdc_attached"], "enq_type": d["enquiry_type"]}
        st.caption(STATUS_HELP)
        items, decisions = d.get("line_items", []), []
        for i, it in enumerate(items):
            k = f"{R}-{i}-"
            head = " | ".join(x for x in [f"Item {it.get('item_no')}", it.get("aws_classification") or it.get("description"),
                                          it.get("size"), qty_text(it)] if x)
            with st.expander(head, expanded=True):
                st.caption(f"Customer: {it.get('description') or '—'}"
                           + (f"  ·  Spec: {it['customer_spec']}" if it.get("customer_spec") else ""))
                a, r_, b, c = st.columns([1.3, 1, 1.3, 1])
                it["category"] = a.selectbox("Item type", CATEGORIES, index=CATEGORIES.index(it.get("category", "Not sure")),
                                             key=k + "cat")
                it["product_role"] = r_.selectbox("Product role", ROLES,
                                                  index=ROLES.index(it.get("product_role", "Other")) if it.get("product_role") in ROLES else 0,
                                                  key=k + "role")
                it["aws_classification"] = b.text_input("AWS classification (full)", it.get("aws_classification") or "",
                                                        key=k + "cls", placeholder="e.g. E7018-1 H4")
                it["size"] = c.text_input("Size", it.get("size") or "", key=k + "sz")
                q1, q2, q3 = st.columns(3)
                it["quantity"] = q1.number_input("Quantity", min_value=0.0, step=1.0,
                                                 value=float(it.get("quantity") or 0), key=k + "q") or None
                it["uom"] = q2.selectbox("Unit", UOMS, index=UOMS.index(it.get("uom", "kg")), key=k + "u")
                if it.get("quantity_warning"):
                    st.warning(it["quantity_warning"])
                    it["quantity_confirmed"] = st.checkbox("I confirmed the original quantity and UOM",
                                                           value=bool(it.get("quantity_confirmed")), key=k + "qok")
                if it["uom"] == "tonne":
                    q3.caption(f"Converted: {(it.get('quantity') or 0)*1000:g} kg")
                if it["uom"] in ("nos / coil / spool", "box / packet"):
                    it["pack_kg"] = q3.number_input("Pack weight (kg) - if known", min_value=0.0, step=1.0,
                                                    value=float(it.get("pack_kg") or 0), key=k + "pk") or None
                else:
                    it["pack_kg"] = None
                if it["category"] == "Welding consumable":
                    a, b, c = st.columns(3)
                    it["process"] = a.selectbox("Process", PROCESSES,
                                                index=PROCESSES.index(it.get("process")) if it.get("process") in PROCESSES else 0,
                                                key=k + "p")
                    it["in_range"] = b.selectbox("In Ador range?", RANGE_OPTIONS,
                                                 index=RANGE_OPTIONS.index(it.get("in_range", "Not sure")), key=k + "r")
                    mw = mismatch_warning(it)
                    if mw:
                        st.error(mw)
                        it["mismatch_confirmed"] = st.checkbox("I checked the classification / process / source document",
                                                               value=bool(it.get("mismatch_confirmed")), key=k + "mok")
                    if it["in_range"] == "No":
                        has = c.checkbox("Business potential known", value=it.get("potential_lakh") is not None, key=k + "hp")
                        it["potential_lakh"] = (c.number_input("Total business potential (Rs lakh)", min_value=0.0, step=1.0,
                                                               value=float(it.get("potential_lakh") or 0), key=k + "pot")
                                                if has else None)
                        it["value_lakh"] = None
                    else:
                        it["ador_product"] = c.text_input("Ador product", value=it.get("ador_product", ""), key=k + "ap")
                        it["rate"] = c.number_input("List price (Rs/kg)", min_value=0.0, step=50.0,
                                                    value=float(it.get("rate") or 0), key=k + "rate")
                        kg = qty_kg(it)
                        it["value_lakh"] = round(kg * it["rate"] / 1e5, 2) if (kg and it["rate"]) else None
                        if it["value_lakh"] is not None:
                            c.caption(f"Estimated value: Rs {it['value_lakh']:g} lakh ({kg:g} kg)")
                        elif it.get("quantity") and not kg:
                            c.caption("Value needs kg: enter pack weight, or quantity in kg.")
                        it["potential_lakh"] = None
                    if it["in_range"] != "No":
                        reqs = it.setdefault("critical_requirements", [])
                        st.markdown("**Requirements**")
                        if not reqs:
                            st.caption("⚠️ No requirements extracted. Check the documents and add any the AI missed.")
                        remove = None
                        for r in reqs:
                            rid = r.setdefault("id", uuid.uuid4().hex[:8])
                            x, y, z, dl = st.columns([3, 1.2, 2, 0.4])
                            tag = "✍️ manual" if r.get("origin") == "Manual" else (r.get("source_doc") or "email")
                            x.markdown(f"**{r.get('type')}**: {r.get('required_value')}  \n"
                                       f"<small>“{r.get('source_text', '')}” — {tag}</small>", unsafe_allow_html=True)
                            cur = r.get("status", "To check")
                            r["status"] = y.selectbox("Status", STATUS_OPTIONS,
                                                      index=STATUS_OPTIONS.index(cur) if cur in STATUS_OPTIONS else 0,
                                                      key=k + f"s{rid}", label_visibility="collapsed")
                            r["our_value"] = z.text_input("Our data", value=r.get("our_value", ""), key=k + f"o{rid}",
                                                          placeholder=HINTS.get(r.get("type"), "our data"),
                                                          label_visibility="collapsed")
                            advisory = numeric_advisory(r)
                            if advisory:
                                x.warning(advisory)
                            if dl.button("✕", key=k + f"del{rid}", help="Remove this requirement"):
                                remove = rid
                        if remove:
                            it["critical_requirements"] = [r for r in reqs if r.get("id") != remove]
                            st.rerun()
                        with st.popover("➕ Add requirement the AI missed"):
                            nt = st.selectbox("Type", REQ_TYPES, key=k + "nt")
                            nv = st.text_input("Customer requirement", key=k + "nv", placeholder="e.g. 635±10°C, min 1 hr")
                            ns = st.text_input("Where in the document (optional)", key=k + "ns", placeholder="e.g. clause 6")
                            if st.button("Add", key=k + "nadd") and nv.strip():
                                reqs.append({"id": uuid.uuid4().hex[:8], "type": nt, "required_value": nv.strip(),
                                             "source_text": ns.strip() or "added by engineer", "source_doc": "",
                                             "origin": "Manual", "status": "To check"})
                                st.rerun()
                    if it.get("other_requirements"):
                        st.caption("Other: " + " · ".join(map(str, it["other_requirements"])))
                    if it.get("referenced_documents"):
                        st.warning("Referenced but not attached: " + ", ".join(map(str, it["referenced_documents"]))
                                   + " - check whether it changes the requirement.")
                    if it["in_range"] == "Yes":
                        sug, notes = default_tests(it)
                        t1, t2 = st.columns(2)
                        it["tests"] = t1.multiselect("Testing charges apply for (add any missing test)", list(CHARGES),
                                                     default=[t for t in (it["tests"] if it.get("tests_set") else sug) if t in CHARGES],
                                                     key=k + "t")
                        it["waived"] = t2.multiselect("Already tested - no charge", it["tests"],
                                                      default=[w for w in it.get("waived", []) if w in it["tests"]], key=k + "w")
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
                                       + f" = **Rs {inr(sum(a for _, a in rows))}**")
                        it["commercial_action"] = st.selectbox(
                            "If a requirement fails or testing is missing", ACTIONS,
                            index=ACTIONS.index(it.get("commercial_action")) if it.get("commercial_action") in ACTIONS else 0,
                            key=k + "action")
                        if d["enquiry_type"] == ENQ_TYPES[1]:
                            it["extraction_complete"] = st.checkbox(
                                "I compared every TDC clause with extracted requirements (including IGC, chemistry, PREN, certification)",
                                value=bool(it.get("extraction_complete")), key=k + "complete")
                        it["classification_difference"] = st.checkbox("Offered AWS classification differs from requested",
                                                                      value=bool(it.get("classification_difference")), key=k + "eqv")
                        if it["classification_difference"]:
                            it["equivalence_evidence"] = st.text_area("Equivalence basis / AWS-ASME reference / customer acceptance",
                                                                      value=it.get("equivalence_evidence", ""), key=k + "eqve")
                        it["advisories_acknowledged"] = st.checkbox("I reviewed all comparison warnings",
                                                                    value=bool(it.get("advisories_acknowledged")), key=k + "ack")
                        f1, f2, f3 = st.columns(3)
                        it["verified"] = f1.checkbox("I checked classification, size and all requirements",
                                                     value=bool(it.get("verified")), key=k + "vf")
                        it["customer_rejected"] = f2.checkbox("Customer rejected deviation",
                                                              value=bool(it.get("customer_rejected")), key=k + "cr")
                        it["perf_shortfall"] = f3.checkbox("Test result below requirement",
                                                           value=bool(it.get("perf_shortfall")), key=k + "pf")
                else:
                    it["in_range"] = "No" if it["category"] != "Not sure" else "Not sure"
                if it.get("product_role") == "Flux" and re.search(r"F\d[A-Z0-9]+-E[A-Z0-9]+", str(it.get("aws_classification") or ""), re.I):
                    st.warning("This is a wire-flux combination classification, not a flux-only classification. "
                               "Verify the associated wire/flux pairing.")
                dec = decide(it, ctx)
                decisions.append(dec)
                st.markdown(f"➡️ **{dec['rule']} · {dec['route']}**  \nOwner: {dec['owner']}  \nWhy: {dec['reason']}")

        groups = {}
        for it in items:
            if it.get("category") == "Welding consumable" and group_key(it)[0]:
                groups.setdefault(group_key(it), []).append(it)
        repeated = {key: grp for key, grp in groups.items() if len(grp) > 1}
        if repeated:
            st.markdown("**Repeated-item technical review**")
            options = list(repeated)
            selected = st.selectbox("Lines with the same classification + process", options,
                                    format_func=lambda g: f"{g[0]} | {g[1] or 'process?'} ({len(repeated[g])} lines)",
                                    key=f"{R}grp")
            source_options = repeated[selected]
            src = st.selectbox("Copy reviewed technical assessment from item", list(range(len(source_options))),
                               format_func=lambda j: f"Item {source_options[j].get('item_no')} · {source_options[j].get('size') or 'size?'}",
                               key=f"{R}src")
            if st.button("Apply technical review to other matching lines", key=f"{R}apply"):
                for dest in source_options:
                    if dest is not source_options[src]:
                        apply_group_review(source_options[src], dest)
                ss.run += 1
                st.rerun()
            st.caption("Copies product, statuses and our data only. Quantity, unit and size stay per line; "
                       "the 'I checked' tick is copied only where the size is the same.")
        ss.li, ss.decs = items, decisions
        st.divider()
        n1, n2 = st.columns([1, 1])
        with n1:
            step_button("← Back: Paste & Extract", PAGES[0], "back2", primary=False)
        with n2:
            step_button("Next: Email drafts →", PAGES[2], "next2")

# ---------------------------------------------------------------- STEP 3
elif page == PAGES[2]:
    if not ss.data or not ss.get("decs"):
        st.info("Complete step 2 first.")
        step_button("← Back: Review & Decide", PAGES[1], "back3a", primary=False)
    else:
        step_button("← Back: Review & Decide", PAGES[1], "back3", primary=False)
        pending = [ss.li[i].get("item_no") for i, dd in enumerate(ss.decs) if dd["owner"] == "You"]
        if pending:
            st.warning(f"Item(s) {', '.join(map(str, pending))} still need your input in step 2.")
        drafts = build_drafts(ss.data, ss.li, ss.decs, sign)
        for to, body in drafts.items():
            st.subheader(to)
            st.code(body, language=None)
        st.download_button("⬇️ Excel product mapping (for portal / Excel RFQs)",
                           mapping_xlsx(ss.data, ss.li, ss.decs),
                           f"product_mapping_{now_ist():%Y%m%d_%H%M}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        label_btn = "💾 Update saved enquiry" if ss.open_id else "💾 Save to tracker"
        if st.button(label_btn, type="primary"):
            mins = round((time.time() - ss.t_start) / 60, 1) if ss.t_start else None
            rec = {
                "id": ss.open_id or uuid.uuid4().hex[:6].upper(),
                "saved": now_ist().strftime("%d-%b-%Y %H:%M IST"),
                "customer": ss.data.get("customer", ""),
                "sales_person": ss.data.get("sales_person", ""),
                "items": len(ss.li),
                "rules": "; ".join(dd["rule"] for dd in ss.decs),
                "status": "Open",
                "active_minutes": mins,
                "snapshot": json.loads(json.dumps(ss.data, default=str)),
                "decisions": ss.decs,
            }
            old = next((r for r in store if r["id"] == rec["id"]), None)
            if old:
                rec["status"] = old.get("status", "Open")
                rec["active_minutes"] = old.get("active_minutes") if mins is None else mins
                store = [rec if r["id"] == rec["id"] else r for r in store]
            else:
                store.append(rec)
            save_store(store)
            ss.open_id = rec["id"]
            st.success(f"Saved as {rec['id']}. Active handling time: {rec['active_minutes']} min.")
        step_button("Next: Tracker →", PAGES[3], "next3", primary=False)

# ---------------------------------------------------------------- STEP 4
else:
    STATUSES = ["Open", "Waiting for Sales", "Waiting for TDC/Quality", "Quoted", "Regretted", "Closed"]
    if not store:
        st.info("Nothing saved yet.")
    else:
        table = [{k: r.get(k) for k in ("id", "saved", "customer", "items", "rules", "status", "active_minutes")}
                 for r in store]
        st.dataframe(table, width="stretch", hide_index=True)
        sel = st.selectbox("Select enquiry", [r["id"] for r in store],
                           format_func=lambda i: next(f"{r['id']} · {r['customer'] or '—'} · {r['saved']}"
                                                      for r in store if r["id"] == i))
        rec = next(r for r in store if r["id"] == sel)
        b1, b2, b3 = st.columns(3)
        if b1.button("📂 Open / edit", width="stretch"):
            ss.run += 1
            ss.data = normalise(json.loads(json.dumps(rec["snapshot"])), None)
            ss.open_id, ss.t_start, ss.msg = rec["id"], None, ("info", f"Opened {rec['id']}.")
            ss["_goto"] = PAGES[1]
            st.rerun()
        new_status = b2.selectbox("Status", STATUSES,
                                  index=STATUSES.index(rec.get("status", "Open")) if rec.get("status") in STATUSES else 0,
                                  key=f"st-{sel}", label_visibility="collapsed")
        if new_status != rec.get("status"):
            rec["status"] = new_status; save_store(store); st.rerun()
        b3.caption("Demo: no delete - session data clears automatically.")
        st.divider()
        rows = []
        for r in store:
            for it, dec in zip(r["snapshot"].get("line_items", []), r.get("decisions", [])):
                rows.append({"id": r["id"], "saved": r["saved"], "customer": r["customer"],
                             "item_no": it.get("item_no"), "item": it.get("description") or it.get("product_requested", ""),
                             "classification": it.get("aws_classification", ""), "category": it.get("category", ""),
                             "ador_product": it.get("ador_product", ""), "qty": it.get("quantity"),
                             "uom": it.get("uom", "kg"), "value_lakh": it.get("value_lakh") or it.get("potential_lakh"),
                             "rule": dec["rule"], "route": dec["route"], "owner": dec["owner"],
                             "status": r.get("status"), "active_minutes": r.get("active_minutes")})
        if rows:
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
            st.download_button("⬇️ Download item list (CSV)", buf.getvalue(), "enquiry_actions.csv", "text/csv")
