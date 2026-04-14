"""
FHIR Client for Prompt Opinion Platform
Reads patient data from the workspace FHIR server using the
SHARP token passed in by the platform when an MCP tool is called.
All data is synthetic — no PHI is used or stored.
"""

import requests
import os
from datetime import datetime


class FHIRClient:
    def __init__(self, fhir_base_url: str = None, fhir_token: str = None):
        self.fhir_base_url = fhir_base_url or os.getenv("FHIR_BASE_URL", "")
        self.fhir_token    = fhir_token    or os.getenv("FHIR_TOKEN", "")
        self.headers = {
            "Authorization": f"Bearer {self.fhir_token}",
            "Accept":        "application/fhir+json",
            "Content-Type":  "application/fhir+json",
        }

    def get_patient_record(self, patient_id: str) -> dict:
        if self.fhir_token and self.fhir_base_url:
            return self._fetch_from_fhir_server(patient_id)
        else:
            print("[FHIRClient] No token found — using synthetic record for local testing.")
            return self._get_synthetic_record(patient_id)

    def _not_found_record(self, patient_id: str) -> dict:
        return {
            "error":                f"Patient '{patient_id}' not found in FHIR server.",
            "patient_id":           patient_id,
            "patient_name":         "Unknown",
            "procedure":            "MRI Lumbar Spine",
            "payer":                "Medicare",
            "conditions":           [],
            "conservative_therapy": {},
            "neurological_findings":[],
            "prior_imaging":        [],
        }

    def _fetch_from_fhir_server(self, patient_id: str) -> dict:
        print(f"[FHIRClient] Querying FHIR server for patient {patient_id}...")

        # First verify patient exists
        try:
            url      = f"{self.fhir_base_url}/Patient/{patient_id}"
            response = requests.get(url, headers=self.headers, timeout=10)
            if response.status_code == 404:
                print(f"[FHIRClient] Patient {patient_id} not found (404)")
                return self._not_found_record(patient_id)
            response.raise_for_status()
            patient_data = response.json()
            names = patient_data.get("name", [])
            patient_name = f"Patient {patient_id}"
            if names:
                name   = names[0]
                given  = " ".join(name.get("given", []))
                family = name.get("family", "")
                patient_name = f"{given} {family}".strip()
        except requests.exceptions.HTTPError as e:
            print(f"[FHIRClient] HTTP error fetching patient: {e}")
            return self._not_found_record(patient_id)
        except Exception as e:
            print(f"[FHIRClient] Error fetching patient: {e}")
            return self._not_found_record(patient_id)

        record = {
            "patient_id":   patient_id,
            "patient_name": patient_name,
            "procedure":    "MRI Lumbar Spine",
            "payer":        "Medicare",
        }
        record["conditions"]            = self._get_conditions(patient_id)
        record["conservative_therapy"]  = self._get_conservative_therapy(patient_id)
        record["neurological_findings"] = self._get_neurological_findings(patient_id)
        record["prior_imaging"]         = self._get_prior_imaging(patient_id)
        return record

    def _get_patient_name(self, patient_id: str) -> str:
        try:
            url      = f"{self.fhir_base_url}/Patient/{patient_id}"
            response = requests.get(url, headers=self.headers, timeout=10)
            response.raise_for_status()
            data  = response.json()
            names = data.get("name", [])
            if names:
                name   = names[0]
                given  = " ".join(name.get("given", []))
                family = name.get("family", "")
                return f"{given} {family}".strip()
        except Exception as e:
            print(f"[FHIRClient] Could not fetch patient name: {e}")
        return f"Patient {patient_id}"

    def _get_conditions(self, patient_id: str) -> list:
        try:
            url    = f"{self.fhir_base_url}/Condition"
            params = {"patient": patient_id, "clinical-status": "active"}
            response = requests.get(url, headers=self.headers, params=params, timeout=10)
            response.raise_for_status()
            bundle = response.json()
            conditions = []
            for entry in bundle.get("entry", []):
                resource = entry.get("resource", {})
                code_obj = resource.get("code", {})
                codings  = code_obj.get("coding", [])
                icd10    = ""
                for coding in codings:
                    if "icd" in coding.get("system", "").lower():
                        icd10 = coding.get("code", "")
                        break
                if not icd10 and codings:
                    icd10 = codings[0].get("code", "")
                conditions.append({
                    "icd10":               icd10,
                    "description":         code_obj.get("text", ""),
                    "clinical_status":     self._extract_status(resource, "clinicalStatus"),
                    "verification_status": self._extract_status(resource, "verificationStatus"),
                    "onset_date":          resource.get("onsetDateTime", ""),
                    "fhir_id":             resource.get("id", ""),
                })
            return conditions
        except Exception as e:
            print(f"[FHIRClient] Could not fetch conditions: {e}")
            return []

    def _get_conservative_therapy(self, patient_id: str) -> dict:
        try:
            url    = f"{self.fhir_base_url}/ServiceRequest"
            params = {"patient": patient_id, "category": "physical-therapy"}
            response = requests.get(url, headers=self.headers, params=params, timeout=10)
            response.raise_for_status()
            bundle  = response.json()
            entries = bundle.get("entry", [])
            if not entries:
                return {}
            resource   = entries[0].get("resource", {})
            start_date = resource.get("authoredOn", "")
            enc_url    = f"{self.fhir_base_url}/Encounter"
            enc_params = {"patient": patient_id, "service-type": "physical-therapy"}
            enc_response = requests.get(enc_url, headers=self.headers, params=enc_params, timeout=10)
            enc_response.raise_for_status()
            enc_entries = enc_response.json().get("entry", [])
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
        neuro_codes = ["straight-leg-raise", "motor-weakness", "dermatomal-deficit",
                       "reflex-change", "neurological-deficit"]
        findings = []
        try:
            url      = f"{self.fhir_base_url}/Observation"
            params   = {"patient": patient_id}
            response = requests.get(url, headers=self.headers, params=params, timeout=10)
            response.raise_for_status()
            for entry in response.json().get("entry", []):
                resource  = entry.get("resource", {})
                code_obj  = resource.get("code", {})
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
                        "date":    resource.get("effectiveDateTime", "")[:10],
                        "result":  str(resource.get("valueString",
                                   resource.get("valueBoolean", ""))),
                        "fhir_id": resource.get("id", ""),
                    })
        except Exception as e:
            print(f"[FHIRClient] Could not fetch neuro findings: {e}")
        return findings

    def _get_prior_imaging(self, patient_id: str) -> list:
        imaging = []
        try:
            url      = f"{self.fhir_base_url}/ImagingStudy"
            params   = {"patient": patient_id}
            response = requests.get(url, headers=self.headers, params=params, timeout=10)
            response.raise_for_status()
            for entry in response.json().get("entry", []):
                resource    = entry.get("resource", {})
                description = resource.get("description", "").lower()
                started     = resource.get("started", "")[:10]
                if any(kw in description for kw in ["lumbar", "lumbosacral", "l-spine"]) and \
                   any(kw in description for kw in ["mri", "magnetic resonance"]):
                    imaging.append({
                        "type":    "MRI Lumbar Spine",
                        "date":    started,
                        "fhir_id": resource.get("id", ""),
                    })
        except Exception as e:
            print(f"[FHIRClient] Could not fetch imaging: {e}")
        return imaging

    def _extract_status(self, resource: dict, field: str) -> str:
        codings = resource.get(field, {}).get("coding", [])
        return codings[0].get("code", "") if codings else ""

    def _get_synthetic_record(self, patient_id: str) -> dict:
        """
        Three synthetic patients for demonstration:
        pat-001 — James R.   — 70/100 — blocked (ambiguous outcome + no neuro exam)
        pat-002 — Sarah M.   — 90/100 — passes  (all criteria met)
        pat-003 — Robert K.  — 20/100 — hard blocked (missing almost everything)
        """
        valid_ids = ("pat-001", "patient-a", "pat-002", "pat-003")
        if patient_id not in valid_ids:
            return self._not_found_record(patient_id)

        if patient_id in ("pat-001", "patient-a"):
            return {
                "patient_id":   "pat-001",
                "patient_name": "James R.",
                "procedure":    "MRI Lumbar Spine",
                "payer":        "Medicare",
                "conditions": [{
                    "icd10":               "M54.4",
                    "description":         "Lumbago with sciatica",
                    "clinical_status":     "active",
                    "verification_status": "confirmed",
                    "onset_date":          "2024-11-03",
                    "fhir_id":             "cond-882",
                }],
                "conservative_therapy": {
                    "type":       "Physical therapy",
                    "start_date": "2025-01-14",
                    "end_date":   "2025-03-02",
                    "outcome":    "Patient reports some improvement but pain persists with activity.",
                    "fhir_id":    "sr-114",
                },
                "neurological_findings": [],
                "prior_imaging":         [],
            }

        if patient_id == "pat-002":
            return {
                "patient_id":   "pat-002",
                "patient_name": "Sarah M.",
                "procedure":    "MRI Lumbar Spine",
                "payer":        "Medicare",
                "conditions": [{
                    "icd10":               "M54.4",
                    "description":         "Lumbago with sciatica",
                    "clinical_status":     "active",
                    "verification_status": "confirmed",
                    "onset_date":          "2024-09-15",
                    "fhir_id":             "cond-991",
                }],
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

        if patient_id == "pat-003":
            return {
                "patient_id":   "pat-003",
                "patient_name": "Robert K.",
                "procedure":    "MRI Lumbar Spine",
                "payer":        "Medicare",
                "conditions": [{
                    "icd10":               "M54.5",
                    "description":         "Low back pain, unspecified",
                    "clinical_status":     "active",
                    "verification_status": "confirmed",
                    "onset_date":          "2025-02-01",
                    "fhir_id":             "cond-333",
                }],
                "conservative_therapy": {},
                "neurological_findings": [],
                "prior_imaging": [
                    {
                        "type":    "MRI Lumbar Spine",
                        "date":    "2025-06-01",
                        "fhir_id": "img-101",
                    }
                ],
            }


if __name__ == "__main__":
    client = FHIRClient()
    for pid in ["pat-001", "pat-002", "pat-003", "xyz-invalid"]:
        print(f"\n--- {pid} ---")
        record = client.get_patient_record(pid)
        print(f"Patient : {record.get('patient_name', 'ERROR')}")
        if "error" in record:
            print(f"Error   : {record['error']}")