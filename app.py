"""
Enquiry Triage Copilot
AI reads the enquiry. Rules decide the route. The engineer signs off.
Demo uses fictional enquiries only.
"""
import json, re, time, io, csv
from datetime import datetime
import streamlit as st

st.set_page_config(page_title="Enquiry Triage Copilot", page_icon="🔧", layout="wide")

# ----------------------------------------------------------------------------
# 1. ROUTING TABLE
# ----------------------------------------------------------------------------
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
CRITICAL_TYPES = ["Impact", "PWHT", "UTS", "YS", "IGC", "Ferrite number",
                  "Diffusible hydrogen", "Chemistry", "Other"]
STATUS_OPTIONS = ["Met", "Near miss", "Clear fail", "No data"]


def tdc_for(process):
    return TDC_BY_PROCESS.get((process or "").upper().strip(), TDC_HEAD)

# ----------------------------------------------------------------------------
# 2. RULEBOOK v1.0  (deterministic - the AI never decides)
# ----------------------------------------------------------------------------
def decide(item, ctx):
    """Return dict(rule, route, owner, reason, notes) for one line item."""
    v = ctx.get("value_lakh")          # None = unknown
    process = item.get("process", "")
    notes = []
    if "3.1" in " ".join(item.get("certificates", [])):
        notes.append("3.1 = batch testing after PO. Add testing charge in offer.")
    tp = [c for c in item.get("certificates", []) if c.strip() and "3.1" not in c]
    if tp:
        notes.append(f"R13: Third-party approval asked ({', '.join(tp)}). "
                     "Send if available, else state not available.")

    def out(rule, route, owner, reason):
        return {"rule": rule, "route": route, "owner": owner,
                "reason": reason, "notes": " | ".join(notes)}

    if ctx.get("is_npcil"):
        if not ctx.get("tdc_attached"):
            return out("R1", "NPCIL SOP Step 1 - get customer TDS/QAP",
                       "Sales", "Nuclear enquiry. SOP needs customer TDS before review.")
        return out("R1", "NPCIL SOP Step 2/3 - QAP comparison and Quality review",
                   QUALITY, "Nuclear enquiry. Follow NPCIL SOP, value rules do not apply.")
    if not ctx.get("tdc_attached"):
        return out("R2", "HOLD - ask for customer TDC", "Sales",
                   "Cannot check requirements without the customer TDC.")

    in_range = item.get("in_range", "Not sure")
    if in_range == "Not sure":
        return out("-", "Confirm whether Ador makes this product", tdc_for(process),
                   "Availability not confirmed by engineer.")

    if in_range == "No":
        if v is None:
            return out("R3", "HOLD - ask Sales for business value", "Sales",
                       "Not in range. Value decides regret vs sourcing.")
        if v < 20:
            return out("R4", "REGRET - ask if requirement is recurring", "Sales",
                       f"Not in range and value Rs {v} L < Rs 20 L.")
        return out("R5", "Sourcing / development check", tdc_for(process),
                   f"Not in range and value Rs {v} L >= Rs 20 L.")

    statuses = [r.get("status", "No data") for r in item.get("critical_requirements", [])]
    if item.get("perf_shortfall"):
        return out("R12", "Investigate performance shortfall", tdc_for(process),
                   "Test result below customer requirement.")
    if "Clear fail" in statuses:
        return out("R11", "CANNOT MEET - regret this item", "Sales",
                   "At least one critical requirement is a clear fail.")
    if "Near miss" in statuses or "No data" in statuses:
        if not item.get("customer_rejected"):
            return out("R7", "OFFER WITH DEVIATION - show our value vs required", "Sales",
                       "First response: customer decides on the deviation.")
        if v is None:
            return out("R3", "HOLD - ask Sales for business value", "Sales",
                       "Deviation rejected. Value decides regret vs testing.")
        if v < 5:
            return out("R8", "REGRET", "Sales",
                       f"Deviation rejected and value Rs {v} L < Rs 5 L.")
        if v < 20:
            return out("R9", "TESTING (inform Sales Head first)",
                       f"{TESTING} / {QUALITY}; inform {SALES_HEAD}",
                       f"Deviation rejected, value Rs {v} L between Rs 5 L and Rs 20 L.")
        return out("R10", "PRIORITY TESTING (inform Sales Head first)",
                   f"{TESTING} / {QUALITY}; inform {SALES_HEAD}",
                   f"Deviation rejected, value Rs {v} L >= Rs 20 L.")
    return out("R6", "OFFER - no deviation", "Sales", "All critical requirements met.")

