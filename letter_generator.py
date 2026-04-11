"""
Prior Authorization Letter Generator
Uses Claude to write a clinical justification letter.

Critical design rule:
This module is ONLY called when the criteria engine returns
a readiness score >= 80. It never runs on incomplete cases.
That hard stop is what makes this system trustworthy.
"""

import os
import anthropic
from dotenv import load_dotenv
from criteria_engine import PriorAuthCriteriaEngine, DecisionResult, CriterionStatus

load_dotenv()


# ── Letter generator ──────────────────────────────────────────────────────────

class LetterGenerator:
    """
    Generates a clinical prior authorization justification letter
    using Claude. Only callable after criteria engine clears.
    """

    MODEL = "claude-sonnet-4-20250514"

    def __init__(self):
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise ValueError(
                "ANTHROPIC_API_KEY not found. "
                "Check your .env file."
            )
        self.client = anthropic.Anthropic(api_key=api_key)


    def generate(self, decision: DecisionResult) -> dict:
        """
        Main entry point. Takes a DecisionResult from the criteria engine.
        Returns a dict with the letter text and metadata.

        Will refuse to generate if submission is blocked.
        """

        # Hard stop — this is the safety gate
        if decision.submission_blocked:
            gaps = [
                r for r in decision.criteria_results
                if r.status in (CriterionStatus.GAP, CriterionStatus.PARTIAL)
            ]
            gap_list = "\n".join(
                f"  - {r.criterion_id} {r.criterion_title}: {r.action_required}"
                for r in gaps
            )
            return {
                "success":    False,
                "blocked":    True,
                "reason":     "Letter generation blocked. Criteria not fully satisfied.",
                "gaps":       gap_list,
                "readiness":  decision.readiness_score,
                "letter":     None,
            }

        # Build the prompt from the decision result
        prompt = self._build_prompt(decision)

        # Call Claude
        print(f"[LetterGenerator] Generating letter for {decision.patient_name}...")
        message = self.client.messages.create(
            model=self.MODEL,
            max_tokens=1500,
            messages=[
                {"role": "user", "content": prompt}
            ],
        )

        letter_text = message.content[0].text

        return {
            "success":         True,
            "blocked":         False,
            "readiness":       decision.readiness_score,
            "patient_name":    decision.patient_name,
            "procedure":       decision.procedure,
            "payer":           decision.payer,
            "policy_cited":    f"{decision.criteria_results[0].source.split(' ')[0]}",
            "evaluated_at":    decision.evaluated_at,
            "letter":          letter_text,
            "criteria_met":    len([r for r in decision.criteria_results
                                    if r.status == CriterionStatus.MET]),
            "total_criteria":  len(decision.criteria_results),
        }


    def _build_prompt(self, decision: DecisionResult) -> str:
        """
        Builds the Claude prompt from the structured decision result.
        Every claim in the letter maps back to a specific FHIR evidence item.
        """

        # Build evidence summary from met criteria
        evidence_lines = []
        for r in decision.criteria_results:
            if r.status == CriterionStatus.MET:
                evidence_lines.append(
                    f"- {r.criterion_title}: {r.evidence} "
                    f"[Source: {r.source}]"
                )

        evidence_block = "\n".join(evidence_lines)

        prompt = f"""You are a clinical documentation specialist writing a 
prior authorization justification letter for submission to a Medicare payer.

Write a professional, concise prior authorization letter based strictly 
on the verified clinical evidence below. 

IMPORTANT RULES:
1. Only cite evidence that appears in the verified evidence list below.
2. Do not invent or assume any clinical details not listed.
3. Each clinical claim must reference its FHIR source in brackets.
4. Use formal medical language appropriate for a payer reviewer.
5. The letter must be under 400 words.
6. End with a clear statement that all criteria under the cited policy have been met.

PATIENT DETAILS:
- Name: {decision.patient_name}
- Procedure requested: {decision.procedure}
- Payer: {decision.payer}
- Policy: CMS LCD L38072 — MRI Lumbar Spine
- Readiness score: {decision.readiness_score}/100

VERIFIED CLINICAL EVIDENCE (from FHIR record):
{evidence_block}

Write the letter now. Start with "To Whom It May Concern," and end with 
a signature block for the ordering physician.
Do not add any commentary before or after the letter itself.
"""
        return prompt


# ── Quick self-test ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    from fhir_client import FHIRClient

    client  = FHIRClient()
    engine  = PriorAuthCriteriaEngine()
    gen     = LetterGenerator()

    # Test 1: Patient A — should be BLOCKED
    print("\n" + "="*60)
    print("TEST 1 — Patient A (expect hard stop)")
    print("="*60)
    record_a   = client.get_patient_record("pat-001")
    decision_a = engine.evaluate(record_a)
    result_a   = gen.generate(decision_a)

    if result_a["blocked"]:
        print(f"BLOCKED correctly. Score: {result_a['readiness']}/100")
        print(f"Reason: {result_a['reason']}")
        print(f"Gaps:\n{result_a['gaps']}")
    else:
        print("ERROR: Should have been blocked but was not.")

    # Test 2: Patient B — should GENERATE letter
    print("\n" + "="*60)
    print("TEST 2 — Patient B (expect letter)")
    print("="*60)
    record_b   = client.get_patient_record("pat-002")
    decision_b = engine.evaluate(record_b)
    result_b   = gen.generate(decision_b)

    if result_b["success"]:
        print(f"Letter generated. Score: {result_b['readiness']}/100")
        print(f"Criteria met: {result_b['criteria_met']}/{result_b['total_criteria']}")
        print("\n--- LETTER ---\n")
        print(result_b["letter"])
    else:
        print(f"ERROR: {result_b['reason']}")
