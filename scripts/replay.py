"""Replay the custody scenario on Fabric and record measured results.

The pre-audit profile drives the frozen pre-audit release with its own client. The post-audit
profile drives the remediated release and also exercises every post-audit control: on-chain
manifest validation, separate approval of the same bytes, sealed blind verification, committed
rejection, attribute-based roles, and case-party reads.
"""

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
# Shared controls: the same misuse attempted on both releases, with each release's refusal text.
SHARED = {
    "incomplete checklist": {"pre": "checklist must be complete", "post": "finalized for separate review"},
    "wrong sender role": {"pre": "response-lead role is required", "post": "response-lead role is required"},
    "image hash mismatch": {"pre": "received image hash differs", "post": "received image hash differs"},
}


def client_for(channel):
    client = ROOT / "bin" / f"custody-{channel}{EXE}"
    if not client.is_file():
        raise FileNotFoundError(f"{client} is missing; deploy the channel first")
    return client


def invoke(channel, role, command, *args, rejection=None, client=None, flags=()):
    """Run one client command. With rejection set, require a refusal containing that text."""
    invocation = [str(client or client_for(channel)), "-network", str(NETWORK), "-channel", channel,
                  "-role", role, *flags, command, *(str(arg) for arg in args)]
    attempts = 3 if command in {"read", "history", "status", "manifest"} else 1
    for attempt in range(attempts):
        result = subprocess.run(invocation, capture_output=True, text=True, timeout=120, check=False)
        transient = "DeadlineExceeded" in result.stderr or "code = Unavailable" in result.stderr
        if result.returncode == 0 or not transient or attempt == attempts - 1:
            break
        time.sleep(1)
    if rejection is not None:
        if result.returncode == 0 or rejection not in result.stderr:
            raise RuntimeError(f"Expected {command} to reject with {rejection!r}; got {result.stdout}{result.stderr}")
        return result.stderr.strip()
    if result.returncode:
        raise RuntimeError(f"{role} {command}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def demo_files(channel):
    directory = RUNTIME / "demo-files" / channel
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def run_case(channel, index, after, *, on_progress=None):
    """Replay one handoff. `after` selects the post-audit profile."""
    profile = "post" if after else "pre"
    evidence_id = f"EVIDENCE-{index:03d}"
    image = FIXTURES / "evidence.img"
    tampered = FIXTURES / "different.img"
    notes = FIXTURES / "checklist.json"
    files = demo_files(channel)
    seal = files / f"{evidence_id}.seal.json"
    transactions, controls, audit_controls = [], [], []

    def step(role, command, *args, comparable=True):
        result = invoke(channel, role, command, evidence_id, *args)
        entry = {"action": command, **result}
        if not comparable:
            entry["comparable"] = False
        transactions.append(entry)
        if on_progress is not None:
            on_progress("commit", entry)
        return entry

    def shared(name, role, command, *args):
        invoke(channel, role, command, evidence_id, *args, rejection=SHARED[name][profile])
        controls.append(name)

    def audit(name, role, command, *args, message, evidence=None):
        invoke(channel, role, command, evidence or evidence_id, *args, rejection=message)
        audit_controls.append(name)

    def read(role="responder"):
        return invoke(channel, role, "read", evidence_id)

    if not after:
        step("responder", "register", "DEMO-CASE", "DEMO-DEVICE", image, "2026-01-01T09:00:00Z")
        shared("incomplete checklist", "response-lead", "approve", notes)
        shared("wrong sender role", "responder", "propose")
        for checklist_step, result in CHECKS:
            step("responder", "sign-step", checklist_step, result)
        step("response-lead", "approve", notes)
    else:
        future = files / f"FUTURE-{index:03d}.seal.json"
        audit("future acquisition time", "responder", "register", "DEMO-CASE", "DEMO-DEVICE", image,
              "2099-01-01T09:00:00Z", future, message="acquisition time cannot be after", evidence=f"FUTURE-{index:03d}")
        audit("identity without a custody role", "unassigned", "register", "DEMO-CASE", "DEMO-DEVICE", image,
              "2026-01-01T09:00:00Z", files / f"UNASSIGNED-{index:03d}.seal.json",
              message="has no custody.role attribute", evidence=f"UNASSIGNED-{index:03d}")
        audit("company role issued by the laboratory CA", "lab-impostor", "register", "DEMO-CASE", "DEMO-DEVICE",
              image, "2026-01-01T09:00:00Z", files / f"IMPOSTOR-{index:03d}.seal.json",
              message="cannot be held by an identity from Org2MSP", evidence=f"IMPOSTOR-{index:03d}")
        step("responder", "register", "DEMO-CASE", "DEMO-DEVICE", image, "2026-01-01T09:00:00Z", seal)
        audit("read by a non-party organization", "lab-examiner", "read", message="Org2MSP is not a party")
        shared("incomplete checklist", "response-lead", "approve", notes)
        shared("wrong sender role", "responder", "propose")
        for checklist_step, result in CHECKS:
            step("responder", "sign-step", checklist_step, result)
        manifest = files / f"{evidence_id}.manifest.json"
        invoke(channel, "responder", "manifest", evidence_id, notes, manifest)
        document = json.loads(manifest.read_text(encoding="utf-8"))
        unrelated = files / f"{evidence_id}-unrelated.json"
        unrelated.write_text(json.dumps(document | {"evidenceId": "UNRELATED-EVIDENCE"}), encoding="utf-8")
        audit("unrelated checklist manifest", "responder", "finalize", unrelated, message="checklist references differ")
        extra = files / f"{evidence_id}-extra-field.json"
        extra.write_text(json.dumps(document | {"note": "Unreviewed field."}), encoding="utf-8")
        audit("manifest with an unknown field", "responder", "finalize", extra, message="unknown field")
        step("responder", "finalize", manifest)
        amended = files / f"{evidence_id}-amended.json"
        revised = json.loads(json.dumps(document))
        revised["procedureNotes"]["image-media"] = "A different off-chain checklist revision."
        amended.write_text(json.dumps(revised, indent=2), encoding="utf-8")
        audit("different reviewed checklist", "response-lead", "approve", amended,
              message="reviewed checklist hash differs")
        step("response-lead", "approve", manifest)

    step("response-lead", "propose")
    pending = read()
    if (pending["status"], pending["currentCustodian"], pending["pendingRecipient"]) != ("pending", COMPANY, LAB):
        raise RuntimeError("The recorded custodian changed before acceptance")
    if on_progress is not None:
        on_progress("pending", pending)

    if not after:
        shared("image hash mismatch", "lab-examiner", "accept", tampered)
        step("lab-examiner", "accept", image)
    else:
        if pending["imageHash"] or pending["seal"]:
            raise RuntimeError("The image digest is readable before the laboratory verified the copy")
        shared("image hash mismatch", "lab-examiner", "accept", tampered, seal)
        wrong_seal = files / f"{evidence_id}-wrong.seal.json"
        wrong_seal.write_text(json.dumps({"evidenceId": evidence_id, "seal": "0" * 64}), encoding="utf-8")
        audit("acceptance without the delivered seal", "lab-examiner", "accept", image, wrong_seal,
              message="seal does not belong")
        step("lab-examiner", "reject", tampered, seal, "hash-mismatch", comparable=False)
        returned = read("lab-examiner")
        if (returned["status"], returned["currentCustodian"], returned["pendingRecipient"]) != ("rejected", COMPANY, ""):
            raise RuntimeError("The rejected transfer did not leave custody with the company")
        audit("acceptance after a committed rejection", "lab-examiner", "accept", image, seal,
              message="no pending transfer")
        step("response-lead", "propose", comparable=False)
        audit("contradictory hash-mismatch rejection", "lab-examiner", "reject", image, seal, "hash-mismatch",
              message="received hash matches the registered hash")
        step("lab-examiner", "accept", image, seal)
        accepted = transactions[-1]["transactionId"]
        if invoke(channel, "lab-examiner", "status", accepted) != {"transactionId": accepted, "status": "VALID"}:
            raise RuntimeError("The acceptance commit could not be reconciled by transaction ID")

    company_view = read()
    lab_view = read("lab-examiner")
    if company_view != lab_view or (lab_view["status"], lab_view["currentCustodian"]) != ("accepted", LAB):
        raise RuntimeError("The final custody record is inconsistent")
    history = invoke(channel, "lab-examiner", "history", evidence_id)
    history_org1 = invoke(channel, "responder", "history", evidence_id)
    kinds = ["registered", *(["step-signed"] * len(CHECKS))]
    if after:
        kinds.append("checklist-finalized")
    kinds.extend(["checklist-approved", "transfer-proposed"])
    if after:
        kinds.extend(["transfer-rejected", "transfer-proposed"])
    kinds.append("transfer-accepted")
    if history != history_org1 or [item["kind"] for item in history] != kinds:
        raise RuntimeError("The custody history is incomplete or differs across organizations")
    if [item["transaction"] for item in history] != [item["transactionId"] for item in transactions]:
        raise RuntimeError("History and commit evidence do not match")
    return {"evidenceId": evidence_id, "controls": controls, "auditControls": audit_controls,
            "reconciled": after, "transactions": transactions,
            "pending": pending, "final": lab_view, "history": history}


def percentile(sorted_values, fraction):
    return sorted_values[math.ceil(fraction * len(sorted_values)) - 1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--profile", choices=("pre", "post"), required=True)
    parser.add_argument("--start", type=int, default=1, help="first evidence number to use")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.runs < 1 or args.start < 1:
        parser.error("runs and start must be positive")
    cases = []
    for index in range(args.start, args.start + args.runs):
        case = run_case(args.channel, index, args.profile == "post")
        cases.append(case)
        print(f"{case['evidenceId']}: committed at block {case['transactions'][-1]['block']}", flush=True)
    comparable = [transaction for case in cases for transaction in case["transactions"]
                  if transaction["action"] != "finalize" and transaction.get("comparable", True)]
    timings = sorted(transaction["commitMs"] for transaction in comparable)
    summary = {
        "successfulHandoffs": len(cases),
        "handoffsAttempted": args.runs,
        "correctRejections": sum(len(case["controls"]) for case in cases),
        "rejectionChecks": args.runs * len(SHARED),
        "completeConsistentHistories": len(cases),
        "additionalAuditRejections": sum(len(case["auditControls"]) for case in cases),
        "committedRejections": sum(t["action"] == "reject" for case in cases for t in case["transactions"]),
        "commitLookupsVerified": sum(case["reconciled"] for case in cases),
        "totalCommittedTransactions": sum(len(case["transactions"]) for case in cases),
        "timedTransactions": len(timings),
        "medianCommitMs": round(statistics.median(timings), 3),
        "p95CommitMs": percentile(timings, 0.95),
        "transactionsPerBlock": round(sum(len(c["transactions"]) for c in cases)
                                      / len({t["block"] for c in cases for t in c["transactions"]}), 2),
    }
    if args.profile == "post":
        for phase in ("endorseMs", "orderMs", "commitWaitMs"):
            summary[f"median{phase[0].upper()}{phase[1:]}"] = round(statistics.median(t[phase] for t in comparable), 3)
    result = {"channel": args.channel, "profile": args.profile, "summary": summary, "cases": cases}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
