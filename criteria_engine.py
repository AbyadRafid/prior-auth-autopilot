"""
Prior Authorization Criteria Engine
Source: CMS LCD L38072 - MRI Lumbar Spine
https://www.cms.gov/medicare-coverage-database/view/lcd.aspx?lcdId=38072

This module converts payer policy prose into structured, executable logic.
It runs independently of AI - the LLM is only used to generate the final letter.
"""

from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional
from enum import Enum


# ── Status types ──────────────────────────────────────────────────────────────

class CriterionStatus(Enum):
    MET = "met"
    GAP = "gap"
    PARTIAL = "partial"


@dataclass
class CriterionResult:
    criterion_id: str
    criterion_title: str
    status: CriterionStatus
    evidence: str           # What was found in the patient record
    reasoning: str          # Why this verdict was reached
    action_required: str    # What the clinician must do if not met (empty if met)
    source: str             # The policy clause this maps to


@dataclass
class DecisionResult:
    patient_id: str
    patient_name: str
    procedure: str
    payer: str
    evaluated_at: str
    criteria_results: list[CriterionResult]
    readiness_score: int    # 0-100
    submission_blocked: bool
    block_reason: str


# ── The criteria engine ───────────────────────────────────────────────────────

class PriorAuthCriteriaEngine:
    """
    Evaluates a patient FHIR record against CMS LCD L38072 criteria
    for MRI Lumbar Spine authorization.

    Design principle: this logic runs without AI.
    AI is only invoked after this engine produces a decision result.
    """

    POLICY_ID = "CMS-LCD-L38072"
    POLICY_NAME = "MRI: Lumbar Spine"
    POLICY_URL = "https://www.cms.gov/medicare-coverage-database/view/lcd.aspx?lcdId=38072"
    POLICY_VERSION = "2024-01"

    # ICD-10 codes that satisfy clinical indication (C-01)
    COVERED_DIAGNOSIS_CODES = {
        "M54.4":  "Lumbago with sciatica",
        "M54.41": "Lumbago with sciatica, right side",
        "M54.42": "Lumbago with sciatica, left side",
        "M54.5":  "Low back pain",
        "M54.50": "Low back pain, unspecified",
        "M51.16": "Intervertebral disc degeneration, lumbar region",
        "M51.17": "Intervertebral disc degeneration, lumbosacral region",
        "G54.4":  "Lumbosacral root disorders",
        "M47.816":"Spondylosis with radiculopathy, lumbar region",
    }

    # Minimum conservative therapy duration in days (C-02a)
    MIN_CONSERVATIVE_THERAPY_DAYS = 42  # 6 weeks

    # How far back to look for neurological findings (C-03)
    NEURO_LOOKBACK_DAYS = 90

    # Minimum readiness score to allow letter generation
    SUBMISSION_THRESHOLD = 80

    def evaluate(self, patient_record: dict) -> DecisionResult:
        """
        Main entry point. Pass in a patient FHIR record dict,
        get back a fully structured DecisionResult.
        """
        results = []

        results.append(self._check_c01_clinical_indication(patient_record))
        results.append(self._check_c02a_conservative_therapy_duration(patient_record))
        results.append(self._check_c02b_treatment_failure(patient_record))
        results.append(self._check_c03_neurological_finding(patient_record))
        results.append(self._check_c04_no_duplicate_imaging(patient_record))

        score = self._calculate_readiness_score(results)
        blocked = score < self.SUBMISSION_THRESHOLD

        gaps = [
            r for r in results
            if r.status in (CriterionStatus.GAP, CriterionStatus.PARTIAL)
        ]
        block_reason = ""
        if blocked:
            block_reason = "Unresolved gaps: " + "; ".join(
                f"{r.criterion_id} ({r.action_required})" for r in gaps
            )

        return DecisionResult(
            patient_id=patient_record.get("patient_id", "unknown"),
            patient_name=patient_record.get("patient_name", "Unknown Patient"),
            procedure=patient_record.get("procedure", "MRI Lumbar Spine"),
            payer=patient_record.get("payer", "Medicare"),
            evaluated_at=datetime.now().isoformat(),
            criteria_results=results,
            readiness_score=score,
            submission_blocked=blocked,
            block_reason=block_reason,
        )


    # ── Individual criterion checks ───────────────────────────────────────────

    def _check_c01_clinical_indication(self, record: dict) -> CriterionResult:
        """
        C-01: Patient must have an active, confirmed diagnosis matching
        at least one covered ICD-10 code.
        Source: LCD L38072 Section A - Covered Indications
        """
        conditions = record.get("conditions", [])

        matched = [
            c for c in conditions
            if c.get("icd10") in self.COVERED_DIAGNOSIS_CODES
            and c.get("clinical_status") == "active"
            and c.get("verification_status") == "confirmed"
        ]

        if matched:
            codes = ", ".join(
                f"{c['icd10']} ({self.COVERED_DIAGNOSIS_CODES[c['icd10']]})"
                for c in matched
            )
            return CriterionResult(
                criterion_id="C-01",
                criterion_title="Clinical indication",
                status=CriterionStatus.MET,
                evidence=f"Active confirmed diagnosis found: {codes}",
                reasoning="At least one covered ICD-10 code present with active/confirmed status.",
                action_required="",
                source=f"{self.POLICY_ID} Section A",
            )

        all_codes = [c.get("icd10", "none") for c in conditions]
        return CriterionResult(
            criterion_id="C-01",
            criterion_title="Clinical indication",
            status=CriterionStatus.GAP,
            evidence=f"Conditions in record: {all_codes}. None match covered codes.",
            reasoning="No active, confirmed ICD-10 code from the covered list was found.",
            action_required="Add a confirmed, active diagnosis using a covered ICD-10 code.",
            source=f"{self.POLICY_ID} Section A",
        )


    def _check_c02a_conservative_therapy_duration(self, record: dict) -> CriterionResult:
        """
        C-02a: Conservative therapy (PT, chiro, medication management) must
        have been attempted for at least 6 weeks (42 days).
        Source: LCD L38072 Section B - Medical Necessity Criteria
        """
        therapy = record.get("conservative_therapy", {})
        start_str = therapy.get("start_date")
        end_str = therapy.get("end_date")

        if not start_str:
            return CriterionResult(
                criterion_id="C-02a",
                criterion_title="Conservative therapy ≥ 6 weeks",
                status=CriterionStatus.GAP,
                evidence="No conservative therapy record found in patient record.",
                reasoning="No PT, chiropractic, or medication management documented.",
                action_required="Document conservative therapy with start and end dates.",
                source=f"{self.POLICY_ID} Section B",
            )

        start = datetime.fromisoformat(start_str)
        end = datetime.fromisoformat(end_str) if end_str else datetime.now()
        duration_days = (end - start).days

        if duration_days >= self.MIN_CONSERVATIVE_THERAPY_DAYS:
            return CriterionResult(
                criterion_id="C-02a",
                criterion_title="Conservative therapy ≥ 6 weeks",
                status=CriterionStatus.MET,
                evidence=f"Therapy from {start_str} to {end_str}: {duration_days} days.",
                reasoning=f"{duration_days} days exceeds the {self.MIN_CONSERVATIVE_THERAPY_DAYS}-day threshold.",
                action_required="",
                source=f"{self.POLICY_ID} Section B",
            )

        return CriterionResult(
            criterion_id="C-02a",
            criterion_title="Conservative therapy ≥ 6 weeks",
            status=CriterionStatus.GAP,
            evidence=f"Therapy documented for only {duration_days} days (from {start_str} to {end_str}).",
            reasoning=f"{duration_days} days is below the required {self.MIN_CONSERVATIVE_THERAPY_DAYS} days.",
            action_required=f"Patient needs {self.MIN_CONSERVATIVE_THERAPY_DAYS - duration_days} more days of documented therapy.",
            source=f"{self.POLICY_ID} Section B",
        )


    def _check_c02b_treatment_failure(self, record: dict) -> CriterionResult:
        """
        C-02b: Conservative therapy must have failed or produced inadequate relief.
        A positive outcome note (e.g. 'some improvement') does NOT satisfy this.
        Source: LCD L38072 Section B
        """
        therapy = record.get("conservative_therapy", {})
        outcome = therapy.get("outcome", "").lower()

        failure_keywords = [
            "failed", "failure", "no improvement", "inadequate",
            "minimal improvement", "no relief", "worsening",
            "unsuccessful", "not responding", "poor response"
        ]
        success_keywords = [
            "improved", "better", "resolved", "good response",
            "significant improvement", "relief achieved"
        ]

        failure_found = any(kw in outcome for kw in failure_keywords)
        success_found = any(kw in outcome for kw in success_keywords)

        if not outcome:
            return CriterionResult(
                criterion_id="C-02b",
                criterion_title="Treatment failure documented",
                status=CriterionStatus.GAP,
                evidence="No outcome documentation found for conservative therapy.",
                reasoning="Outcome field is empty — cannot confirm therapy failed.",
                action_required="Ordering physician must document that conservative therapy produced inadequate relief.",
                source=f"{self.POLICY_ID} Section B",
            )

        if failure_found and not success_found:
            return CriterionResult(
                criterion_id="C-02b",
                criterion_title="Treatment failure documented",
                status=CriterionStatus.MET,
                evidence=f"Outcome note: '{therapy.get('outcome')}'",
                reasoning="Outcome note contains explicit failure language.",
                action_required="",
                source=f"{self.POLICY_ID} Section B",
            )

        if success_found or (not failure_found):
            return CriterionResult(
                criterion_id="C-02b",
                criterion_title="Treatment failure documented",
                status=CriterionStatus.PARTIAL,
                evidence=f"Outcome note: '{therapy.get('outcome')}'",
                reasoning="Outcome language is ambiguous or suggests improvement — does not satisfy failure criterion.",
                action_required="Ordering physician must explicitly attest that conservative therapy was insufficient.",
                source=f"{self.POLICY_ID} Section B",
            )

        return CriterionResult(
            criterion_id="C-02b",
            criterion_title="Treatment failure documented",
            status=CriterionStatus.PARTIAL,
            evidence=f"Outcome note: '{therapy.get('outcome')}'",
            reasoning="Outcome present but language is ambiguous.",
            action_required="Clarify outcome: explicit statement of inadequate response required.",
            source=f"{self.POLICY_ID} Section B",
        )


    def _check_c03_neurological_finding(self, record: dict) -> CriterionResult:
        """
        C-03: At least one neurological finding must be documented by a physician
        within the lookback window (90 days).
        Source: LCD L38072 Section B
        """
        neuro_findings = record.get("neurological_findings", [])
        cutoff = datetime.now() - timedelta(days=self.NEURO_LOOKBACK_DAYS)

        recent = [
            f for f in neuro_findings
            if datetime.fromisoformat(f.get("date", "2000-01-01")) >= cutoff
        ]

        if recent:
            finding_list = "; ".join(
                f"{f['type']} ({f['date']})" for f in recent
            )
            return CriterionResult(
                criterion_id="C-03",
                criterion_title="Neurological finding documented",
                status=CriterionStatus.MET,
                evidence=f"Findings within {self.NEURO_LOOKBACK_DAYS} days: {finding_list}",
                reasoning="At least one qualifying neurological finding documented within lookback window.",
                action_required="",
                source=f"{self.POLICY_ID} Section B",
            )

        if neuro_findings:
            return CriterionResult(
                criterion_id="C-03",
                criterion_title="Neurological finding documented",
                status=CriterionStatus.PARTIAL,
                evidence=f"Neurological findings exist but all are older than {self.NEURO_LOOKBACK_DAYS} days.",
                reasoning="Findings present but outside the required lookback window.",
                action_required=f"Perform and document a new neurological exam within the past {self.NEURO_LOOKBACK_DAYS} days.",
                source=f"{self.POLICY_ID} Section B",
            )

        return CriterionResult(
            criterion_id="C-03",
            criterion_title="Neurological finding documented",
            status=CriterionStatus.GAP,
            evidence="No neurological findings in patient record.",
            reasoning="No exam findings documented. Diagnosis code alone does not satisfy this criterion.",
            action_required="Physician must document neurological exam: SLR test, dermatomal deficit, motor weakness, or reflex change.",
            source=f"{self.POLICY_ID} Section B",
        )


    def _check_c04_no_duplicate_imaging(self, record: dict) -> CriterionResult:
        """
        C-04: MRI lumbar spine must not have been performed within the
        past 12 months without a documented new clinical indication.
        Source: LCD L38072 Section C - Non-Covered Indications
        """
        prior_imaging = record.get("prior_imaging", [])
        cutoff = datetime.now() - timedelta(days=365)

        recent_mri = [
            i for i in prior_imaging
            if i.get("type", "").lower() in ["mri lumbar spine", "mri lumbar", "lumbar mri"]
            and datetime.fromisoformat(i.get("date", "2000-01-01")) >= cutoff
        ]

        if not recent_mri:
            return CriterionResult(
                criterion_id="C-04",
                criterion_title="No duplicate imaging within 12 months",
                status=CriterionStatus.MET,
                evidence="No prior lumbar MRI found within the past 365 days.",
                reasoning="Exclusion criterion not triggered.",
                action_required="",
                source=f"{self.POLICY_ID} Section C",
            )

        image_list = "; ".join(f"{i['type']} on {i['date']}" for i in recent_mri)
        return CriterionResult(
            criterion_id="C-04",
            criterion_title="No duplicate imaging within 12 months",
            status=CriterionStatus.GAP,
            evidence=f"Prior imaging found: {image_list}",
            reasoning="A lumbar MRI was already performed within 12 months. Repeat imaging requires documented new clinical change.",
            action_required="Document the new clinical change or deterioration that justifies repeat imaging.",
            source=f"{self.POLICY_ID} Section C",
        )


    # ── Scoring ───────────────────────────────────────────────────────────────

    def _calculate_readiness_score(self, results: list[CriterionResult]) -> int:
        """
        Calculates a 0-100 readiness score.
        MET = full points, PARTIAL = half points, GAP = zero points.
        C-04 (exclusion) is weighted double — a hard blocker.
        """
        weights = {
            "C-01":  20,
            "C-02a": 20,
            "C-02b": 20,
            "C-03":  20,
            "C-04":  20,
        }
        score = 0
        for r in results:
            weight = weights.get(r.criterion_id, 10)
            if r.status == CriterionStatus.MET:
                score += weight
            elif r.status == CriterionStatus.PARTIAL:
                score += weight // 2

        return min(score, 100)


