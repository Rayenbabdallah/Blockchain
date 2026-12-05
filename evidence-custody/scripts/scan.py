"""Automated scan of both contract releases: go vet, unit tests with coverage, the race detector,
and a pattern scan for chaincode hazards.

The pattern rules play the role of a static analyser. Like any scanner, they flag code shapes
and cannot judge the custody rules, so every hit gets a reviewer verdict in the report.
"""

import argparse
import io
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

from network import ROOT, git_top, go_env

RULES = (
    ("ND1", "Wall-clock time in chaincode", r"\btime\.Now\(", "Endorsers disagree; use the proposal timestamp"),
    ("ND2", "Random numbers in chaincode", r"\bmath/rand\b|\brand\.(Int|Read|Float)", "Endorsers disagree"),
    ("ND3", "Goroutine in a transaction", r"^\s*go\s+\w", "Unordered writes"),
    ("ND4", "Range over a map", r"for\s+\w+(,\s*\w+)?\s*:=\s*range\s+\w*(map|Map|Notes|notes)\b", "Order varies between peers if it feeds a write"),
    ("ND5", "Network or file access in a transaction", r"\bhttp\.(Get|Post)|\bos\.(Open|ReadFile)\(", "External state differs between peers"),
    ("ID1", "Authorization by certificate common name", r"Subject\.CommonName", "Any CA-issued name grants the role"),
    ("ID2", "No enrollment attribute check", None, "Role is not bound to the issuing CA"),
    ("EP1", "No key-level endorsement policy", None, "A key relies only on the chaincode-level policy"),
    ("RD1", "Unchecked reads of case data", None, "Any channel member reads every case"),
    ("JS1", "Lenient JSON decoding", r"json\.Unmarshal\(", "Duplicate or unknown fields accepted silently"),
)


def source(release, into):
    if release == "post":
        return ROOT / "chaincode"
    top = git_top()
    archive = subprocess.run(["git", "-c", f"safe.directory={top.as_posix()}", "archive", "pre-audit", "chaincode"],
                             cwd=top, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(into, filter="data")
    return Path(into) / "chaincode"


def go(directory, *args):
    env = go_env() | {"GOFLAGS": "-mod=mod", "GOPROXY": "off", "CGO_ENABLED": "1"}
    result = subprocess.run(["go", *args], cwd=directory, env=env, capture_output=True, text=True, check=False)
    return result.returncode, (result.stdout + result.stderr).strip()


def patterns(directory):
    code = (directory / "main.go").read_text(encoding="utf-8")
    hits = []
    for rule, title, pattern, risk in RULES:
        if pattern is None:
            continue
        lines = [number for number, line in enumerate(code.splitlines(), 1)
                 if re.search(pattern, line) and not line.lstrip().startswith("//")]
        if lines:
            hits.append({"rule": rule, "title": title, "risk": risk, "lines": lines})
    absent = {"ID2": "GetAttributeValue", "EP1": "SetStateValidationParameter", "RD1": "readable("}
    for rule, title, _, risk in RULES:
        if rule in absent and absent[rule] not in code:
            hits.append({"rule": rule, "title": title, "risk": risk, "lines": []})
    return hits


def scan(release, workdir):
    directory = source(release, workdir)
    vet = go(directory, "vet", "./...")
    tests = go(directory, "test", "-count=1", "-cover", "./...")
    race = go(directory, "test", "-count=1", "-race", "./...")
    coverage = re.search(r"coverage: ([\d.]+)%", tests[1])
    count = len(re.findall(r"^func Test", (directory / "main_test.go").read_text(encoding="utf-8"), re.M)) \
        if (directory / "main_test.go").exists() else 0
    return {
        "goVet": {"passed": vet[0] == 0, "output": vet[1][-600:]},
        "tests": {"passed": tests[0] == 0, "testFunctions": count,
                  "coveragePercent": float(coverage.group(1)) if coverage else None},
        "race": {"passed": race[0] == 0, "output": race[1][-300:]},
        "lines": len((directory / "main.go").read_text(encoding="utf-8").splitlines()),
        "patterns": patterns(directory),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "scan.json")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as workdir:
        report = {release: scan(release, workdir) for release in ("pre", "post")}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for release, data in report.items():
        print(release, "vet", data["goVet"]["passed"], "tests", data["tests"], "race", data["race"]["passed"],
              "rules", [hit["rule"] for hit in data["patterns"]])


if __name__ == "__main__":
    main()
