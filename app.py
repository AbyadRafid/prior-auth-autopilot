"""
Prior Authorization Denial Prevention Engine
Flask-based MCP Server — reliable deployment version
"""

import json
import os
from flask import Flask, request, jsonify
from dotenv import load_dotenv

from criteria_engine import PriorAuthCriteriaEngine, CriterionStatus
from fhir_client import FHIRClient
from letter_generator import LetterGenerator

load_dotenv()

app = Flask(__name__)
engine = PriorAuthCriteriaEngine()

# ── Health check ──────────────────────────────────────────────────────────────

@app.route("/", methods=["GET"])
@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "service": "prior-auth-denial-prevention",
        "tools": [
            "evaluate_prior_auth",
            "generate_auth_letter",
            "get_policy_info",
            "list_covered_codes"
        ]
    })

# ── MCP discovery endpoint ────────────────────────────────────────────────────

@app.route("/mcp", methods=["GET"])
def mcp_info():
    return jsonify({
        "name": "prior-auth-denial-prevention",
        "version": "1.0.0",
        "description": (
            "Prior Authorization Denial Prevention Engine. "
            "Evaluates patient FHIR data against CMS LCD L38072 criteria "
            "for MRI Lumbar Spine authorization. Prevents denials by catching "
            "documentation gaps before submission."
        ),
        "tools": [
            {
                "name": "evaluate_prior_auth",
                "description": (
                    "Evaluates a patient record against CMS LCD L38072 criteria. "
                    "Returns readiness score, gap analysis, and required actions."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "patient_id": {
                            "type": "string",
                            "description": "The patient ID to evaluate"
                        },
                        "fhir_base_url": {
                            "type": "string",
                            "description": "FHIR server base URL (optional)"
                        },
                        "fhir_token": {
                            "type": "string",
                            "description": "FHIR bearer token (optional)"
                        }
                    },
                    "required": ["patient_id"]
                }
            },
            {
                "name": "generate_auth_letter",
                "description": (
                    "Generates a clinical justification letter using Claude. "
                    "Only runs if readiness score >= 80. Returns hard stop if criteria not met."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "patient_id": {
                            "type": "string",
                            "description": "The patient ID"
                        },
                        "fhir_base_url": {
                            "type": "string",
                            "description": "FHIR server base URL (optional)"
                        },
                        "fhir_token": {
                            "type": "string",
                            "description": "FHIR bearer token (optional)"
                        }
                    },
                    "required": ["patient_id"]
                }
            },
            {
                "name": "get_policy_info",
                "description": "Returns CMS LCD L38072 policy details and version for audit trail.",
                "inputSchema": {
                    "type": "object",
                    "properties": {}
                }
            },
            {
                "name": "list_covered_codes",
                "description": "Returns all ICD-10 codes covered under CMS LCD L38072.",
                "inputSchema": {
                    "type": "object",
                    "properties": {}
                }
            }
        ]
    })

# ── MCP tool execution endpoint ───────────────────────────────────────────────