# ── Quick self-test ───────────────────────────────────────────────────────────

if __name__ == "__main__":

    # Sample patient record — structured like a real FHIR response
    sample_patient = {
        "patient_id": "pat-001",
        "patient_name": "James R.",
        "procedure": "MRI Lumbar Spine",
        "payer": "Medicare",

        "conditions": [
            {
                "icd10": "M54.4",
                "description": "Lumbago with sciatica",
                "clinical_status": "active",
                "verification_status": "confirmed",
                "onset_date": "2024-11-03",
            }
        ],

        "conservative_therapy": {
            "type": "Physical therapy",
            "start_date": "2025-01-14",
            "end_date": "2025-03-02",
            "outcome": "Patient reports some improvement but pain persists with activity.",
        },

        "neurological_findings": [],  # deliberately empty to trigger a gap

        "prior_imaging": [],  # no prior MRI — exclusion criterion not triggered
    }

    engine = PriorAuthCriteriaEngine()
    result = engine.evaluate(sample_patient)

    print(f"\n{'='*60}")
    print(f"PRIOR AUTH DECISION — {result.patient_name}")
    print(f"Procedure: {result.procedure} | Payer: {result.payer}")
    print(f"Evaluated: {result.evaluated_at}")
    print(f"{'='*60}\n")

    for r in result.criteria_results:
        symbol = {"met": "✅", "gap": "❌", "partial": "⚠️"}[r.status.value]
        print(f"{symbol} {r.criterion_id} — {r.criterion_title}")
        print(f"   Evidence : {r.evidence}")
        print(f"   Reasoning: {r.reasoning}")
        if r.action_required:
            print(f"   ACTION   : {r.action_required}")
        print()

    print(f"{'─'*60}")
    print(f"Readiness score  : {result.readiness_score}/100")
    print(f"Submission blocked: {result.submission_blocked}")
    if result.block_reason:
        print(f"Block reason     : {result.block_reason}")
    print(f"{'='*60}\n")
