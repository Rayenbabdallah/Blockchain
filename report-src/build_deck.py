"""Fill the Beamer deck with the measured results and compile it."""

import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
RESULTS = OUT / "evidence-custody" / "results"
TEX = OUT / "Deliverable 3 - Audit Presentation.tex"


def load(name):
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def latex(text):
    text = str(text)
    for a, b in (("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"), ("$", r"\$"), ("#", r"\#"),
                 ("_", r"\_"), ("{", r"\{"), ("}", r"\}"), ("~", r"\textasciitilde{}"), ("^", r"\^{}")):
        text = text.replace(a, b)
    return text


def short(outcome, limit=46):
    outcome = re.sub(r"refused at endorsement: ", "refused: ", outcome)
    outcome = re.sub(r"SEC-\w+", "the case", outcome)
    return outcome if len(outcome) <= limit else outcome[:limit - 1].rstrip() + "\u2026"


# Short slide labels. Whether an attack was resisted or exploited always comes from the data.
TERSE = {
    ("F01", "pre"): "committed VALID", ("F01", "post"): "refused: wrong evidence",
    ("P07", "pre"): "committed VALID", ("P07", "post"): "refused: duplicate key",
    ("F04", "pre"): "committed VALID", ("F04", "post"): "refused: future time",
    ("P01", "pre"): "no ledger record", ("P01", "post"): "rejection committed",
    ("P01B", "pre"): "stays pending", ("P01B", "post"): "withdrawn",
    ("P05", "pre"): "committed VALID", ("P05", "post"): "refused: wrong seal",
    ("P06", "pre"): "record returned", ("P06", "post"): "refused: not a party",
    ("P02", "pre"): "invalid (2 orgs only)", ("P02", "post"): "invalid: policy",
    ("P03A", "pre"): "refused (name list)", ("P03A", "post"): "refused: no attribute",
    ("P03B", "pre"): "refused (name list)", ("P03B", "post"): "refused: wrong CA",
    ("F06", "pre"): "plaintext accepted", ("F06", "post"): "refused: mutual TLS",
}


def cell(key, release, result):
    colour, symbol = ("Teal", r"\checkmark") if result["secure"] else ("Red", r"\times")
    label = TERSE.get((key, release), short(result["outcome"], 30))
    return rf"{{\color{{{colour}}}\(\mathbf{{{symbol}}}\)}} {latex(label)}"