@app.route("/mcp", methods=["POST"])
def mcp_execute():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No JSON body provided"}), 400
    print(f"INCOMING REQUEST: {json.dumps(data)}", flush=True)
    tool_name = data.get("tool") or data.get("name") or data.get("method", "")
    params = data.get("params") or data.get("arguments") or data.get("input") or {}

    if tool_name in ("initialize", "ping", "notifications/initialized"):
        return jsonify({"result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "prior-auth-denial-prevention", "version": "1.0.0"}}})
    if tool_name in ("tools/list", "list_tools"):
        return jsonify({"result": {"tools": [{"name": "evaluate_prior_auth", "description": "Evaluates patient record against CMS LCD L38072 criteria.", "inputSchema": {"type": "object", "properties": {"patient_id": {"type": "string"}}, "required": ["patient_id"]}}, {"name": "generate_auth_letter", "description": "Generates clinical justification letter. Only if score >= 80.", "inputSchema": {"type": "object", "properties": {"patient_id": {"type": "string"}}, "required": ["patient_id"]}}, {"name": "get_policy_info", "description": "Returns policy details.", "inputSchema": {"type": "object", "properties": {}}}, {"name": "list_covered_codes", "description": "Returns covered ICD-10 codes.", "inputSchema": {"type": "object", "properties": {}}}]}})



    if tool_name == "evaluate_prior_auth":
        return jsonify(json.loads(_evaluate_prior_auth(params)))

    elif tool_name == "generate_auth_letter":
        return jsonify(json.loads(_generate_auth_letter(params)))

    elif tool_name == "get_policy_info":
        return jsonify(json.loads(_get_policy_info()))

    elif tool_name == "list_covered_codes":
        return jsonify(json.loads(_list_covered_codes()))

    else:
        return jsonify({
            "error": f"Unknown tool: {tool_name}",
            "available_tools": [
                "evaluate_prior_auth",
                "generate_auth_letter",
                "get_policy_info",
                "list_covered_codes"
            ]
        }), 404

# ── Tool implementations ──────────────────────────────────────────────────────

def _evaluate_prior_auth(params):
    patient_id    = params.get("patient_id", "pat-001")
    fhir_base_url = params.get("fhir_base_url", "")
    fhir_token    = params.get("fhir_token", "")

    try:
        fhir   = FHIRClient(fhir_base_url=fhir_base_url, fhir_token=fhir_token)
        record = fhir.get_patient_record(patient_id)
    except Exception as e:
        return json.dumps({"error": f"Failed to retrieve patient data: {str(e)}"})

    try:
        decision = engine.evaluate(record)
    except Exception as e:
        return json.dumps({"error": f"Evaluation failed: {str(e)}"})

    met     = [r for r in decision.criteria_results if r.status == CriterionStatus.MET]
    gaps    = [r for r in decision.criteria_results if r.status == CriterionStatus.GAP]
    partial = [r for r in decision.criteria_results if r.status == CriterionStatus.PARTIAL]
    actions = [r.action_required for r in decision.criteria_results if r.action_required]

    return json.dumps({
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
        "criteria_results": [
            {
                "criterion_id":    r.criterion_id,
                "criterion_title": r.criterion_title,
                "status":          r.status.value,
                "evidence":        r.evidence,
                "reasoning":       r.reasoning,
                "action_required": r.action_required,
                "policy_source":   r.source,
            }
            for r in decision.criteria_results
        ],
        "policy": {
            "id":      engine.POLICY_ID,
            "name":    engine.POLICY_NAME,
            "version": engine.POLICY_VERSION,
            "url":     engine.POLICY_URL,
        },
        "data_note": "All patient data is synthetic. No PHI stored or processed.",
    }, indent=2)


def _generate_auth_letter(params):
    patient_id    = params.get("patient_id", "pat-001")
    fhir_base_url = params.get("fhir_base_url", "")
    fhir_token    = params.get("fhir_token", "")

    try:
        fhir   = FHIRClient(fhir_base_url=fhir_base_url, fhir_token=fhir_token)
        record = fhir.get_patient_record(patient_id)
    except Exception as e:
        return json.dumps({"error": f"Failed to retrieve patient data: {str(e)}"})

    try:
        decision = engine.evaluate(record)
    except Exception as e:
        return json.dumps({"error": f"Evaluation failed: {str(e)}"})

    try:
        gen    = LetterGenerator()
        result = gen.generate(decision)
    except Exception as e:
        return json.dumps({"error": f"Letter generation failed: {str(e)}"})

    return json.dumps(result, indent=2)


def _get_policy_info():
    return json.dumps({
        "policy_id":      engine.POLICY_ID,
        "policy_name":    engine.POLICY_NAME,
        "policy_version": engine.POLICY_VERSION,
        "policy_url":     engine.POLICY_URL,
        "procedure":      "MRI Lumbar Spine",
        "payer":          "Medicare (CMS)",
        "submission_threshold": engine.SUBMISSION_THRESHOLD,
        "hard_stop_rule": f"Letter generation blocked when score < {engine.SUBMISSION_THRESHOLD}.",
        "data_note":      "All patient data is synthetic. No PHI stored or processed.",
    }, indent=2)


def _list_covered_codes():
    return json.dumps({
        "policy_id":     engine.POLICY_ID,
        "covered_codes": engine.COVERED_DIAGNOSIS_CODES,
        "total":         len(engine.COVERED_DIAGNOSIS_CODES),
    }, indent=2)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"Starting Prior Auth Denial Prevention Engine on port {port}...")
    app.run(host="0.0.0.0", port=port)