# ----------------------------------------------------------------------------
# 3. AI EXTRACTION (Gemini)  - reads only, never judges compliance
# ----------------------------------------------------------------------------
PROMPT = """You extract data from a welding-consumable enquiry. Return ONLY JSON.
Rules:
- Do NOT judge whether any product meets requirements. Only extract what the customer asked.
- Use null when something is not stated. Never invent values.
- One entry in line_items per requested product/size.
- For each critical requirement copy the exact phrase into source_text.
- critical type must be one of: Impact, PWHT, UTS, YS, IGC, Ferrite number, Diffusible hydrogen, Chemistry, Other.
- process must be one of SAW, SMAW, GMAW, FCAW, GTAW or "".
- is_npcil true only if NPCIL, nuclear, KKNPP, GHAVP or similar nuclear project is mentioned.
- business_value_lakh: number in INR lakh only if explicitly stated, else null.
JSON shape:
{"enquiry_ref":"","sales_person":"","customer":"","is_npcil":false,"tdc_attached":false,
 "business_value_lakh":null,
 "line_items":[{"product_requested":"","process":"","aws_classification":"","en_iso_classification":"",
   "size":"","quantity_kg":null,"competitor_brand_reference":"",
   "critical_requirements":[{"type":"","required_value":"","source_text":""}],
   "certificates":[],"other_requirements":[]}],
 "missing_information":[]}
ENQUIRY:
"""


def parse_json(text):
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


def ai_extract(enquiry):
    key = st.secrets.get("GEMINI_API_KEY", "") if hasattr(st, "secrets") else ""
    if not key:
        raise RuntimeError("No GEMINI_API_KEY in Streamlit secrets.")
    from google import genai
    client = genai.Client(api_key=key)
    model = st.secrets.get("GEMINI_MODEL", "gemini-2.5-flash")
    resp = client.models.generate_content(
        model=model, contents=PROMPT + enquiry,
        config={"response_mime_type": "application/json", "temperature": 0})
    return parse_json(resp.text)

# ----------------------------------------------------------------------------
# 4. FICTIONAL SAMPLE ENQUIRIES
# ----------------------------------------------------------------------------
SAMPLES = {
    "— write your own —": "",
    "A. Multi-item RFQ with PWHT deviation": """From: Area Sales Engineer (North)
Customer: Demo Boilers Pvt Ltd. Value approx Rs 32 lakh. Customer TDC attached.
1. FCAW wire E71T-1C, 1.2 mm, 2000 kg. Impact 27 J at -30C. 3.1 certificate.
2. GTAW wire ER80S-B2, 2.4 mm, 100 kg. Mechanical properties after PWHT 635 +/- 10C for 1 hr. 3.1 certificate.
3. GTAW wire ER70S-A1, 2.4 mm, 90 kg. Properties after PWHT 620C 1 hr.
Kindly suggest suitable products.""",
    "B. Not in portfolio, no value": """From: Senior Area Sales Engineer (South)
Customer: Demo Engineering Works. TDC attached.
Electrode ENiCrMo-7, 3.15 mm, 30 kg and TIG wire ERNiCrMo-7, 2.4 mm, 5 kg.
Please confirm product and stock.""",
    "C. Nuclear (NPCIL) enquiry": """From: Key Sector Business Manager
Customer: Demo Heavy Industries for NPCIL project. Budgetary offer required.
ERNiCr-3 GTAW wire 0.6 mm on 0.5 kg spools, 150 kg. Minimum UTS 550 MPa.
S2 lot classification. Qualification witnessed by customer and NPCIL.""",
    "D. Small qty, IGC + impact at -196C": """From: Area Sales Engineer
Customer: Demo Filters Ltd. TDC attached. Value approx Rs 2 lakh.
E308-16 electrode 3.15 mm, 250 kg. IGC as per ASTM A262 Practice E. FN 3-8.
Impact test at -196C. Si max 0.5%. 3.1 certificate.""",
}

