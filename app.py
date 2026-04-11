"""
Prior Authorization Denial Prevention Engine
MCP Server — Path A Submission
Agents Assemble Hackathon 2026

Tools exposed:
  1. evaluate_prior_auth     — FHIR query + criteria check + gap analysis
  2. generate_auth_letter    — Claude letter (only if score >= 80)
  3. get_policy_info         — policy source and version for audit trail
  4. list_covered_codes      — all covered ICD-10 codes under LCD L38072

Architecture:
  - Criteria engine runs WITHOUT AI (deterministic, auditable)
  - AI (Claude) only used for letter generation after criteria clear
  - Hard stop prevents letter generation on incomplete cases
  - All data is synthetic — no PHI stored or processed

Platform integration:
  - Receives FHIR base URL and token from Prompt Opinion SHARP context
  - Queries workspace FHIR server directly using that token
  - Falls back to synthetic records when running locally
"""
import uvicorn
import json
import os
from mcp.server.fastmcp import FastMCP
from dotenv import load_dotenv

from criteria_engine import PriorAuthCriteriaEngine, CriterionStatus
from fhir_client import FHIRClient
from letter_generator import LetterGenerator

load_dotenv()

# ── Create the MCP server ─────────────────────────────────────────────────────

mcp = FastMCP(
    name="prior-auth-denial-prevention",
    instructions="""
You are the Prior Authorization Denial Prevention Engine.

You help clinicians avoid prior auth denials by checking whether
a patient's clinical documentation satisfies payer criteria
BEFORE submission — not after denial.

Your workflow:
1. Call evaluate_prior_auth with a patient ID to get the decision trace.
2. If submission is blocked, show the clinician exactly what is missing.
3. Only call generate_auth_letter after all gaps are resolved.
4. Always cite the policy source and FHIR evidence in your responses.

You do not guess. You do not invent clinical details.
Every verdict is traceable to a policy clause and a patient data point.

All patient data used is synthetic. No real PHI is processed.
""",
)

engine = PriorAuthCriteriaEngine()


# ── Tool 1: evaluate_prior_auth ───────────────────────────────────────────────

@mcp.tool()
def evaluate_prior_auth(
    patient_id: str,
    fhir_base_url: str = "",
    fhir_token: str = "",
) -> str:
    """
    Evaluates a patient's clinical record against CMS LCD L38072 criteria
    for MRI Lumbar Spine prior authorization.

    Queries the Prompt Opinion workspace FHIR server using the provided
    token to retrieve real structured patient data, then runs it through
    the criteria engine to produce a full decision trace.

    Args:
        patient_id:     The FHIR patient ID to evaluate.
        fhir_base_url:  Base URL of the FHIR server (passed by platform).
        fhir_token:     Bearer token for FHIR access (passed by platform).

    Returns:
        JSON string with:
          - readiness_score (0-100)
          - submission_blocked (true/false)
          - per-criterion results: status, evidence, reasoning, action required
          - required_actions list for the clinician
          - policy source with version and URL
    """
    try:
        fhir = FHIRClient(
            fhir_base_url=fhir_base_url or os.getenv("FHIR_BASE_URL", ""),
            fhir_token=fhir_token or os.getenv("FHIR_TOKEN", ""),
        )
        patient_record = fhir.get_patient_record(patient_id)
    except Exception as e:
        return json.dumps({
            "error": f"Failed to retrieve patient data: {str(e)}",
            "hint":  "Check that patient_id is valid and FHIR credentials are correct.",
        })

    try:
        decision = engine.evaluate(patient_record)
    except Exception as e:
        return json.dumps({
            "error": f"Criteria evaluation failed: {str(e)}",
            "hint":  "Check that the patient record contains required FHIR fields.",
        })

    criteria_output = []
    for r in decision.criteria_results:
        criteria_output.append({
            "criterion_id":    r.criterion_id,
            "criterion_title": r.criterion_title,
            "status":          r.status.value,
            "evidence":        r.evidence,
            "reasoning":       r.reasoning,
            "action_required": r.action_required,
            "policy_source":   r.source,
        })

    met     = [r for r in decision.criteria_results if r.status == CriterionStatus.MET]
    gaps    = [r for r in decision.criteria_results if r.status == CriterionStatus.GAP]
    partial = [r for r in decision.criteria_results if r.status == CriterionStatus.PARTIAL]
    actions = [r.action_required for r in decision.criteria_results if r.action_required]

    output = {
        "patient_id":         decision.patient_id,
        "patient_name":       decision.patient_name,
        "procedure":          decision.procedure,
        "payer":              decision.payer,
        "evaluated_at":       decision.evaluated_at,
        "readiness_score":    decision.readiness_score,
        "submission_blocked": decision.submission_blocked,
        "block_reason":       decision.block_reason,
        "summary": {
            "criteria_met":     len(met),
            "criteria_gap":     len(gaps),
            "criteria_partial": len(partial),
            "total_criteria":   len(decision.criteria_results),
            "required_actions": actions,
            "next_step": (
                "Call generate_auth_letter to produce the justification letter."
                if not decision.submission_blocked
                else "Resolve all gaps listed in required_actions before submitting."
            ),
        },
        "criteria_results": criteria_output,
        "policy": {
            "id":      engine.POLICY_ID,
            "name":    engine.POLICY_NAME,
            "version": engine.POLICY_VERSION,
            "url":     engine.POLICY_URL,
        },
        "data_note": "All patient data is synthetic. No PHI stored or processed.",
    }

    return json.dumps(output, indent=2)


