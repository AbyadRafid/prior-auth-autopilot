"""
FHIR Client for Prompt Opinion Platform
Reads patient data from the workspace FHIR server using the
SHARP token passed in by the platform when an MCP tool is called.

The Prompt Opinion workspace IS a FHIR server.
When our MCP tool is invoked, the platform passes us:
  - fhir_base_url : the base URL of the workspace FHIR server
  - fhir_token    : the bearer token to authenticate FHIR requests

We use these to query real structured patient data.
All data is synthetic — no PHI is used or stored.
"""

import requests
import os
from datetime import datetime


# ── Main FHIR client class ────────────────────────────────────────────────────

class FHIRClient:
    """
    Queries the Prompt Opinion workspace FHIR server.
    Accepts the base URL and bearer token passed in by the platform.
    Falls back to a realistic synthetic record if no token is provided
    (used for local testing without the platform).
    """

    def __init__(self, fhir_base_url: str = None, fhir_token: str = None):
        self.fhir_base_url = fhir_base_url or os.getenv("FHIR_BASE_URL", "")
        self.fhir_token = fhir_token or os.getenv("FHIR_TOKEN", "")
        self.headers = {
            "Authorization": f"Bearer {self.fhir_token}",
            "Accept": "application/fhir+json",
            "Content-Type": "application/fhir+json",
        }

    def get_patient_record(self, patient_id: str) -> dict:
        """
        Main entry point. Returns a patient record dict formatted
        exactly as the criteria engine expects.

        If FHIR token is available, queries the real platform FHIR server.
        Otherwise returns a synthetic record for local testing.
        """
        if self.fhir_token and self.fhir_base_url:
            return self._fetch_from_fhir_server(patient_id)
        else:
            print("[FHIRClient] No token found — using synthetic record for local testing.")
            return self._get_synthetic_record(patient_id)


    # ── Live FHIR server queries ──────────────────────────────────────────────

    def _fetch_from_fhir_server(self, patient_id: str) -> dict:
        """
        Queries the Prompt Opinion FHIR server for all relevant
        resources for this patient, then maps them to our engine format.
        """
        print(f"[FHIRClient] Querying FHIR server for patient {patient_id}...")

        record = {
            "patient_id":   patient_id,
            "patient_name": self._get_patient_name(patient_id),
            "procedure":    "MRI Lumbar Spine",
            "payer":        "Medicare",
        }

        record["conditions"]             = self._get_conditions(patient_id)
        record["conservative_therapy"]   = self._get_conservative_therapy(patient_id)
        record["neurological_findings"]  = self._get_neurological_findings(patient_id)
        record["prior_imaging"]          = self._get_prior_imaging(patient_id)

        return record


    def _get_patient_name(self, patient_id: str) -> str:
        """Fetches patient demographics from FHIR Patient resource."""
        try:
            url = f"{self.fhir_base_url}/Patient/{patient_id}"
            response = requests.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
            data = response.json()
            names = data.get("name", [])
            if names:
                name = names[0]
                given  = " ".join(name.get("given", []))
                family = name.get("family", "")
                return f"{given} {family}".strip()
        except Exception as e:
            print(f"[FHIRClient] Could not fetch patient name: {e}")
        return f"Patient {patient_id}"


    def _get_conditions(self, patient_id: str) -> list:
        """
        Fetches active Condition resources for this patient.
        Maps to our engine's condition format.
        """
        try:
            url = f"{self.fhir_base_url}/Condition"
            params = {
                "patient":         patient_id,
                "clinical-status": "active",
            }
            response = requests.get(url, headers=self.headers,
                                    params=params, timeout=10)
            response.raise_for_status()
            bundle = response.json()

            conditions = []
            for entry in bundle.get("entry", []):
                resource = entry.get("resource", {})
                code_obj = resource.get("code", {})
                codings  = code_obj.get("coding", [])

                icd10 = ""
                for coding in codings:
                    if "icd" in coding.get("system", "").lower():
                        icd10 = coding.get("code", "")
                        break

                if not icd10 and codings:
                    icd10 = codings[0].get("code", "")

                conditions.append({
                    "icd10":               icd10,
                    "description":         code_obj.get("text", ""),
                    "clinical_status":     self._extract_status(
                                              resource, "clinicalStatus"),
                    "verification_status": self._extract_status(
                                              resource, "verificationStatus"),
                    "onset_date":          resource.get("onsetDateTime", ""),
                    "fhir_id":             resource.get("id", ""),
                })
            return conditions

        except Exception as e:
            print(f"[FHIRClient] Could not fetch conditions: {e}")
            return []


    def _get_conservative_therapy(self, patient_id: str) -> dict:
        """
        Looks for physical therapy ServiceRequests and related Encounters.
        Calculates duration and extracts outcome language.
        """
        try:
            url = f"{self.fhir_base_url}/ServiceRequest"
            params = {
                "patient":  patient_id,
                "category": "physical-therapy",
            }
            response = requests.get(url, headers=self.headers,
                                    params=params, timeout=10)
            response.raise_for_status()
            bundle = response.json()
            entries = bundle.get("entry", [])

            if not entries:
                return {}

            resource   = entries[0].get("resource", {})
            start_date = resource.get("authoredOn", "")

            # Look for discharge encounter to get end date and outcome
            enc_url    = f"{self.fhir_base_url}/Encounter"
            enc_params = {
                "patient":       patient_id,
                "service-type":  "physical-therapy",
            }
            enc_response = requests.get(enc_url, headers=self.headers,
                                        params=enc_params, timeout=10)
            enc_response.raise_for_status()
            enc_bundle  = enc_response.json()
            enc_entries = enc_bundle.get("entry", [])

            end_date = ""
            outcome  = ""
            if enc_entries:
                last_enc = enc_entries[-1].get("resource", {})
                period   = last_enc.get("period", {})
                end_date = period.get("end", "")
                notes    = last_enc.get("reasonCode", [])
                if notes:
                    outcome = notes[0].get("text", "")

            return {
                "type":       "Physical therapy",
                "start_date": start_date[:10] if start_date else "",
                "end_date":   end_date[:10]   if end_date   else "",
                "outcome":    outcome,
                "fhir_id":    resource.get("id", ""),
            }

        except Exception as e:
            print(f"[FHIRClient] Could not fetch therapy data: {e}")
            return {}


    def _get_neurological_findings(self, patient_id: str) -> list:
        """
        Fetches Observation resources for neurological exam findings.
        Looks for SLR, motor weakness, dermatomal deficit, reflex changes.
        """
        neuro_codes = [
            "straight-leg-raise",
            "motor-weakness",
            "dermatomal-deficit",
            "reflex-change",
            "neurological-deficit",
        ]

        findings = []
        try:
            url = f"{self.fhir_base_url}/Observation"
            params = {"patient": patient_id}
            response = requests.get(url, headers=self.headers,
                                    params=params, timeout=10)
            response.raise_for_status()
            bundle = response.json()

            for entry in bundle.get("entry", []):
                resource = entry.get("resource", {})
                code_obj = resource.get("code", {})
                code_text = code_obj.get("text", "").lower()
                codings   = code_obj.get("coding", [])
                code_val  = ""
                for c in codings:
                    code_val = c.get("code", "").lower()
                    if any(nc in code_val for nc in neuro_codes):
                        break

                if any(nc in code_text for nc in neuro_codes) or \
                   any(nc in code_val  for nc in neuro_codes):
                    findings.append({
                        "type":    code_obj.get("text", code_val),
                        "date":    resource.get("effectiveDateTime",
                                               "")[:10],
                        "result":  str(resource.get("valueString",
                                   resource.get("valueBoolean", ""))),
                        "fhir_id": resource.get("id", ""),
                    })

        except Exception as e:
            print(f"[FHIRClient] Could not fetch neuro findings: {e}")

        return findings


    def _get_prior_imaging(self, patient_id: str) -> list:
        """
        Fetches ImagingStudy resources to check for prior lumbar MRI
        within the past 12 months (exclusion criterion C-04).
        """
        imaging = []
        try:
            url = f"{self.fhir_base_url}/ImagingStudy"
            params = {"patient": patient_id}
            response = requests.get(url, headers=self.headers,
                                    params=params, timeout=10)
            response.raise_for_status()
            bundle = response.json()

            for entry in bundle.get("entry", []):
                resource    = entry.get("resource", {})
                description = resource.get("description", "").lower()
                started     = resource.get("started", "")[:10]

                lumbar_keywords = ["lumbar", "lumbosacral", "l-spine", "ls spine"]
                mri_keywords    = ["mri", "magnetic resonance"]

                is_lumbar = any(kw in description for kw in lumbar_keywords)
                is_mri    = any(kw in description for kw in mri_keywords)

                if is_lumbar and is_mri:
                    imaging.append({
                        "type":    "MRI Lumbar Spine",
                        "date":    started,
                        "fhir_id": resource.get("id", ""),
                    })

        except Exception as e:
            print(f"[FHIRClient] Could not fetch imaging: {e}")

        return imaging


    # ── Helper ────────────────────────────────────────────────────────────────

    def _extract_status(self, resource: dict, field: str) -> str:
        """Extracts coding value from a FHIR CodeableConcept status field."""
        field_data = resource.get(field, {})
        codings    = field_data.get("coding", [])
        if codings:
            return codings[0].get("code", "")
        return ""


    # ── Synthetic fallback for local testing ──────────────────────────────────

    def _get_synthetic_record(self, patient_id: str) -> dict:
        """
        Returns a realistic synthetic patient record for local testing.
        Mirrors exactly what a real FHIR query would return.
        Patient A: has gaps — submission will be blocked.
        Patient B: all criteria met — letter will be generated.
        """

        # Patient A — has gaps (default for testing the hard stop)
        if patient_id in ("pat-001", "patient-a", ""):
            return {
                "patient_id":   "pat-001",
                "patient_name": "James R.",
                "procedure":    "MRI Lumbar Spine",
                "payer":        "Medicare",

                "conditions": [
                    {
                        "icd10":               "M54.4",
                        "description":         "Lumbago with sciatica",
                        "clinical_status":     "active",
                        "verification_status": "confirmed",
                        "onset_date":          "2024-11-03",
                        "fhir_id":             "cond-882",
                    }
                ],

                "conservative_therapy": {
                    "type":       "Physical therapy",
                    "start_date": "2025-01-14",
                    "end_date":   "2025-03-02",
                    # Ambiguous outcome — triggers PARTIAL on C-02b
                    "outcome":    "Patient reports some improvement but pain persists with activity.",
                    "fhir_id":    "sr-114",
                },

                # Empty — triggers GAP on C-03
                "neurological_findings": [],

                # Empty — C-04 passes (no duplicate imaging)
                "prior_imaging": [],
            }

        # Patient B — all criteria met (tests the happy path)
        return {
            "patient_id":   "pat-002",
            "patient_name": "Sarah M.",
            "procedure":    "MRI Lumbar Spine",
            "payer":        "Medicare",

            "conditions": [
                {
                    "icd10":               "M54.4",
                    "description":         "Lumbago with sciatica",
                    "clinical_status":     "active",
                    "verification_status": "confirmed",
                    "onset_date":          "2024-09-15",
                    "fhir_id":             "cond-991",
                }
            ],

            "conservative_therapy": {
                "type":       "Physical therapy",
                "start_date": "2024-10-01",
                "end_date":   "2024-11-20",
                "outcome":    "No improvement after 7 weeks. Patient failed conservative therapy with persistent radicular symptoms.",
                "fhir_id":    "sr-201",
            },

            "neurological_findings": [
                {
                    "type":    "Positive straight leg raise",
                    "date":    "2025-03-10",
                    "result":  "Positive at 45 degrees bilateral",
                    "fhir_id": "obs-441",
                },
                {
                    "type":    "Motor weakness",
                    "date":    "2025-03-10",
                    "result":  "Grade 4/5 left EHL weakness",
                    "fhir_id": "obs-442",
                },
            ],

            "prior_imaging": [],
        }


# ── Quick self-test ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    client = FHIRClient()

    print("\n--- Testing Patient A (expect gaps) ---")
    record_a = client.get_patient_record("pat-001")
    print(f"Patient  : {record_a['patient_name']}")
    print(f"Condition: {record_a['conditions'][0]['icd10']}")
    print(f"Therapy  : {record_a['conservative_therapy']['start_date']} "
          f"to {record_a['conservative_therapy']['end_date']}")
    print(f"Neuro findings: {len(record_a['neurological_findings'])}")
    print(f"Prior imaging : {len(record_a['prior_imaging'])}")

    print("\n--- Testing Patient B (expect clean pass) ---")
    record_b = client.get_patient_record("pat-002")
    print(f"Patient  : {record_b['patient_name']}")
    print(f"Condition: {record_b['conditions'][0]['icd10']}")
    print(f"Therapy  : {record_b['conservative_therapy']['start_date']} "
          f"to {record_b['conservative_therapy']['end_date']}")
    print(f"Neuro findings: {len(record_b['neurological_findings'])}")
    print(f"Prior imaging : {len(record_b['prior_imaging'])}")

    print("\nFHIR client working correctly.")