DEMO_EXTRACT = {  # used when no API key is configured (sample A)
    "enquiry_ref": "DEMO-A", "sales_person": "Area Sales Engineer (North)",
    "customer": "Demo Boilers Pvt Ltd", "is_npcil": False, "tdc_attached": True,
    "business_value_lakh": 32,
    "line_items": [
        {"product_requested": "FCAW wire E71T-1C 1.2 mm", "process": "FCAW",
         "aws_classification": "E71T-1C", "size": "1.2 mm", "quantity_kg": 2000,
         "critical_requirements": [{"type": "Impact", "required_value": "27 J at -30C",
                                    "source_text": "Impact 27 J at -30C"}],
         "certificates": ["3.1"]},
        {"product_requested": "GTAW wire ER80S-B2 2.4 mm", "process": "GTAW",
         "aws_classification": "ER80S-B2", "size": "2.4 mm", "quantity_kg": 100,
         "critical_requirements": [{"type": "PWHT", "required_value": "635 +/- 10C, 1 hr",
                                    "source_text": "after PWHT 635 +/- 10C for 1 hr"}],
         "certificates": ["3.1"]},
        {"product_requested": "GTAW wire ER70S-A1 2.4 mm", "process": "GTAW",
         "aws_classification": "ER70S-A1", "size": "2.4 mm", "quantity_kg": 90,
         "critical_requirements": [{"type": "PWHT", "required_value": "620C, 1 hr",
                                    "source_text": "Properties after PWHT 620C 1 hr"}],
         "certificates": []},
    ],
    "missing_information": [],
}

# ----------------------------------------------------------------------------
# 5. EMAIL DRAFTS (templates - no AI, so no invented claims)
# ----------------------------------------------------------------------------
SIGN = "\n\nThanks & Regards,\nApplication Engineer - Advance Solutions"


def build_drafts(data, items, decisions):
    groups = {}
    for it, d in zip(items, decisions):
        groups.setdefault(d["owner"], []).append((it, d))
    drafts = {}
    for owner, rows in groups.items():
        lines = []
        for it, d in rows:
            name = it.get("product_requested", "Item")
            line = f"- {name}: {d['route']}."
            devs = [r for r in it.get("critical_requirements", [])
                    if r.get("status") in ("Near miss", "No data")]
            for r in devs:
                ours = r.get("our_value") or "data not available"
                line += f"\n    {r['type']}: required {r.get('required_value','')}; ours {ours}."
            if d["notes"]:
                line += f"\n    Note: {d['notes']}"
            lines.append(line)
        body = "\n".join(lines)
        if owner == "Sales":
            intro = "Dear Sir,\n\nPlease find our review of the enquiry below:"
            ask = ""
            if any(d["rule"] == "R3" for _, d in rows):
                ask += "\n\nKindly share the expected business value so we can decide the next step."
            if any(d["rule"] == "R2" or "TDS" in d["route"] for _, d in rows):
                ask += "\n\nKindly share the customer TDC/TDS."
            if any(d["rule"] == "R7" for _, d in rows):
                ask += "\n\nKindly confirm with the customer whether the above deviations are acceptable."
        elif TESTING in owner:
            intro = "Dear Sir,\n\nKindly take up testing for the items below:"
            ask = "\n\nPlease confirm the expected timeline for test results."
        elif owner == QUALITY:
            intro = "Dear Sir,\n\nKindly review the customer requirements below and confirm whether we can meet them:"
            ask = "\n\nPlease also highlight any deviations or testing required."
        else:
            intro = "Dear Sir,\n\nKindly review the items below and advise:"
            ask = "\n\nRequest your priority response."
        drafts[owner] = intro + "\n\n" + body + ask + SIGN
    return drafts

# ----------------------------------------------------------------------------
# 6. UI
# ----------------------------------------------------------------------------
ss = st.session_state
ss.setdefault("data", None)
ss.setdefault("tracker", [])
ss.setdefault("t_start", None)

st.title("🔧 Enquiry Triage Copilot")
st.caption("AI reads the enquiry → rules decide the route → engineer signs off. "
           "Demo uses fictional enquiries only.")

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["1 · Paste & Extract", "2 · Review & Decide", "3 · Email drafts", "4 · Tracker", "Rulebook"])

with tab1:
    pick = st.selectbox("Load a sample enquiry", list(SAMPLES.keys()))
    text = st.text_area("Paste enquiry email + TDC text", value=SAMPLES[pick], height=260)
    if st.button("🔍 Extract with AI", type="primary"):
        if not text.strip():
            st.warning("Paste an enquiry first.")
        else:
            ss.t_start = time.time()
            try:
                with st.spinner("Reading enquiry..."):
                    ss.data = ai_extract(text)
                st.success("Extracted. Go to tab 2.")
            except Exception as e:
                ss.data = json.loads(json.dumps(DEMO_EXTRACT))
                st.info(f"AI not available ({e}). Loaded demo extraction for sample A.")
    if ss.data:
        st.json(ss.data, expanded=False)

