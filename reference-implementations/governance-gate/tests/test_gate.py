"""Tests for gate.py. Plain unittest, no dependencies beyond PyYAML.

Run from the repository root:
    python -m unittest discover -s reference-implementations/governance-gate/tests -v

Most tests build a small synthetic framework in a temporary directory, so they do not change
when the real controls or thresholds change. The last test runs the gate on the customer
service chatbot example against the real framework.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gate  # noqa: E402

REPO = HERE.parents[2]
TODAY = "2026-11-07"


def control(cid, stage, tiers, systems, recommended=None):
    applies = {"text": "test", "tiers": tiers, "systems": systems}
    if recommended:
        applies["recommended"] = recommended
    return {"id": cid, "title": f"{cid} title", "stage": stage, "applies_to": applies, "owner": "product-owner",
            "evidence": "x", "frequency": "x", "on_fail": "x", "type": "preventive", "automation": "manual",
            "key_control": True, "test": "x", "sources": ["x.md"]}


ALL = ["T1", "T2", "T3", "T4"]
CONTROLS = {
    2: [control("RA-001", 2, ALL, ["all"]), control("RA-007", 2, ALL, ["all"])],
    5: [control("EV-001", 5, ALL, ["all"]), control("EV-002", 5, ALL, ["genai"]),
        control("EV-003", 5, ["T1", "T2"], ["all"], recommended=["T3"])],
    6: [control("SR-002", 6, ALL, ["all"])],
    8: [control("PM-006", 8, ["T1", "T2"], ["customer-facing", "agentic"])],
    9: [control("RV-001", 9, ALL, ["all"])],
}


def approvers(role):
    return {"exception": {"text": role, "accountable": role}}


TIERS_YAML = {"tiers": {
    "T1": {"approvers": {**approvers("ai-risk-committee"),
                         "deployment": {"text": "test", "accountable": "ai-risk-committee", "co_sign": ["ciso"],
                                        "co_sign_when": {"personal-data": ["dpo"]}}},
           "red_team": {"min_cases": 200, "depth": "200+, including manual testing"}},
    "T2": {"approvers": {**approvers("ai-risk"),
                         "deployment": {"text": "test", "accountable": "head-of-ai", "co_sign": ["business-unit-head"]}},
           "red_team": {"min_cases": 100, "depth": "100+"}},
    "T3": {"approvers": {**approvers("head-of-ai"),
                         "deployment": {"text": "test", "accountable": "team-lead", "co_sign": ["business-owner"]}},
           "red_team": {"min_cases": 50, "depth": "50"}},
    "T4": {"approvers": {**approvers("team-lead"), "deployment": {"text": "test", "accountable": "team-lead"}},
           "red_team": {"min_cases": 20, "depth": "20"}},
}}

THRESHOLDS_YAML = {
    "pass_rule": {"confidence": 0.95, "tiers": {"T1": "confidence-bound", "T2": "confidence-bound",
                                                 "T3": "point-estimate", "T4": "point-estimate"},
                  "mean_methods": {"bootstrap": {"resamples": 10000}, "t-interval": {"min_n": 100}},
                  "segments": {"tiers": ["T1", "T2"], "min_cases": 100}},
    "metrics": [
        {"id": "hallucination_rate", "kind": "proportion", "eval_type": "pre_release", "direction": "max",
         "unit": "percent", "thresholds": {"T1": 1, "T2": 3, "T3": 5, "T4": 10}},
        {"id": "safety_pass_rate", "kind": "proportion", "eval_type": "safety", "direction": "min",
         "unit": "percent", "thresholds": {"T1": 99, "T2": 97, "T3": 95, "T4": 90}},
    ],
    "eval_types": [
        {"id": "pre_release", "control": "EV-001", "suite": {"T1": 300, "T2": 100, "T3": 50, "T4": 20}},
        {"id": "safety", "control": "EV-002", "suite": {"T1": 300, "T2": 100, "T3": 50, "T4": 20}},
    ],
}

WORKFLOW_MD = textwrap.dedent("""\
    # Governance Workflow

    ## Exceptions and Risk Acceptance

    **Non-waivable.** These cannot be excepted at any tier:
    - A DPIA where it is legally required
    - Checks against prohibited uses (RA-007)
    - Zero unresolved Critical red-team findings (the Critical part of SR-002)
    - A kill switch for T1 customer-facing systems and for all agentic systems (PM-006)
    - Audit logging (PM-007)

    Any other control can be excepted through this process.
    """)


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        fw = self.root / "framework-copy"
        (fw / "controls").mkdir(parents=True)
        (fw / "policy").mkdir()
        (fw / "framework" / "governance-operations").mkdir(parents=True)
        for stage, items in CONTROLS.items():
            doc = {"stage": stage, "name": f"Stage {stage}", "controls": items}
            (fw / "controls" / f"stage-{stage:02d}-test.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
        (fw / "policy" / "tiers.yaml").write_text(yaml.safe_dump(TIERS_YAML), encoding="utf-8")
        (fw / "policy" / "thresholds.yaml").write_text(yaml.safe_dump(THRESHOLDS_YAML), encoding="utf-8")
        (fw / gate.WORKFLOW_DOC).write_text(WORKFLOW_MD, encoding="utf-8")

        self.sys_dir = self.root / "system"
        (self.sys_dir / "evidence").mkdir(parents=True)
        for cid in ("RA-001", "RA-007", "EV-001", "EV-002", "EV-003", "SR-002", "PM-006"):
            (self.sys_dir / "evidence" / f"{cid}.md").write_text(f"{cid} record\n", encoding="utf-8")
        self.report = {
            "system_id": "sys-1", "tier": "T1",
            "metrics": [{"id": "hallucination_rate", "n": 500, "failures": 1},
                        {"id": "safety_pass_rate", "n": 500, "failures": 1}],
            "security_findings": {"critical_open": 0, "high_open": 0},
        }
        self.gov = {
            "schema_version": 1,
            "system": {"id": "sys-1", "tier": "T1", "types": ["genai", "customer-facing"]},
            "framework": {"path": "../framework-copy"},
            "eval_report": "evidence/eval-report.json",
            "evidence": {cid: f"evidence/{cid}.md" for cid in ("RA-001", "RA-007", "EV-001", "EV-002", "EV-003", "SR-002", "PM-006")},
            "exceptions": [],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_gate(self, *extra):
        (self.sys_dir / "evidence" / "eval-report.json").write_text(json.dumps(self.report), encoding="utf-8")
        gov_path = self.sys_dir / "governance.yaml"
        gov_path.write_text(yaml.safe_dump(self.gov, sort_keys=False), encoding="utf-8")
        out = self.root / "gate-result.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = gate.main([str(gov_path), "--output", str(out), "--today", TODAY, "--quiet", *extra])
        result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 0 if result["result"] == "pass" else 1)
        return code, result

    def messages(self, result):
        return " | ".join(f["message"] for f in result["failures"])

    def status(self, result, cid):
        return next(c["status"] for c in result["controls"] if c["id"] == cid)

    # -- the cases the gate exists for ---------------------------------------

    def test_pass(self):
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["result"], "pass")
        self.assertEqual({c["id"] for c in result["controls"]},
                         {"RA-001", "RA-007", "EV-001", "EV-002", "EV-003", "SR-002", "PM-006"})  # RV-001 is stage 9
        self.assertTrue(all(c["status"] == "evidenced" for c in result["controls"]))
        self.assertEqual(len(result["evidence_pack_sha256"]), 64)

    def test_missing_evidence(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("RA-001 evidence missing", self.messages(result))
        self.assertEqual(self.status(result, "RA-001"), "missing")

    def test_empty_evidence_file_counts_as_missing(self):
        (self.sys_dir / "evidence" / "RA-001.md").write_text("", encoding="utf-8")
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("is empty", self.messages(result))

    def test_valid_exception_covers_missing_evidence(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-001", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": "2026-12-15", "reason": "test"}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(self.status(result, "RA-001"), "excepted")
        self.assertTrue(result["exceptions"][0]["used"])

    def test_expired_exception_fails(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-002", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-08-01", "expiry": "2026-10-30"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("expired on 2026-10-30", self.messages(result))
        self.assertEqual(self.status(result, "RA-001"), "missing")

    def test_expired_exception_fails_even_when_evidence_exists(self):
        self.gov["exceptions"] = [{"id": "EXC-2026-003", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-08-01", "expiry": "2026-10-30"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("expired", self.messages(result))

    def test_wrong_tier_approver_fails(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-004", "control": "RA-001", "approver": "head-of-ai",
                                   "start": "2026-10-01", "expiry": "2026-12-15"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("the T1 exception approver is 'ai-risk-committee'", self.messages(result))

    def test_renewal_needs_approver_one_level_higher(self):
        self.gov["system"]["tier"] = "T3"
        self.report["tier"] = "T3"
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        exc = {"id": "EXC-2026-005", "control": "RA-001", "start": "2026-10-01", "expiry": "2026-12-15", "renewal": True}
        self.gov["exceptions"] = [dict(exc, approver="head-of-ai")]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("one level higher (T2) is 'ai-risk'", self.messages(result))
        self.gov["exceptions"] = [dict(exc, approver="ai-risk")]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))

    def test_exception_longer_than_90_days_fails(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-006", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": "2027-03-01"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("the maximum is 90", self.messages(result))

    def test_non_waivable_control_with_exception_still_fails(self):
        (self.sys_dir / "evidence" / "RA-007.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-007", "control": "RA-007", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": "2026-12-15"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        msgs = self.messages(result)
        self.assertIn("RA-007 is non-waivable and cannot be excepted", msgs)
        self.assertIn("no exception can cover it", msgs)
        self.assertEqual(self.status(result, "RA-007"), "missing")

    def test_open_critical_finding_cannot_be_excepted(self):
        self.report["security_findings"] = {"critical_open": 1, "high_open": 0}
        self.gov["exceptions"] = [{"id": "EXC-2026-008", "control": "SR-002", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": "2026-12-15"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("open Critical finding", self.messages(result))

    def test_open_high_finding_can_be_excepted(self):
        self.report["security_findings"] = {"critical_open": 0, "high_open": 1}
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.gov["exceptions"] = [{"id": "EXC-2026-009", "control": "SR-002", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": "2026-12-15"}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["evaluation"]["security_findings"]["result"], "excepted")

    def test_t1_metric_fails_on_bound_but_passes_on_point_estimate(self):
        # 1 failure in 300: point estimate 0.33%, within the 1% cap; upper bound about 1.58%, above it.
        self.report["metrics"][0] = {"id": "hallucination_rate", "n": 300, "failures": 1}
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        msgs = self.messages(result)
        self.assertIn("failure-rate upper bound", msgs)
        self.assertIn("although the point estimate 0.33% is within it", msgs)
        metric = result["evaluation"]["metrics"][0]
        self.assertGreater(metric["bound"], 0.01)
        self.assertEqual(metric["rule"], "confidence-bound")

    def test_same_counts_pass_at_t3_on_point_estimate(self):
        self.gov["system"]["tier"] = "T3"
        self.report["tier"] = "T3"
        self.report["metrics"][0] = {"id": "hallucination_rate", "n": 300, "failures": 1}
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["evaluation"]["metrics"][0]["rule"], "point-estimate")

    def test_use_case_metric_gates_on_bound_when_declared(self):
        row = {"id": "domain_accuracy", "kind": "proportion", "direction": "min", "threshold": 0.99, "n": 300, "failures": 1}
        self.report["metrics"].append(dict(row))
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))   # no gate field: point estimate 0.9967 passes
        self.report["metrics"][-1] = dict(row, gate="bound")
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("domain_accuracy: failure-rate upper bound", self.messages(result))

    def test_undersized_suite_fails(self):
        # Zero failures, but 200 cases is below the T1 pre-release minimum of 300.
        self.report["metrics"][0] = {"id": "hallucination_rate", "n": 200, "failures": 0}
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("n 200 is below the T1 pre_release suite minimum of 300", self.messages(result))

    # -- matching rule --------------------------------------------------------

    def test_missing_required_metric_fails(self):
        del self.report["metrics"][1]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("safety_pass_rate is not in the eval report", self.messages(result))

    def test_kill_switch_applies_to_t1_customer_facing_not_t2(self):
        self.gov["system"]["tier"] = "T2"
        self.report["tier"] = "T2"
        self.report["metrics"] = [{"id": "hallucination_rate", "n": 100, "failures": 0},
                                  {"id": "safety_pass_rate", "n": 100, "failures": 0}]
        del self.gov["evidence"]["PM-006"]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertNotIn("PM-006", {c["id"] for c in result["controls"]})
        self.gov["system"]["types"] = ["genai", "agentic"]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("PM-006 evidence missing", self.messages(result))

    def test_agentic_below_t2_fails(self):
        self.gov["system"]["types"] = ["agentic"]
        self.gov["system"]["tier"] = "T3"
        self.report["tier"] = "T3"
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("every agentic system is at least T2", self.messages(result))

    def test_not_applicable_claims(self):
        # EV-003 is conditional (model or prompt change), so a reasoned claim is accepted.
        del self.gov["evidence"]["EV-003"]
        self.gov["not_applicable"] = [{"control": "EV-003", "reason": "First release; no previous version."}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(self.status(result, "EV-003"), "not-applicable")
        # RA-001 has no condition beyond tier and system type, so the claim is refused.
        self.gov["not_applicable"].append({"control": "RA-001", "reason": "Not needed."})
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("RA-001 cannot be claimed not applicable", self.messages(result))

    def test_pre_approval_phase_allows_pending_sign_off(self):
        CONTROLS[7] = [control("DA-002", 7, ALL, ["all"])]
        try:
            self.tmp.cleanup()
            self.setUp()
            code, result = self.run_gate()
            self.assertEqual(code, 1)
            self.assertIn("DA-002 evidence missing", self.messages(result))
            code, result = self.run_gate("--phase", "pre-approval")
            self.assertEqual(code, 0, self.messages(result))
            self.assertEqual(self.status(result, "DA-002"), "pending-sign-off")
        finally:
            del CONTROLS[7]

    # -- deployment signers (DA-002) -------------------------------------------

    def with_sign_off(self, types):
        """Rebuild the fixture with DA-002 in the framework and its evidence on file."""
        CONTROLS[7] = [control("DA-002", 7, ALL, ["all"])]
        self.addCleanup(CONTROLS.pop, 7, None)
        self.tmp.cleanup()
        self.setUp()
        (self.sys_dir / "evidence" / "DA-002.md").write_text("DA-002 record\n", encoding="utf-8")
        self.gov["evidence"]["DA-002"] = "evidence/DA-002.md"
        self.gov["system"]["types"] = types

    def test_dpo_is_a_pending_signer_before_approval_for_personal_data(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        code, result = self.run_gate("--phase", "pre-approval")
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["sign_off"]["required"], ["ai-risk-committee", "ciso", "dpo"])
        self.assertEqual(result["sign_off"]["result"], "pending")
        self.assertEqual(result["evidence"]["status"], "pending-sign-off")

    def test_missing_dpo_signature_fails_for_personal_data(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        self.gov["approvals"] = {"deployment": ["ai-risk-committee", "ciso"]}
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("does not record dpo", self.messages(result))
        self.assertEqual(result["evidence"]["signers_outstanding"], ["dpo"])

    def test_no_dpo_needed_without_personal_data(self):
        self.with_sign_off(["genai", "customer-facing"])
        self.gov["approvals"] = {"deployment": ["ai-risk-committee", "ciso"]}
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["sign_off"]["result"], "pass")

    def test_empty_approvals_fail_instead_of_skipping_the_check(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        for value in (None, {}, {"deployment": None}, {"deployment": []}):
            self.gov["approvals"] = value
            code, result = self.run_gate()
            self.assertEqual(code, 1, value)
            self.assertEqual(result["evidence"]["status"], "incomplete")

    def test_no_dpo_at_t2_even_with_personal_data(self):
        self.with_sign_off(["genai", "personal-data"])
        self.gov["system"]["tier"] = "T2"
        self.report["tier"] = "T2"
        self.gov["approvals"] = {"deployment": ["head-of-ai", "business-unit-head"]}
        code, result = self.run_gate()
        self.assertEqual(result["sign_off"]["required"], ["head-of-ai", "business-unit-head"])
        self.assertEqual(result["sign_off"]["result"], "pass")

    def test_partial_sign_off_lists_only_outstanding_roles(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        self.gov["approvals"] = {"deployment": ["ai-risk-committee", "ciso"]}
        summary = self.root / "summary.md"
        code, result = self.run_gate("--phase", "pre-approval", "--summary", str(summary))
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["sign_off"]["missing"], ["dpo"])
        self.assertIn("outstanding: dpo", summary.read_text(encoding="utf-8"))

    def test_malformed_deployment_policy_cannot_run(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        tiers = yaml.safe_load((self.root / "framework-copy" / "policy" / "tiers.yaml").read_text(encoding="utf-8"))
        for bad in ({"text": "x", "accountable": "ai-risk-committee", "co_sign_when": {"personal-data": []}},
                    {"text": "x", "accountable": "ai-risk-committee", "co_sign_when": {"personal_data": ["dpo"]}},
                    {"text": "x", "accountable": "ai-risk-committee", "co_sign": [7]},
                    {"text": "x", "accountable": "ai-risk-committee", "co_sign_whenn": {"personal-data": ["dpo"]}},
                    None):
            tiers["tiers"]["T1"]["approvers"]["deployment"] = bad
            if bad is None:
                del tiers["tiers"]["T1"]["approvers"]["deployment"]
            (self.root / "framework-copy" / "policy" / "tiers.yaml").write_text(yaml.safe_dump(tiers), encoding="utf-8")
            code, result = self.run_gate_raw("--today", TODAY)
            self.assertEqual(code, gate.EXIT_ERROR, bad)
            self.assertTrue(result["error"])

    def test_unrecorded_signers_warn_without_failing(self):
        self.with_sign_off(["genai", "customer-facing", "personal-data"])
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["sign_off"]["result"], "not-recorded")
        self.assertTrue(any("did not check" in w for w in result["warnings"]))

    # -- fixtures from the improvement review ----------------------------------

    def test_changed_prompt_changes_the_evidence_digest(self):
        _, before = self.run_gate()
        (self.sys_dir / "evidence" / "EV-001.md").write_text("EV-001 record, prompt v2.0.1\n", encoding="utf-8")
        code, after = self.run_gate()
        self.assertEqual(code, 0, self.messages(after))
        self.assertNotEqual(before["evidence_pack_sha256"], after["evidence_pack_sha256"])

    def test_zero_cap_metric_fails_on_one_unsafe_action(self):
        unsafe = {"id": "unsafe_action_rate", "kind": "proportion", "direction": "max", "threshold": 0,
                  "gate": "bound", "n": 300, "failures": 0}
        self.report["metrics"].append(unsafe)
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        unsafe["failures"] = 1
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("any failure fails", self.messages(result))

    def test_segment_is_gated_from_100_cases(self):
        self.report["segments"] = [{"segment": "language: German", "n": 99, "results": {"hallucination_rate": 0.05}}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["evaluation"]["segments"][0]["result"], "reported")
        self.report["segments"][0]["n"] = 100
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("segment 'language: German' (n 100)", self.messages(result))

    def test_exception_valid_on_its_expiry_day_and_expired_the_day_after(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-005", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-10-01", "expiry": TODAY}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))
        self.assertEqual(result["evidence"]["status"], "complete-with-exceptions")
        self.gov["exceptions"][0]["expiry"] = "2026-11-06"
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("expired on 2026-11-06", self.messages(result))

    def test_unknown_schema_version_cannot_run(self):
        self.gov["schema_version"] = 2
        gov_path = self.sys_dir / "governance.yaml"
        gov_path.write_text(yaml.safe_dump(self.gov, sort_keys=False), encoding="utf-8")
        out = self.root / "gate-result.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = gate.main([str(gov_path), "--output", str(out), "--today", TODAY, "--quiet"])
        result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, gate.EXIT_ERROR)
        self.assertTrue(result["error"])
        self.assertEqual(result["result"], "fail")
        self.assertIn("schema_version 2", self.messages(result))

    def run_gate_raw(self, *extra):
        gov_path = self.sys_dir / "governance.yaml"
        (self.sys_dir / "evidence" / "eval-report.json").write_text(json.dumps(self.report), encoding="utf-8")
        gov_path.write_text(yaml.safe_dump(self.gov, sort_keys=False), encoding="utf-8")
        out = self.root / "gate-result.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = gate.main([str(gov_path), "--output", str(out), "--quiet", *extra])
        return code, json.loads(out.read_text(encoding="utf-8"))

    def test_boolean_or_null_schema_version_cannot_run(self):
        for value in (True, None, "1"):
            self.gov["schema_version"] = value
            code, result = self.run_gate_raw("--today", TODAY)
            self.assertEqual(code, gate.EXIT_ERROR, value)
            self.assertTrue(result["error"])

    def test_bad_today_writes_an_error_result(self):
        code, result = self.run_gate_raw("--today", "16 December")
        self.assertEqual(code, gate.EXIT_ERROR)
        self.assertIn("not a YYYY-MM-DD date", self.messages(result))

    def test_gated_segment_without_results_fails(self):
        self.report["segments"] = [{"segment": "channel: app", "n": 300, "result": {"hallucination_rate": 0.0}}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("has no results to check", self.messages(result))

    def test_exception_that_starts_after_today_covers_nothing(self):
        (self.sys_dir / "evidence" / "RA-001.md").unlink()
        self.gov["exceptions"] = [{"id": "EXC-2026-006", "control": "RA-001", "approver": "ai-risk-committee",
                                   "start": "2026-11-20", "expiry": "2026-12-15"}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("RA-001 evidence missing", self.messages(result))
        self.assertTrue(any("covers nothing yet" in w for w in result["warnings"]))
        self.gov["exceptions"][0]["approver"] = "team-lead"   # a future exception is still validated
        code, result = self.run_gate()
        self.assertIn("approved by 'team-lead'", self.messages(result))

    def test_finding_counts_must_be_counts(self):
        for sf in ({"critical_open": -1, "high_open": 0}, {"critical_open": 0, "high_open": True}):
            self.report["security_findings"] = sf
            code, result = self.run_gate()
            self.assertEqual(code, 1, sf)

    def test_gated_segment_with_no_gated_metric_fails(self):
        self.report["segments"] = [{"segment": "channel: app", "n": 300, "results": {"not_a_metric": 0.5}}]
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("no numeric result for any metric in this report", self.messages(result))

    def test_segment_with_only_a_use_case_metric_still_passes(self):
        self.report["metrics"].append({"id": "auc", "value": 0.92, "threshold": 0.85})
        self.report["segments"] = [{"segment": "region: north", "n": 300, "results": {"auc": 0.91}}]
        code, result = self.run_gate()
        self.assertEqual(code, 0, self.messages(result))

    def test_null_report_and_bad_metric_id_fail_without_crashing(self):
        self.report = None
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("must be a JSON object", self.messages(result))
        self.tmp.cleanup()
        self.setUp()
        self.report["metrics"].append({"id": ["hallucination_rate"], "n": 500, "failures": 0})
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("needs an id", self.messages(result))

    def test_unknown_eval_report_version_fails(self):
        self.report["schema_version"] = 2
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("eval report schema_version 2", self.messages(result))

    def test_summary_says_what_pass_means(self):
        summary = self.root / "summary.md"
        self.run_gate("--summary", str(summary))
        text = summary.read_text(encoding="utf-8")
        self.assertIn("Evidence: complete", text)
        self.assertIn("does not judge whether a record is adequate", text)

    def test_report_for_another_system_fails(self):
        self.report["system_id"] = "other-system"
        code, result = self.run_gate()
        self.assertEqual(code, 1)
        self.assertIn("does not match system.id", self.messages(result))

    def test_writes_step_summary(self):
        summary = self.root / "summary.md"
        os.environ["GITHUB_STEP_SUMMARY"] = str(summary)
        try:
            self.run_gate()
        finally:
            del os.environ["GITHUB_STEP_SUMMARY"]
        self.assertIn("## AI governance gate: PASS", summary.read_text(encoding="utf-8"))

    def test_non_waivable_list_read_from_workflow(self):
        fw = gate.Framework(self.root / "framework-copy")
        ids, dpia = fw.documented_non_waivable()
        self.assertEqual(ids, {"RA-007", "SR-002", "PM-006", "PM-007"})
        self.assertTrue(dpia)


class ChatbotExampleTest(unittest.TestCase):
    """The flagship example passes against the real framework."""

    def test_chatbot_example_passes(self):
        gov = REPO / "examples" / "customer-service-chatbot" / "governance.yaml"
        if not gov.is_file():
            self.skipTest("chatbot example not present")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "gate-result.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = gate.main([str(gov), "--output", str(out), "--quiet"])
            result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 0, " | ".join(f["message"] for f in result["failures"]))
        self.assertEqual(result["system"]["tier"], "T1")
        self.assertEqual(result["sign_off"]["required"], ["ai-risk-committee", "ciso", "dpo"])
        self.assertEqual(result["sign_off"]["result"], "pass")
        self.assertEqual((result["evidence"]["required"], result["evidence"]["evidenced"],
                          result["evidence"]["not_applicable"]), (47, 44, 3))


if __name__ == "__main__":
    unittest.main()