# ── Tool 2: generate_auth_letter ──────────────────────────────────────────────

@mcp.tool()
def generate_auth_letter(
    patient_id: str,
    fhir_base_url: str = "",
    fhir_token: str = "",
) -> str:
    """
    Generates a clinical prior authorization justification letter
    using Claude. ONLY runs if the patient's readiness score is >= 80.

    If the score is below 80, returns a hard stop with the specific
    gaps the clinician must resolve first.

    Args:
        patient_id:     The FHIR patient ID.
        fhir_base_url:  Base URL of the FHIR server (passed by platform).
        fhir_token:     Bearer token for FHIR access (passed by platform).

    Returns:
        JSON string with the letter text and citations, or a hard stop.
    """
    try:
        fhir = FHIRClient(
            fhir_base_url=fhir_base_url or os.getenv("FHIR_BASE_URL", ""),
            fhir_token=fhir_token or os.getenv("FHIR_TOKEN", ""),
        )
        patient_record = fhir.get_patient_record(patient_id)
    except Exception as e:
        return json.dumps({"error": f"Failed to retrieve patient data: {str(e)}"})

    try:
        decision = engine.evaluate(patient_record)
    except Exception as e:
        return json.dumps({"error": f"Criteria evaluation failed: {str(e)}"})

    try:
        gen    = LetterGenerator()
        result = gen.generate(decision)
    except Exception as e:
        return json.dumps({
            "error": f"Letter generation failed: {str(e)}",
            "hint":  "Check that ANTHROPIC_API_KEY is set in your .env file.",
        })

    return json.dumps(result, indent=2)


# ── Tool 3: get_policy_info ───────────────────────────────────────────────────

@mcp.tool()
def get_policy_info() -> str:
    """
    Returns the payer policy details this server evaluates against.
    Use for audit trail and transparency.

    Returns:
        JSON with policy name, version, source URL, and criteria summary.
    """
    info = {
        "policy_id":      engine.POLICY_ID,
        "policy_name":    engine.POLICY_NAME,
        "policy_version": engine.POLICY_VERSION,
        "policy_url":     engine.POLICY_URL,
        "procedure":      "MRI Lumbar Spine",
        "payer":          "Medicare (CMS)",
        "submission_threshold": engine.SUBMISSION_THRESHOLD,
        "criteria": [
            {
                "id":          "C-01",
                "title":       "Clinical indication",
                "description": "Active confirmed ICD-10 diagnosis from covered list.",
                "logic":       "MUST match at least one covered code",
            },
            {
                "id":          "C-02a",
                "title":       "Conservative therapy duration",
                "description": "PT or equivalent documented for at least 42 days.",
                "logic":       "MUST be >= 42 days",
            },
            {
                "id":          "C-02b",
                "title":       "Treatment failure",
                "description": "Explicit documentation that conservative therapy failed.",
                "logic":       "MUST have failure language in outcome note",
            },
            {
                "id":          "C-03",
                "title":       "Neurological finding",
                "description": "SLR, motor weakness, or reflex change within 90 days.",
                "logic":       "MUST have at least one recent finding",
            },
            {
                "id":          "C-04",
                "title":       "No duplicate imaging",
                "description": "No lumbar MRI within past 12 months without new indication.",
                "logic":       "MUST NOT have recent prior imaging",
            },
        ],
        "hard_stop_rule": (
            f"Letter generation blocked when readiness score < "
            f"{engine.SUBMISSION_THRESHOLD}."
        ),
        "data_note": "All patient data is synthetic. No PHI stored or processed.",
    }
    return json.dumps(info, indent=2)


# ── Tool 4: list_covered_codes ────────────────────────────────────────────────

@mcp.tool()
def list_covered_codes() -> str:
    """
    Returns all ICD-10 codes covered under CMS LCD L38072.
    Use to verify which diagnosis codes satisfy criterion C-01.

    Returns:
        JSON mapping each ICD-10 code to its description.
    """
    output = {
        "policy_id":     engine.POLICY_ID,
        "covered_codes": engine.COVERED_DIAGNOSIS_CODES,
        "total":         len(engine.COVERED_DIAGNOSIS_CODES),
        "usage_note": (
            "Diagnosis must match one of these codes with "
            "clinical_status=active and verification_status=confirmed."
        ),
    }
    return json.dumps(output, indent=2)


# ── Entry point ───────────────────────────────────────────────────────────────

import uvicorn
import os
from starlette.routing import Route
from starlette.responses import JSONResponse
from starlette.applications import Starlette

async def health(request):
    return JSONResponse({"status": "ok", "service": "prior-auth-denial-prevention"})

mcp_app = mcp.streamable_http_app()

routes = [
    Route("/health", health),
    Route("/", health),
]

from starlette.routing import Mount
app = Starlette(routes=[
    Route("/health", health),
    Route("/", health),
    Mount("/mcp", app=mcp_app),
])

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"Starting Prior Auth Denial Prevention MCP Server...")
    print(f"Tools: evaluate_prior_auth | generate_auth_letter | get_policy_info | list_covered_codes")
    print(f"Waiting for tool calls from Prompt Opinion platform...")
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )