"""Replay the custody scenario and record measured results on Fabric."""

import argparse
import json
import math
import os
import statistics
import subprocess
import time
from pathlib import Path

from network import NETWORK, ROOT, RUNTIME


EXE = ".exe" if os.name == "nt" else ""
FIXTURES = ROOT / "fixtures"
COMPANY = "Org1MSP"
LAB = "Org2MSP"
CHECKS = (
    ("identify-device", "complete"),
    ("write-protection", "not-applicable"),
    ("image-media", "complete"),
    ("verify-hash", "complete"),
)


def invoke(channel, role, command, *args, rejection=None):
    client = ROOT / "bin" / f"custody-{channel}{EXE}"
    if not client.is_file():
        client = ROOT / "bin" / f"custody{EXE}"
    invocation = [str(client), "-network", str(NETWORK), "-channel", channel, "-role", role,
                  command, *(str(arg) for arg in args)]
    attempts = 3 if command in {"read", "history", "status"} else 1
    for attempt in range(attempts):
        result = subprocess.run(invocation, capture_output=True, text=True, timeout=75, check=False)
        transient = "DeadlineExceeded" in result.stderr or "code = Unavailable" in result.stderr
        if result.returncode == 0 or not transient or attempt == attempts - 1:
            break
        time.sleep(1)
    if rejection is not None:
        if result.returncode == 0 or rejection not in result.stderr:
            raise RuntimeError(f"Expected {command} to reject with {rejection}; got {result.stdout}{result.stderr}")
        return True
    if result.returncode:
        raise RuntimeError(f"{role} {command}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def write_manifest(channel, record):
    directory = RUNTIME / "demo-files" / channel
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{record['id']}.json"
    values = json.loads((FIXTURES / "checklist.json").read_text(encoding="utf-8"))
    values.update(evidenceId=record["id"], imageHash=record["imageHash"], signedSteps=record["steps"])
    path.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def run_case(channel, index, after, *, on_progress=None):
    evidence_id = f"EVIDENCE-{index:03d}"
    image = FIXTURES / "evidence.img"
    checklist = FIXTURES / "checklist.json"
    transactions = []
    controls = []
    audit_controls = []

    def step(role, command, *args):
        result = invoke(channel, role, command, evidence_id, *args)
        entry = {"action": command, **result}
        transactions.append(entry)
        if on_progress is not None:
            on_progress("commit", entry)

    def reject(name, role, command, *args, message):
        invoke(channel, role, command, evidence_id, *args, rejection=message)
        controls.append(name)

    if after:
        invoke(channel, "responder", "register", f"FUTURE-{index:03d}", "DEMO-CASE", "DEMO-DEVICE", image,
               "2099-01-01T09:00:00Z", rejection="acquisition time cannot be after")
        audit_controls.append("future acquisition time")
    step("responder", "register", "DEMO-CASE", "DEMO-DEVICE", image, "2026-01-01T09:00:00Z")
    if after:
        checklist = write_manifest(channel, invoke(channel, "responder", "read", evidence_id))
    reject("incomplete checklist", "response-lead", "approve", checklist, message="checklist must be complete")
    reject("wrong sender role", "responder", "propose", message="response-lead role is required")
    for checklist_step, result in CHECKS:
        step("responder", "sign-step", checklist_step, result)
    if after:
        checklist = write_manifest(channel, invoke(channel, "responder", "read", evidence_id))
        document = json.loads(checklist.read_text(encoding="utf-8"))
        different_evidence = document | {"evidenceId": "UNRELATED-EVIDENCE"}
        mismatch = checklist.with_name(f"{evidence_id}-unrelated.json")
        mismatch.write_text(json.dumps(different_evidence), encoding="utf-8")
        invoke(channel, "responder", "finalize", evidence_id, mismatch, rejection="checklist references differ")
        audit_controls.append("unrelated checklist manifest")
        step("responder", "finalize", checklist)
        amended = checklist.with_name(f"{evidence_id}-amended.json")
        amended.write_text(json.dumps(document | {"note": "Different off-chain checklist revision."}),
                           encoding="utf-8")
        invoke(channel, "response-lead", "approve", evidence_id, amended, rejection="reviewed checklist hash differs")
        audit_controls.append("different reviewed checklist digest")
    step("response-lead", "approve", checklist)
    step("response-lead", "propose")
    pending = invoke(channel, "responder", "read", evidence_id)
    if (pending["status"], pending["currentCustodian"], pending["pendingRecipient"]) != ("pending", COMPANY, LAB):
        raise RuntimeError("The recorded custodian changed before acceptance")
    if on_progress is not None:
        on_progress("pending", pending)
    reject("image hash mismatch", "lab-examiner", "accept", FIXTURES / "different.img",
           message="received image hash differs")
    step("lab-examiner", "accept", image)
    if after:
        accepted = transactions[-1]["transactionId"]
        if invoke(channel, "lab-examiner", "status", accepted) != {"transactionId": accepted, "status": "VALID"}:
            raise RuntimeError("The acceptance commit could not be reconciled by transaction ID")
    company_view = invoke(channel, "responder", "read", evidence_id)
    lab_view = invoke(channel, "lab-examiner", "read", evidence_id)
    if company_view != lab_view or (lab_view["status"], lab_view["currentCustodian"]) != ("accepted", LAB):
        raise RuntimeError("The final custody record is inconsistent")
    history = invoke(channel, "lab-examiner", "history", evidence_id)
    history_org1 = invoke(channel, "responder", "history", evidence_id)
    kinds = ["registered", *(["step-signed"] * len(CHECKS))]
    if after:
        kinds.append("checklist-finalized")
    kinds.extend(["checklist-approved", "transfer-proposed", "transfer-accepted"])
    if history != history_org1 or [item["kind"] for item in history] != kinds:
        raise RuntimeError("The custody history is incomplete or differs across organizations")
    if [item["transaction"] for item in history] != [item["transactionId"] for item in transactions]:
        raise RuntimeError("History and commit evidence do not match")
    return {"evidenceId": evidence_id, "controls": controls, "auditControls": audit_controls,
            "reconciled": after, "transactions": transactions,
            "pending": pending, "final": lab_view, "history": history}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--profile", choices=("before", "after"), default="before")
    parser.add_argument("--start", type=int, default=1, help="first evidence number to use")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.runs < 1 or args.start < 1:
        parser.error("runs and start must be positive")
    cases = []
    for index in range(args.start, args.start + args.runs):
        case = run_case(args.channel, index, args.profile == "after")
        cases.append(case)
        print(f"{case['evidenceId']}: committed at block {case['transactions'][-1]['block']}", flush=True)
    timings = sorted(transaction["commitMs"] for case in cases for transaction in case["transactions"]
                     if transaction["action"] != "finalize")
    result = {
        "channel": args.channel,
        "profile": args.profile,
        "summary": {
            "successfulHandoffs": len(cases),
            "handoffsAttempted": args.runs,
            "correctRejections": sum(len(case["controls"]) for case in cases),
            "rejectionChecks": args.runs * 3,
            "completeConsistentHistories": len(cases),
            "additionalAuditRejections": sum(len(case["auditControls"]) for case in cases),
            "commitLookupsVerified": sum(case["reconciled"] for case in cases),
            "totalCommittedTransactions": sum(len(case["transactions"]) for case in cases),
            "timedTransactions": len(timings),
            "medianCommitMs": round(statistics.median(timings), 3),
            "p95CommitMs": timings[math.ceil(0.95 * len(timings))-1],
        },
        "cases": cases,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