with tab2:
    d = ss.data
    if not d:
        st.info("Extract an enquiry first.")
    else:
        c1, c2, c3 = st.columns(3)
        d["is_npcil"] = c1.checkbox("NPCIL / nuclear", value=bool(d.get("is_npcil")))
        d["tdc_attached"] = c2.checkbox("Customer TDC available", value=bool(d.get("tdc_attached")))
        known = d.get("business_value_lakh") is not None
        has_v = c3.checkbox("Business value known", value=known)
        val = None
        if has_v:
            val = c3.number_input("Value (Rs lakh)", min_value=0.0, step=0.5,
                                  value=float(d.get("business_value_lakh") or 0))
        if d.get("missing_information"):
            st.warning("Missing: " + "; ".join(d["missing_information"]))
        ctx = {"is_npcil": d["is_npcil"], "tdc_attached": d["tdc_attached"], "value_lakh": val}

        items = d.get("line_items", [])
        decisions = []
        for i, it in enumerate(items):
            with st.expander(f"Item {i+1}: {it.get('product_requested','')} "
                             f"({it.get('quantity_kg') or '?'} kg)", expanded=True):
                a, b, c = st.columns(3)
                it["process"] = a.selectbox("Process", ["", "SAW", "SMAW", "GMAW", "FCAW", "GTAW"],
                                            index=["", "SAW", "SMAW", "GMAW", "FCAW", "GTAW"].index(
                                                it.get("process") if it.get("process") in
                                                ["SAW", "SMAW", "GMAW", "FCAW", "GTAW"] else ""),
                                            key=f"p{i}")
                it["in_range"] = b.selectbox("In Ador range?", ["Not sure", "Yes", "No"], key=f"r{i}")
                it["ador_product"] = c.text_input("Ador product (if any)", key=f"ap{i}")
                for j, r in enumerate(it.get("critical_requirements", [])):
                    x, y, z = st.columns([2, 1, 2])
                    x.markdown(f"**{r.get('type')}**: {r.get('required_value')}  \n"
                               f"<small>source: “{r.get('source_text','')}”</small>",
                               unsafe_allow_html=True)
                    r["status"] = y.selectbox("Status", STATUS_OPTIONS, index=3, key=f"s{i}{j}")
                    r["our_value"] = z.text_input("Our value", key=f"o{i}{j}")
                e, f = st.columns(2)
                it["customer_rejected"] = e.checkbox("Customer rejected deviation", key=f"cr{i}")
                it["perf_shortfall"] = f.checkbox("Test result below requirement", key=f"pf{i}")
                dec = decide(it, ctx)
                decisions.append(dec)
                st.markdown(f"➡️ **{dec['rule']} · {dec['route']}**  \n"
                            f"Owner: {dec['owner']}  \nWhy: {dec['reason']}")
                if dec["notes"]:
                    st.caption(dec["notes"])
        ss.li, ss.decs = items, decisions

with tab3:
    if not ss.data or not ss.get("decs"):
        st.info("Complete tab 2 first.")
    else:
        drafts = build_drafts(ss.data, ss.li, ss.decs)
        for owner, body in drafts.items():
            st.subheader(f"To: {owner}")
            st.code(body, language=None)
        if st.button("💾 Save to tracker", type="primary"):
            mins = round((time.time() - ss.t_start) / 60, 1) if ss.t_start else None
            for it, dec in zip(ss.li, ss.decs):
                ss.tracker.append({
                    "date": datetime.now().strftime("%d-%b-%Y"),
                    "enquiry": ss.data.get("enquiry_ref") or ss.data.get("customer", ""),
                    "item": it.get("product_requested", ""),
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
        st.download_button("⬇️ Download CSV (Jira-importable)", buf.getvalue(),
                           "enquiry_actions.csv", "text/csv")
        st.caption("Tracker lives in this browser session only.")

with tab5:
    st.markdown("""
| Rule | Condition | Route |
|---|---|---|
| R1 | NPCIL / nuclear | NPCIL SOP (TDS → QAP comparison → Quality) |
| R2 | Customer TDC missing | Hold, ask Sales |
| R3 | Value missing when value decides | Hold, ask Sales |
| R4 | Not in range, < Rs 20 L | Regret, ask if recurring |
| R5 | Not in range, ≥ Rs 20 L | TDC sourcing / development |
| R6 | All critical requirements met | Offer |
| R7 | Near miss / no data | First response: offer with deviation |
| R8 | Deviation rejected, < Rs 5 L | Regret |
| R9 | Deviation rejected, Rs 5–20 L | Testing (inform Sales Head) |
| R10 | Deviation rejected, ≥ Rs 20 L | Priority testing (inform Sales Head) |
| R11 | Clear fail | Cannot meet, regret item |
| R12 | Test result below requirement | TDC investigation |
| R13 | Third-party approval asked | Send if available, else say not available |

**Critical requirements:** impact, PWHT, UTS, YS, IGC, ferrite number, diffusible hydrogen, chemistry.
""")
