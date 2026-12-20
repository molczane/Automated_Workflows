"""Append scientific assessments without rewriting execution history."""
import json

from . import database as db
from .audit import finish_operation, start_operation, workflow_record
from .common import canonical, now
from .planning import load_manifest
from .runner import result_evidence

POLICY_VERSION = "coverage-range-v1"
DEFAULT_POLICY = {
    "minimum_valid_fraction": 0.5,
    "outside_nominal_fraction_review": 0.02,
    "require_cloud_screening": True,
}


def policy_for(values):
    if not isinstance(values, dict) or set(values) - set(DEFAULT_POLICY):
        raise ValueError("QC settings must use known policy fields")
    policy = {**DEFAULT_POLICY, **values}
    for field in ("minimum_valid_fraction", "outside_nominal_fraction_review"):
        value = policy[field]
        if type(value) not in (float, int) or not 0 <= value <= 1:
            raise ValueError(f"{field} must be between zero and one")
        policy[field] = float(value)
    if type(policy["require_cloud_screening"]) is not bool:
        raise ValueError("require_cloud_screening must be true or false")
    return policy


def evaluate(metrics, minimum, outside_nominal_fraction_review=0.02, require_cloud_screening=True):
    if metrics["valid_pixels"] == 0:
        return "rejected", "No usable observations in the AOI"
    if metrics["valid_fraction"] < minimum:
        return "rejected", "Usable observation fraction below this assessment policy"
    if require_cloud_screening and not metrics["cloud_screened"]:
        return "review", "Cloud screening was disabled for this diagnostic product"
    if metrics["outside_nominal_range"] / metrics["valid_pixels"] > outside_nominal_fraction_review:
        return "review", f"Out-of-range fraction exceeds the review threshold of {outside_nominal_fraction_review:g}"
    return "accepted", "Meets the recorded automatic coverage and range checks; visual/scientific interpretation still required"


def assess(manifest_path, minimum=None):
    manifest = load_manifest(manifest_path)
    results = []
    with db.writer_lock(manifest["runtime"]["database"]), db.connect(manifest["runtime"]["database"]) as c:
        db.ensure_workflow_schema(c)
        workflow = workflow_record(c, manifest)
        base = json.loads(workflow["resolved_config_json"])["qc"] if workflow else DEFAULT_POLICY
        overrides = {} if minimum is None else {"minimum_valid_fraction": minimum}
        policy = policy_for({**base, **overrides})
        operation_id = start_operation(c, manifest, "assess", {
            "policy_version": POLICY_VERSION, "policy": policy, "overrides": overrides,
        })
        with c:
            for member in manifest["frozen"]["members"]:
                evidence, _ = result_evidence(c, member)
                if evidence is None:
                    results.append({"member_id": member["member_id"], "assessment": "unavailable",
                                    "reason": "No verified completed product"})
                    continue
                metrics = evidence["receipt"]["metrics"]
                outcome, reason = evaluate(metrics, policy["minimum_valid_fraction"],
                                           policy["outside_nominal_fraction_review"], policy["require_cloud_screening"])
                cursor = c.execute(
                    """INSERT INTO scientific_qc_assessments
                    (request_id,attempt_id,assessed_at,policy_version,policy_json,outcome,reason,metrics_json)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (member["request_id"], evidence["attempt_id"], now(), POLICY_VERSION, canonical(policy),
                     outcome, reason, canonical(metrics)),
                )
                results.append({"member_id": member["member_id"], "attempt_id": evidence["attempt_id"],
                                "assessment_id": cursor.lastrowid, "outcome": outcome, "reason": reason})
            finish_operation(c, operation_id, {"assessments": results})
    return {"operation_id": operation_id, "policy": policy, "assessments": results, "processing_attempts_started": 0}