def main():
    pre, post = load("pre-audit.json")["summary"], load("post-audit.json")["summary"]
    security, perf, faults, scan = load("security.json"), load("performance.json"), load("faults.json"), load("scan.json")
    seconds = lambda ms: f"{ms / 1000:.2f}\\,s"
    top = perf["levels"][-1]
    attack_rows = "\n".join(
        rf"    {latex(row['id'])} & {latex(row['attack'])} & {cell(row['id'], 'pre', row['pre'])} & "
        rf"{cell(row['id'], 'post', row['post'])}\\" for row in security["rows"])

    def fault(value):
        if value is None:
            return "--"
        if "committed" in value:
            text = "commits" if value["committed"] else r"{\color{Red}halts}"
            return text
        if value["recovered"] and value["attempts"] == 1:
            return "commits"
        return f"recovers in {value['seconds']:.0f}\\,s" if value["recovered"] else r"{\color{Red}no recovery}"

    fault_rows = "\n".join(rf"    {latex(s['scenario'])} & {fault(s.get('pre'))} & {fault(s.get('post'))}\\"
                           for s in faults["scenarios"])
    values = {
        "ATTACKS": security["attacks"], "ATTACKS_PRE": security["resisted"]["pre"],
        "ATTACKS_POST": security["resisted"]["post"],
        "MED_PRE": seconds(pre["medianCommitMs"]), "MED_PRE_SHORT": f"{pre['medianCommitMs'] / 1000:.2f}", "MED_POST": seconds(post["medianCommitMs"]),
        "P95_PRE": seconds(pre["p95CommitMs"]), "P95_POST": seconds(post["p95CommitMs"]),
        "REJ_POST": post["committedRejections"],
        "SCAN_LINES_PRE": scan["pre"]["lines"], "SCAN_LINES_POST": scan["post"]["lines"],
        "SCAN_TESTS_POST": scan["post"]["tests"]["testFunctions"],
        "SCAN_COV_POST": f"{scan['post']['tests']['coveragePercent']:.0f}",
        "SCAN_HITS_PRE": ", ".join(h["rule"] for h in scan["pre"]["patterns"]),
        "SCAN_HITS_POST": ", ".join(h["rule"] for h in scan["post"]["patterns"]),
        "ATTACK_ROWS": attack_rows, "FAULT_ROWS": fault_rows,
        "P05_PRE": latex(next(r for r in security["rows"] if r["id"] == "P05")["pre"]["outcome"]),
        "P05_POST": latex(short(next(r for r in security["rows"] if r["id"] == "P05")["post"]["outcome"], 90)),
        "F_HAND_PRE": f"{pre['successfulHandoffs']}/{pre['handoffsAttempted']}",
        "F_HAND_POST": f"{post['successfulHandoffs']}/{post['handoffsAttempted']}",
        "F_REF_PRE": f"{pre['correctRejections']}/{pre['rejectionChecks']}",
        "F_REF_POST": f"{post['correctRejections']}/{post['rejectionChecks']}",
        "F_AUDIT_POST": f"{post['additionalAuditRejections']}/100",
        "F_REJ_PRE": pre["committedRejections"], "F_REJ_POST": post["committedRejections"],
        "F_TX_PRE": pre["totalCommittedTransactions"], "F_TX_POST": post["totalCommittedTransactions"],
        "F_HIST_PRE": f"{pre['completeConsistentHistories']}/10", "F_HIST_POST": f"{post['completeConsistentHistories']}/10",
        "C_MAX": top["concurrency"], "TPS_PRE": f"{top['pre']['throughputTps']:.2f}",
        "TPS_POST": f"{top['post']['throughputTps']:.2f}", "TPB_PRE": f"{top['pre']['transactionsPerBlock']:.1f}",
        "TPB_POST": f"{top['post']['transactionsPerBlock']:.1f}",
        "LOSS": f"{100 * (1 - top['post']['throughputTps'] / top['pre']['throughputTps']):.0f}",
    }
    body = (HERE / "deck" / "body.tex").read_text(encoding="utf-8")
    for key, value in values.items():
        body = body.replace(f"@@{key}@@", str(value))
    missing = re.findall(r"@@\w+@@", body)
    if missing:
        raise SystemExit(f"unfilled markers: {missing}")
    preamble = (HERE / "deck" / "preamble.tex").read_text(encoding="utf-8")
    preamble = preamble.replace(
        r"\definecolor{BlueLight}{HTML}{EAF0F7}",
        "\\definecolor{BlueLight}{HTML}{EAF0F7}\n\\definecolor{Red}{HTML}{B4443C}\n\\definecolor{RedLight}{HTML}{F8E3E1}")
    preamble = re.sub(r"pdfsubject=\{[^}]*\}", "pdfsubject={Design, smart contract, pre-audit and post-audit evaluation}",
                      preamble)
    TEX.write_text(preamble + body, encoding="utf-8")
    for _ in range(2):
        result = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", TEX.name], cwd=OUT,
                                capture_output=True, text=True, errors="replace")
        if result.returncode:
            print(result.stdout[-3000:])
            raise SystemExit("pdflatex failed")
    for suffix in (".aux", ".log", ".nav", ".out", ".snm", ".toc", ".vrb"):
        TEX.with_suffix(suffix).unlink(missing_ok=True)
    print("built", TEX.with_suffix(".pdf"))


if __name__ == "__main__":
    main()
