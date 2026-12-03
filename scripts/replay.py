"""Replay the custody scenario and record measured results on Fabric."""

import argparse
import json
import math
import os
import statistics
import subprocess
from pathlib import Path

from network import NETWORK, ROOT


EXE = ".exe" if os.name == "nt" else ""
CLIENT = ROOT / "bin" / f"custody{EXE}"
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
    result = subprocess.run(
        [str(CLIENT), "-network", str(NETWORK), "-channel", channel, "-role", role,
         command, *(str(arg) for arg in args)],
        capture_output=True, text=True, timeout=75, check=False,
    )
    if rejection is not None:
        if result.returncode == 0 or rejection not in result.stderr:
            raise RuntimeError(f"Expected {command} to reject with {rejection}; got {result.stdout}{result.stderr}")
        return True
    if result.returncode:
        raise RuntimeError(f"{role} {command}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def run_case(channel, index):
    evidence_id = f"EVIDENCE-{index:03d}"
    image = FIXTURES / "evidence.img"
    checklist = FIXTURES / "checklist.json"
    transactions = []
    controls = []

    def step(role, command, *args):
        result = invoke(channel, role, command, evidence_id, *args)
        transactions.append({"action": command, **result})

    def reject(name, role, command, *args, message):
        invoke(channel, role, command, evidence_id, *args, rejection=message)
        controls.append(name)

    step("responder", "register", "DEMO-CASE", "DEMO-DEVICE", image, "2026-01-01T09:00:00Z")
    reject("incomplete checklist", "response-lead", "approve", checklist, message="checklist must be complete")
    reject("wrong sender role", "responder", "propose", message="response-lead role is required")
    for checklist_step, result in CHECKS:
        step("responder", "sign-step", checklist_step, result)
    step("response-lead", "approve", checklist)
    step("response-lead", "propose")
    pending = invoke(channel, "responder", "read", evidence_id)
    if (pending["status"], pending["currentCustodian"], pending["pendingRecipient"]) != ("pending", COMPANY, LAB):
        raise RuntimeError("The recorded custodian changed before acceptance")
    reject("image hash mismatch", "lab-examiner", "accept", FIXTURES / "different.img",
           message="received image hash differs")
    step("lab-examiner", "accept", image)
    company_view = invoke(channel, "responder", "read", evidence_id)
    lab_view = invoke(channel, "lab-examiner", "read", evidence_id)
    if company_view != lab_view or (lab_view["status"], lab_view["currentCustodian"]) != ("accepted", LAB):
        raise RuntimeError("The final custody record is inconsistent")
    history = invoke(channel, "lab-examiner", "history", evidence_id)
    history_org1 = invoke(channel, "responder", "history", evidence_id)
    kinds = ["registered", *(["step-signed"] * len(CHECKS)), "checklist-approved",
             "transfer-proposed", "transfer-accepted"]
    if history != history_org1 or [item["kind"] for item in history] != kinds:
        raise RuntimeError("The custody history is incomplete or differs across organizations")
    if [item["transaction"] for item in history] != [item["transactionId"] for item in transactions]:
        raise RuntimeError("History and commit evidence do not match")
    return {"evidenceId": evidence_id, "controls": controls, "transactions": transactions,
            "pending": pending, "final": lab_view, "history": history}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--start", type=int, default=1, help="first evidence number to use")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.runs < 1 or args.start < 1:
        parser.error("runs and start must be positive")
    cases = []
    for index in range(args.start, args.start + args.runs):
        case = run_case(args.channel, index)
        cases.append(case)
        print(f"{case['evidenceId']}: committed at block {case['transactions'][-1]['block']}", flush=True)
    timings = sorted(transaction["commitMs"] for case in cases for transaction in case["transactions"])
    result = {
        "channel": args.channel,
        "summary": {
            "successfulHandoffs": len(cases),
            "handoffsAttempted": args.runs,
            "correctRejections": sum(len(case["controls"]) for case in cases),
            "rejectionChecks": args.runs * 3,
            "completeConsistentHistories": len(cases),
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
