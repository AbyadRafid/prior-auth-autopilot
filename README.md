[README.md](https://github.com/user-attachments/files/27974828/README.md)
# Prior Auth Denial Prevention Engine

> A decision intelligence layer that converts CMS payer policy into executable logic and verifies patient eligibility before prior authorization submission — catching the documentation gaps that cause first-pass denials before the claim ever leaves the building.

**Built for the [Agents Assemble Hackathon 2026](https://agents-assemble.devpost.com) — Prompt Opinion Platform**

---

## The Problem

Prior authorization denials cost the US healthcare system **$13 billion annually**. The #1 cause is not medical necessity — it is missing or insufficient clinical documentation. Clinicians spend hours submitting prior auth requests only to receive denials for paperwork reasons that could have been caught in minutes.

**Every other prior auth tool automates submission. This one prevents denials before they happen.**

---

## What It Does

This MCP server evaluates a patient's clinical documentation against real CMS payer criteria **before** a prior authorization request is submitted.

For each case, the system:

1. Reads patient clinical data (synthetic demo patients or real FHIR R4 via SMART on FHIR)
2. Evaluates against **CMS LCD L38072** — MRI Lumbar Spine — criterion by criterion
3. Returns a structured decision trace showing exactly what is met, what is missing, and what the clinician must fix
4. **Hard stops letter generation** if the readiness score is below 80 — preventing submission of incomplete cases
5. Generates a clinical justification letter with inline FHIR citations **only when all criteria clear**

---

## The Key Differentiator

The system **refuses** to generate a letter when criteria are not met. This is not a feature — it is a philosophical difference. The hard stop is what makes this system trustworthy, defensible, and enterprise-grade.

---

## Architecture

```
criteria_engine.py     — CMS LCD L38072 converted to executable logic (runs WITHOUT AI)
fhir_client.py         — FHIR R4 patient data retrieval via SHARP context headers
letter_generator.py    — Claude Sonnet letter generation (only after criteria clear)
app.py                 — Flask JSON-RPC 2.0 MCP server (deployed on Railway)
```

**Design principle:** AI is the assistant, not the decision-maker. The criteria engine runs deterministically without Claude. Claude only writes the letter after the rules engine clears the case. If Claude disappears tomorrow, the gap analysis still works.

---

## MCP Tools Exposed

| Tool | Description |
|------|-------------|
| `evaluate_prior_auth` | Evaluates patient record against CMS LCD L38072. Returns readiness score, gap analysis, required actions. |
| `generate_auth_letter` | Generates clinical justification letter. **Hard stop at score < 80.** |
| `get_policy_info` | Returns policy version, source URL, and criteria summary for audit trail. |
| `list_covered_codes` | Returns all covered ICD-10 codes under CMS LCD L38072. |

---

## Demo Patients

This submission uses 3 synthetic patients. No real PHI is stored or processed at any point.

| Patient ID | Name | Score | Result | Scenario |
|------------|------|-------|--------|----------|
| `pat-001` | James R. | 70/100 | **Blocked** | Ambiguous outcome note + no neuro exam |
| `pat-002` | Sarah M. | 90/100 | **Passes** | All criteria met, letter generated |
| `pat-003` | Robert K. | 20/100 | **Hard blocked** | Missing documentation + duplicate imaging found |

---

## CMS LCD L38072 — Criteria Evaluated

| ID | Criterion | Logic |
|----|-----------|-------|
| C-01 | Clinical indication | Active confirmed ICD-10 from covered list |
| C-02a | Conservative therapy ≥ 6 weeks | PT documented for ≥ 42 days |
| C-02b | Treatment failure documented | Explicit failure language in outcome note |
| C-03 | Neurological finding | SLR, motor weakness, or reflex change within 90 days |
| C-04 | No duplicate imaging | No lumbar MRI within past 12 months |

**Source:** [CMS LCD L38072](https://www.cms.gov/medicare-coverage-database/view/lcd.aspx?lcdId=38072) — Version 2024-01

---

## Platform Integration

- **Protocol:** JSON-RPC 2.0 / MCP Streamable HTTP
- **FHIR Context:** Prompt Opinion SHARP extension (`ai.promptopinion/fhir-context`) — receives `X-FHIR-Server-URL`, `X-FHIR-Access-Token`, `X-Patient-ID` headers
- **Deployment:** Railway (always-on, stable public URL)
- **Model:** Claude Sonnet 4 via Anthropic API

---

## Scaling Path

The criteria engine is a framework, not a one-off.

- **New procedure:** Write one new Python class following the same pattern (CT scan, PT, cardiac stress test)
- **New payer:** Source their coverage policy, convert to structured conditions, same engine
- **Production EHR:** Replace synthetic records with real FHIR R4 queries to Epic or Cerner via SMART on FHIR — the FHIR client code already handles this path

---

## Local Setup

```bash
# Clone and set up environment
git clone https://github.com/AbyadRafid/prior-auth-autopilot.git
cd prior-auth-autopilot
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt

# Add your Anthropic API key
echo ANTHROPIC_API_KEY=sk-ant-... > .env

# Run locally
python app.py

# Test the criteria engine
python criteria_engine.py

# Test letter generation
python letter_generator.py
```

---

## Live Demo

- **MCP Server:** `https://prior-auth-autopilot-production.up.railway.app/health`
- **Prompt Opinion Marketplace:** [Prior Auth Denial Prevention](https://app.promptopinion.ai/marketplace)

---

## Try It

In the Prompt Opinion platform with this agent selected:

```
Evaluate prior authorization for patient pat-001
Evaluate prior authorization for patient pat-002
Evaluate prior authorization for patient pat-003
Generate authorization letter for patient pat-002
What policy are you using?
What ICD-10 codes are covered?
```

---

## Built With

Python · Flask · Claude Sonnet (Anthropic) · MCP JSON-RPC 2.0 · FHIR R4 · Prompt Opinion SHARP Context · Railway · GitHub

---

## Hackathon

**Agents Assemble — Healthcare AI Challenge 2026**
Submission deadline: May 11, 2026
Built by: Abyad Rafid

> *"We don't automate prior auth submission. We prevent denials before they happen."*
