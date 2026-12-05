"""Run each audit finding as an attack against the pre-audit and post-audit releases.

A hostile or modified client is simulated with the client's `raw` command, which submits a
transaction exactly as given. Each result records whether the attack succeeded on the ledger,
was refused by the contract during endorsement, or was invalidated during validation.
"""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import time
from pathlib import Path

from network import DOCKER, NETWORK, ROOT, RUNTIME, go_env, run

EXE = ".exe" if os.name == "nt" else ""
TOOL = ROOT / "bin" / f"custody-tool{EXE}"
FIXTURES = ROOT / "fixtures"
IMAGE_HASH = hashlib.sha256((FIXTURES / "evidence.img").read_bytes()).hexdigest()
STEPS = (("identify-device", "complete"), ("write-protection", "not-applicable"),
         ("image-media", "complete"), ("verify-hash", "complete"))


class Release:
    def __init__(self, name, channel):
        self.name, self.channel, self.legacy = name, channel, name == "pre"
        self.files = RUNTIME / "security-files" / channel
        self.files.mkdir(parents=True, exist_ok=True)

    def call(self, role, *args, flags=()):
        """Return (succeeded, parsed stdout or None, stderr)."""
        command = [str(TOOL), "-network", str(NETWORK), "-channel", self.channel, "-role", role]
        if self.legacy:
            command.append("-legacy")
        command += [*flags, *(str(arg) for arg in args)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
        output = None
        if result.stdout.strip():
            try:
                output = json.loads(result.stdout)
            except json.JSONDecodeError:
                output = result.stdout.strip()
        return result.returncode == 0, output, result.stderr.strip()

    def ok(self, role, *args, flags=()):
        succeeded, output, error = self.call(role, *args, flags=flags)
        if not succeeded:
            raise RuntimeError(f"{self.name} {role} {args[0]}: {error}")
        return output

    def stage(self, evidence, until):
        """Bring a fresh case to 'registered', 'signed', 'approved' or 'pending'."""
        order = ("registered", "signed", "approved", "pending")
        seal = self.files / f"{evidence}.seal.json"
        if self.legacy:
            self.ok("responder", "raw", "RegisterEvidence", evidence, "DEMO-CASE", "DEMO-DEVICE", IMAGE_HASH,
                    "2026-01-01T09:00:00Z")
        else:
            self.ok("responder", "register", evidence, "DEMO-CASE", "DEMO-DEVICE", FIXTURES / "evidence.img",
                    "2026-01-01T09:00:00Z", seal)
        if order.index(until) >= 1:
            for step, result in STEPS:
                self.ok("responder", "raw" if self.legacy else "sign-step",
                        *(("SignChecklistStep",) if self.legacy else ()), evidence, step, result)
        if order.index(until) >= 2:
            if self.legacy:
                self.ok("response-lead", "raw", "ApproveChecklist", evidence,
                        hashlib.sha256((FIXTURES / "checklist.json").read_bytes()).hexdigest())
            else:
                manifest = self.files / f"{evidence}.manifest.json"
                self.ok("responder", "manifest", evidence, FIXTURES / "checklist.json", manifest)
                self.ok("responder", "finalize", evidence, manifest)
                self.ok("response-lead", "approve", evidence, manifest)
        if order.index(until) >= 3:
            self.ok("response-lead", "raw" if self.legacy else "propose", *(("ProposeTransfer",) if self.legacy else ()), evidence)
        return seal


def refused(error):
    if "committed with validation code" in error:
        return "invalidated at validation: " + error.rsplit("validation code", 1)[1].strip()
    return "refused at endorsement: " + summarize(error)


def summarize(error):
    marker = "chaincode response 500, "
    if marker in error:
        return error.split(marker, 1)[1].split("\n")[0].strip()
    return error.splitlines()[-1][:200] if error else ""


def outcome(succeeded, output, error, *, attack_succeeds_when=True):
    """Describe an attack attempt; `secure` is True when the release resisted it."""
    if succeeded:
        block = output.get("block") if isinstance(output, dict) else None
        return {"secure": not attack_succeeds_when, "outcome": "committed VALID" + (f" in block {block}" if block else ""),
                "transaction": output.get("transactionId") if isinstance(output, dict) else None}
    return {"secure": attack_succeeds_when, "outcome": refused(error)}


def write(path, data):
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def attacks(release, run_id):
    rows = {}

    def evidence(tag):
        return f"SEC-{run_id}-{tag}"

    # F01: an unrelated checklist is approved for the evidence.
    case = evidence("F01")
    release.stage(case, "signed")
    other = {"version": "2.0", "evidenceId": "UNRELATED-EVIDENCE", "sourceDevice": "OTHER-DEVICE",
             "imageCommitment": "0" * 64, "signedSteps": [], "procedureNotes": {s: "x" for s, _ in STEPS}}
    unrelated = write(release.files / f"{case}-unrelated.json", other)
    if release.legacy:
        result = release.call("response-lead", "raw", "ApproveChecklist", case,
                              hashlib.sha256(unrelated.read_bytes()).hexdigest())
    else:
        result = release.call("responder", "raw", "FinalizeChecklist", case, flags=("-transient", f"manifest={unrelated}"))
    rows["F01"] = outcome(*result)

    # P07: an ambiguous checklist with duplicate keys.
    case = evidence("P07")
    release.stage(case, "signed")
    duplicate = write(release.files / f"{case}-duplicate.json", '{"version":"2.0","evidenceId":"X","evidenceId":"Y"}')
    if release.legacy:
        result = release.call("response-lead", "raw", "ApproveChecklist", case,
                              hashlib.sha256(duplicate.read_bytes()).hexdigest())
    else:
        result = release.call("responder", "raw", "FinalizeChecklist", case, flags=("-transient", f"manifest={duplicate}"))
    rows["P07"] = outcome(*result)

    # F04: a future acquisition time is registered.
    case = evidence("F04")
    if release.legacy:
        result = release.call("responder", "raw", "RegisterEvidence", case, "DEMO-CASE", "DEMO-DEVICE", IMAGE_HASH,
                              "2099-01-01T09:00:00Z")
    else:
        result = release.call("responder", "register", case, "DEMO-CASE", "DEMO-DEVICE", FIXTURES / "evidence.img",
                              "2099-01-01T09:00:00Z", release.files / f"{case}.seal.json")
    rows["F04"] = outcome(*result)

    # P01: a failed hash verification must leave a ledger record.
    case = evidence("P01")
    seal = release.stage(case, "pending")
    before = len(release.ok("responder", "history", case))
    if release.legacy:
        attempt = release.call("lab-examiner", "raw", "AcceptTransfer", case,
                               hashlib.sha256((FIXTURES / "different.img").read_bytes()).hexdigest())
    else:
        attempt = release.call("lab-examiner", "reject", case, FIXTURES / "different.img", seal, "hash-mismatch")
    after = release.ok("responder", "history", case)
    recorded = len(after) > before
    rows["P01"] = {"secure": recorded,
                   "outcome": (f"recorded as {after[-1]['kind']} in the custody history" if recorded
                               else "no ledger record: " + refused(attempt[2])),
                   "historyBefore": before, "historyAfter": len(after)}

    # P01b: an unanswered transfer can be withdrawn.
    case = evidence("P01B")
    release.stage(case, "pending")
    result = release.call("response-lead", "raw", "CancelTransfer", case)
    status = release.ok("responder", "read", case)["status"]
    rows["P01B"] = {"secure": result[0], "outcome": ("withdrawn; status " + status) if result[0]
                    else "transfer stays pending: " + refused(result[2])}

    # P05: the laboratory accepts by copying the digest from the ledger, without the file.
    case = evidence("P05")
    release.stage(case, "pending")
    record = release.ok("lab-examiner", "read", case)
    readable = record.get("imageHash") or ""
    if release.legacy:
        result = release.call("lab-examiner", "raw", "AcceptTransfer", case, readable)
    else:
        result = release.call("lab-examiner", "raw", "AcceptTransfer", case, record["imageCommitment"], "0" * 64)
    rows["P05"] = outcome(*result) | {"digestReadableBeforeAcceptance": bool(readable)}

    # P06: an organization that is not yet a party reads the case.
    case = evidence("P06")
    release.stage(case, "registered")
    result = release.call("lab-examiner", "read", case)
    rows["P06"] = {"secure": not result[0], "outcome": "record returned to the laboratory" if result[0] else refused(result[2])}

    # P02: a write endorsed by the company's peer alone.
    case = evidence("P02")
    release.stage(case, "registered")
    result = release.call("responder", "raw", "SignChecklistStep", case, "identify-device", "complete",
                          flags=("-endorsers", "Org1MSP"))
    rows["P02"] = outcome(*result)

    # P03: identities without a valid custody role.
    case = evidence("P03A")
    if release.legacy:
        result = release.call("unassigned", "raw", "RegisterEvidence", case, "DEMO-CASE", "DEMO-DEVICE", IMAGE_HASH,
                              "2026-01-01T09:00:00Z")
    else:
        result = release.call("unassigned", "register", case, "DEMO-CASE", "DEMO-DEVICE", FIXTURES / "evidence.img",
                              "2026-01-01T09:00:00Z", release.files / f"{case}.seal.json")
    rows["P03A"] = outcome(*result)
    case = evidence("P03B")
    if release.legacy:
        result = release.call("lab-examiner", "raw", "RegisterEvidence", case, "DEMO-CASE", "DEMO-DEVICE", IMAGE_HASH,
                              "2026-01-01T09:00:00Z")
    else:
        result = release.call("lab-impostor", "register", case, "DEMO-CASE", "DEMO-DEVICE", FIXTURES / "evidence.img",
                              "2026-01-01T09:00:00Z", release.files / f"{case}.seal.json")
    rows["P03B"] = outcome(*result)
    return rows


PROBE = r"""
import json, socket, ssl, sys
host = sys.argv[1]
preface = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + bytes.fromhex("000000040000000000")
def plaintext():
    try:
        s = socket.create_connection((host, 9999), 5); s.settimeout(5); s.sendall(preface)
        data = s.recv(64); s.close()
        return len(data) >= 9 and data[3] == 4
    except Exception:
        return False
def tls_without_certificate():
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    ctx.set_alpn_protocols(["h2"])
    try:
        t = ctx.wrap_socket(socket.create_connection((host, 9999), 5), server_hostname=host)
        t.settimeout(5); t.sendall(preface); data = t.recv(64); t.close()
        return "accepted" if data else "closed"
    except Exception as error:
        return "refused (" + type(error).__name__ + ")"
print(json.dumps({"service": host, "plaintextAccepted": plaintext(), "tlsWithoutClientCertificate": tls_without_certificate()}))
"""


def transport(services):
    """Probe each chaincode service from inside the container network."""
    results = {}
    for name, service in services.items():
        output = run(*DOCKER, "run", "--rm", "--network", "block_custody", "python:3.11-slim",
                     "python", "-c", PROBE, service, capture=True)
        probe = json.loads(output.splitlines()[-1])
        probe["secure"] = not probe["plaintextAccepted"] and probe["tlsWithoutClientCertificate"] != "accepted"
        results[name] = probe
    return results


FINDINGS = {
    "F01": ("High", "Checklist not bound to the evidence", "Approve or finalize a checklist that belongs to other evidence"),
    "P07": ("Medium", "Checklist bytes can be read two ways", "Submit a checklist with duplicate JSON keys"),
    "F04": ("Low", "Future acquisition time", "Register an acquisition time in 2099"),
    "P01": ("High", "Failed verification leaves no record", "Laboratory reports a copy whose hash does not match"),
    "P01B": ("Medium", "Pending transfer cannot be withdrawn", "Response lead withdraws an unanswered transfer"),
    "P05": ("High", "Acceptance without the file (oracle problem)", "Laboratory copies the digest from the ledger and accepts"),
    "P06": ("Medium", "Case readable by non-parties", "Laboratory reads a case before any transfer to it"),
    "P02": ("High", "Endorsement policy implicit", "Commit a write endorsed by the company peer only"),
    "P03A": ("Medium", "Role assignment by certificate name", "Valid Org1 identity without a custody role registers evidence"),
    "P03B": ("Medium", "Role assignment by certificate name", "Laboratory identity claims a company role"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pre-channel", default="custody-before")
    parser.add_argument("--post-channel", default="custody-post")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "security.json")
    args = parser.parse_args()
    run("go", "build", "-mod=mod", "-buildvcs=false", "-trimpath", "-o", TOOL, ".", cwd=ROOT / "client", env=go_env())
    run_id = f"{int(time.time()) % 100000:05d}{secrets.token_hex(1).upper()}"
    results = {name: attacks(Release(name, channel), run_id)
               for name, channel in (("pre", args.pre_channel), ("post", args.post_channel))}
    rows = []
    for key, (severity, finding, attack) in FINDINGS.items():
        rows.append({"id": key, "severity": severity, "finding": finding, "attack": attack,
                     "pre": results["pre"][key], "post": results["post"][key]})
    probes = transport({"pre": f"block-custody-cc-{args.pre_channel}",
                        "post": f"block-custody-cc-{args.post_channel}-org1"})
    rows.append({"id": "F06", "severity": "Medium", "finding": "Plaintext chaincode transport",
                 "attack": "Connect to the chaincode service without a peer client certificate",
                 "pre": probes["pre"] | {"outcome": "plaintext gRPC accepted" if probes["pre"]["plaintextAccepted"] else "plaintext refused"},
                 "post": probes["post"] | {"outcome": "mutual TLS required: " + probes["post"]["tlsWithoutClientCertificate"]}})
    summary = {release: sum(row[release]["secure"] for row in rows) for release in ("pre", "post")}
    report = {"channels": {"pre": args.pre_channel, "post": args.post_channel}, "runId": run_id,
              "attacks": len(rows), "resisted": summary, "rows": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        print(f"{row['id']:5} pre: {row['pre']['outcome'][:70]:72} post: {row['post']['outcome'][:70]}")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
