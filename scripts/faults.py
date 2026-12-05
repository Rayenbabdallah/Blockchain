"""Stop network components and record whether each release can still commit custody events.

Pre-audit: one Raft ordering node. Post-audit: four SmartBFT nodes (tolerates f = 1). Both
releases require the company and laboratory peers to endorse, so neither organization can
write custody records alone.
"""

import argparse
import hashlib
import json
import secrets
import subprocess
import time
from pathlib import Path

from network import DOCKER, NETWORK, ROOT, go_env, run
from security import TOOL

IMAGE = ROOT / "fixtures" / "evidence.img"
IMAGE_HASH = hashlib.sha256(IMAGE.read_bytes()).hexdigest()
SEALS = ROOT / ".fabric" / "fault-files"


def container(name):
    return f"block-custody-{name}"


def stop(*names):
    run(*DOCKER, "stop", "-t", "5", *(container(name) for name in names))


def start(*names):
    run(*DOCKER, "start", *(container(name) for name in names))


class Writer:
    def __init__(self, release, channel):
        self.release, self.channel, self.count = release, channel, 0
        self.tag = secrets.token_hex(2).upper()

    def write(self):
        """Register one fresh case; return (committed, seconds, detail)."""
        self.count += 1
        evidence = f"FAULT-{self.release.upper()}-{self.tag}-{self.count:03d}"
        base = [str(TOOL), "-network", str(NETWORK), "-channel", self.channel, "-role", "responder"]
        if self.release == "pre":
            command = base + ["-legacy", "raw", "RegisterEvidence", evidence, "DEMO-CASE", "DEMO-DEVICE",
                              IMAGE_HASH, "2026-01-01T09:00:00Z"]
        else:
            SEALS.mkdir(parents=True, exist_ok=True)
            command = base + ["register", evidence, "DEMO-CASE", "DEMO-DEVICE", str(IMAGE),
                              "2026-01-01T09:00:00Z", str(SEALS / f"{evidence}.seal.json")]
        began = time.monotonic()
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=150, check=False)
            ok, detail = result.returncode == 0, (result.stdout if result.returncode == 0 else result.stderr).strip()
        except subprocess.TimeoutExpired:
            ok, detail = False, "client timed out"
        seconds = round(time.monotonic() - began, 2)
        return ok, seconds, detail.splitlines()[-1][:240] if detail else ""

    def read(self):
        command = [str(TOOL), "-network", str(NETWORK), "-channel", self.channel, "-role", "responder"]
        if self.release == "pre":
            command.append("-legacy")
        evidence = f"FAULT-{self.release.upper()}-{self.tag}-001"
        result = subprocess.run(command + ["read", evidence], capture_output=True, text=True, timeout=60, check=False)
        return result.returncode == 0

    def until_committed(self, limit=240):
        """Retry writes until one commits; return seconds from the first attempt."""
        began = time.monotonic()
        attempts = 0
        while time.monotonic() - began < limit:
            attempts += 1
            ok, _, detail = self.write()
            if ok:
                return {"recovered": True, "seconds": round(time.monotonic() - began, 1), "attempts": attempts}
            time.sleep(3)
        return {"recovered": False, "seconds": limit, "attempts": attempts, "lastError": detail}


def attempt(writer):
    ok, seconds, detail = writer.write()
    return {"committed": ok, "seconds": seconds, "detail": detail}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pre-channel", default="custody-before")
    parser.add_argument("--post-channel", default="custody-post")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "faults.json")
    args = parser.parse_args()
    run("go", "build", "-mod=mod", "-buildvcs=false", "-trimpath", "-o", TOOL, ".", cwd=ROOT / "client", env=go_env())
    writers = {"pre": Writer("pre", args.pre_channel), "post": Writer("post", args.post_channel)}
    scenarios = []

    def record(name, expectation, results):
        scenarios.append({"scenario": name, "expectation": expectation, **results})
        print(name, json.dumps(results)[:400], flush=True)

    record("All components running", "both releases commit",
           {release: attempt(writer) for release, writer in writers.items()})

    stop("peer0.org2.example.com")
    try:
        record("Laboratory peer stopped",
               "no release commits with one organization's endorsement; the company can still read",
               {release: attempt(writer) | {"companyReadSucceeded": writer.read()} for release, writer in writers.items()})
    finally:
        start("peer0.org2.example.com")
    record("Laboratory peer restarted", "writes resume",
           {release: writer.until_committed() for release, writer in writers.items()})

    stop("orderer4.example.com")
    try:
        record("One SmartBFT follower stopped (orderer4)", "post-audit keeps committing with 3 of 4 nodes",
               {"post": attempt(writers["post"]), "pre": attempt(writers["pre"])})
        stop("orderer3.example.com")
        try:
            record("Two SmartBFT nodes stopped (orderer3, orderer4)",
                   "post-audit halts without a 3-node quorum instead of committing unsafely",
                   {"post": attempt(writers["post"])})
        finally:
            start("orderer3.example.com")
    finally:
        start("orderer4.example.com")
    record("SmartBFT nodes restarted", "post-audit resumes", {"post": writers["post"].until_committed()})

    stop("orderer.example.com")
    try:
        record("First ordering node stopped (pre-audit's only Raft node; one of four SmartBFT nodes)",
               "pre-audit halts; post-audit keeps ordering with the other three",
               {"pre": attempt(writers["pre"]), "post": writers["post"].until_committed()})
    finally:
        start("orderer.example.com")
    record("First ordering node restarted", "pre-audit resumes",
           {"pre": writers["pre"].until_committed(), "post": attempt(writers["post"])})

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"channels": {"pre": args.pre_channel, "post": args.post_channel},
                                       "scenarios": scenarios}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
