"""Build the Deliverable 3 report (Word) from the measured results in evidence-custody/results."""

import json
from pathlib import Path

from docbuild import CHARTS, FIGURES, MUTED, Report

OUT = Path(__file__).resolve().parents[1]
RESULTS = OUT / "evidence-custody" / "results"


def load(name):
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


PRE, POST = load("pre-audit.json")["summary"], load("post-audit.json")["summary"]
SECURITY, PERF, FAULTS, SCAN = load("security.json"), load("performance.json"), load("faults.json"), load("scan.json")
ROWS = {row["id"]: row for row in SECURITY["rows"]}
SATURATION_LOSS = 100 * (1 - PERF["levels"][-1]["post"]["throughputTps"] / PERF["levels"][-1]["pre"]["throughputTps"])


def s(ms):
    return f"{ms / 1000:.2f} s"


def mark(result):
    return ("Resisted: " if result["secure"] else "Exploited: ") + result["outcome"]


def build():
    r = Report("Digital Evidence Chain of Custody",
               "Deliverable 3 | Design, development, smart contract audit, and evaluation")
    r.p("Blockchain course project. Hyperledger Fabric 3.1.5 prototype with a pre-audit and a post-audit "
        "release of the smart contract, measured side by side on the same network.", color=MUTED, size=9.5)

    r.h1("Summary")
    r.p("Forensic evidence is only useful in court if its chain of custody can be shown: who collected it, how, "
        "and who held it at every moment. We built a federated Hyperledger Fabric network in which an affected "
        "company and an independent forensic laboratory record each handoff of a disk image. Neither can rewrite "
        "the history alone.")
    r.p(f"The first release worked but failed an audit. We ran {SECURITY['attacks']} attacks drawn from the "
        f"findings against both releases on the live network. The pre-audit release resisted "
        f"{SECURITY['resisted']['pre']} and the post-audit release resisted {SECURITY['resisted']['post']}. "
        f"The fixes cost nothing measurable in latency: the median commit was {s(PRE['medianCommitMs'])} before "
        f"and {s(POST['medianCommitMs'])} after, both set by the orderer's 2 s batch window. The post-audit "
        f"ordering service moved from one Raft node to four SmartBFT nodes and kept committing with a node "
        f"stopped. At saturation, BFT ordering cost about {SATURATION_LOSS:.0f}% of peak throughput; even the "
        f"lower peak is far above what the use case needs.")

    # ------------------------------------------------------------------ Phase 1
    r.h1("1  Phase 1: Design")
    r.h2("1.1  Problem and business network")
    r.p("After an incident, the company's responders image the affected disk and send a copy to a forensic "
        "laboratory. Later, an investigating authority, an insurer or a court may ask for proof that the image is "
        "unchanged and that every handler is known. In practice each party keeps its own paper form or "
        "spreadsheet, so the record is only as trustworthy as whoever holds it.")
    r.table(["Organization", "Involvement", "Ledger role"], [
        ["Affected company (Org1MSP)", "Collects the image, reviews the acquisition, sends a copy",
         "Member: peer, CA, ordering node"],
        ["Forensic laboratory (Org2MSP)", "Verifies and examines the copy; accepts or refuses custody",
         "Member: peer, CA, ordering node"],
        ["Investigating authority", "Receives evidence if a case is referred", "Future member (design only)"],
        ["Counsel, insurer, cloud provider", "Advise, settle or supply logs", "Off-ledger"],
    ], widths=[4.6, 7.0, 4.8], caption="Business network.")

    r.h2("1.2  Why a blockchain")
    r.p("We used the usual decision questions. The company and the laboratory both need to write shared state, "
        "they do not fully trust each other (the laboratory may be asked to testify against the company's account "
        "of events), and no intermediary is trusted by both. A shared database run by one of them fails the trust "
        "test, and a notary service adds a third party that both must trust. A permissioned ledger with "
        "endorsement from both organizations fits: each keeps a full copy of the history and checks every write.")

    r.h2("1.3  Participants and roles")
    r.table(["Participant", "Organization", "custody.role", "May do"], [
        ["Responder", "Company", "responder", "Register evidence, sign acquisition steps, finalize the checklist"],
        ["Response lead", "Company", "response-lead",
         "Approve the same checklist (not their own), propose and cancel a transfer"],
        ["Lab examiner", "Laboratory", "lab-examiner", "Open the seal, accept custody or commit a coded refusal"],
        ["Peer operators", "Both", "none", "Run peers that endorse; cannot write custody records alone"],
    ], widths=[3.0, 2.6, 2.8, 8.0], caption="Roles. The role is an attribute in the enrollment certificate.")

    r.h2("1.4  Blockchain type")
    r.p("The network is **federated (consortium) and permissioned**. A public chain would expose case metadata "
        "to anyone and allow anonymous handlers, which evidence law does not accept. A private chain run by the "
        "company alone would ask the laboratory and the court to trust the company's database. In a federation "
        "each member runs its own peer and certificate authority, every write needs both organizations' "
        "endorsements, and the ordering service tolerates a faulty node.")

    r.h2("1.5  Assets")
    r.table(["Asset", "Key attributes", "Where"], [
        ["Evidence record", "ID, case, device, acquisition time, collector, image commitment, seal digest, "
                            "custodian, pending recipient, parties, status", "World state, key-level policy"],
        ["Custody event", "Sequence, kind, transaction ID, time, actor, detail", "World state, append-only"],
        ["Checklist manifest", "Version, evidence binding, signed steps, notes; only its digest is on chain",
         "Transient data, then off chain"],
        ["Disk image", "The file itself", "Off chain, restricted storage"],
    ], widths=[3.2, 9.0, 4.2], caption="Assets.")

    r.h2("1.6  Smart contract")
    r.p("One chaincode, `CustodyContract` (Go, contract API), implements the scenario as a state machine. "
        "Every transition writes the record and an event in the same transaction, so state and history never "
        "diverge.")
    r.table(["Transaction", "Caller", "Effect"], [
        ["RegisterEvidence", "responder", "Creates the record with a sealed image commitment"],
        ["SignChecklistStep", "responder", "Signs one of four acquisition steps"],
        ["FinalizeChecklist", "responder", "Validates the manifest (transient) on chain and pins its digest"],
        ["ApproveChecklist", "response-lead", "Approves the same bytes; must be a different person"],
        ["ProposeTransfer", "response-lead", "Names the laboratory as pending recipient and case party"],
        ["AcceptTransfer", "lab-examiner", "Opens the seal with the received file; custody moves"],
        ["RejectTransfer", "lab-examiner", "Commits a coded refusal with the computed digest"],
        ["CancelTransfer", "response-lead", "Withdraws an unanswered transfer"],
        ["GetEvidence, GetHistory", "case parties", "Read the record and its events"],
    ], widths=[4.0, 3.0, 9.4], caption="Contract transactions (post-audit).")
    r.figure(FIGURES / "states.png", "Custody state machine.", width=16)

    r.h2("1.7  Consensus")
    r.p("Fabric separates endorsement (peers execute and sign), ordering (a consensus service sequences "
        "transactions into blocks), and validation (each peer checks the endorsement policy and read-sets before "
        "committing). The pre-audit release used one Raft node. Raft is crash fault tolerant: it needs 2f+1 "
        "nodes to survive f crashes, and it assumes nodes never lie. With a single node, one crash stops the "
        "network, and whoever operates it can censor or reorder transactions.")
    r.p("The post-audit release uses **SmartBFT** with four nodes. It needs 3f+1 nodes to tolerate f faulty "
        "ones, so four nodes tolerate one, even if that node is malicious. A block needs signatures from a quorum "
        "of three. Both releases use a 2 s maximum batch wait, so latency figures are comparable.")
    r.figure(FIGURES / "flow.png", "Execute-order-validate for one AcceptTransfer on the post-audit channel.",
             width=15)

    # ------------------------------------------------------------------ Phase 2
    r.h1("2  Phase 2: Development")
    r.h2("2.1  Framework study")
    r.p("We scored five platforms against the requirements. Weights reflect what matters for evidence handling. "
        "Scores (1 to 5) are our judgement from the documentation and course material.")
    criteria = [("Permissioning and identity", 25), ("Confidentiality", 20), ("Finality and BFT consensus", 20),
                ("Cost per transaction", 15), ("Contract language and tooling", 10), ("Maturity, team skills", 10)]
    scores = {"Hyperledger Fabric": (5, 4, 5, 5, 4, 4), "Hyperledger Besu (QBFT)": (4, 3, 5, 5, 4, 4),
              "R3 Corda": (5, 5, 4, 4, 3, 2), "Hedera": (3, 2, 5, 3, 3, 3), "Ethereum mainnet": (1, 1, 3, 1, 5, 4)}
    rows = []
    for (name, weight), *values in zip(criteria, *scores.values()):
        rows.append([f"{name} ({weight}%)", *values])
    totals = {k: sum(v * w for v, (_, w) in zip(vals, criteria)) / 100 for k, vals in scores.items()}
    rows.append(["**Weighted score**", *[f"**{totals[k]:.2f}**" for k in scores]])
    r.table(["Criterion", *scores.keys()], rows, widths=[4.6, 2.4, 2.4, 2.4, 2.3, 2.3],
            caption="Weighted framework matrix.", size=8.5)
    r.p("Fabric scores highest because identity is built in (MSPs and CAs), endorsement policies express "
        "\"both organizations must agree\" directly, there is no gas, and version 3 ships a BFT orderer. Besu with "
        "QBFT was a close second; it would suit a consortium that wants Solidity and EVM tooling. Corda's "
        "point-to-point privacy is attractive, but its notary model and tooling were less familiar to us.")

    r.h2("2.2  Architecture")
    r.figure(FIGURES / "architecture.png", "Post-audit deployment: two organizations, mutual-TLS chaincode "
                                           "services, four SmartBFT orderers.", width=16)
    r.bullets([
        "**Network.** Docker on one host: two peers, four orderers, and one chaincode service per organization. "
        "Both channels run side by side: `custody-before` (Raft, pre-audit contract v1.0) and `custody-post` "
        "(SmartBFT, post-audit v2.0).",
        "**Identity.** Each organization's CA issues the staff certificates with the `custody.role` attribute. "
        "Five identities are enrolled, including two that must be refused (no role; company role from the "
        "laboratory's CA).",
        "**Client.** A Go program on the Fabric Gateway API. It submits with transient data, targets both "
        "organizations' endorsers, measures each phase, and reconciles transactions by ID.",
        "**Evaluation scripts.** Python: replay, security, performance, faults, scan, charts.",
    ])

    r.h2("2.3  The scenario")
    r.table(["#", "Transaction", "Who", "Check enforced on chain"], [
        ["1", "RegisterEvidence", "Responder", "Role attribute from the company CA; time not in the future"],
        ["2-5", "SignChecklistStep x4", "Responder", "Step not signed twice; record still collecting"],
        ["6", "FinalizeChecklist", "Responder", "Manifest matches the record and signed steps; strict JSON"],
        ["7", "ApproveChecklist", "Response lead", "Different person; same manifest bytes"],
        ["8", "ProposeTransfer", "Response lead", "Approved (or previously rejected); laboratory becomes a party"],
        ["(9)", "RejectTransfer", "Lab examiner", "Seal opens; computed digest really differs; coded reason"],
        ["(10)", "ProposeTransfer", "Response lead", "A fresh copy after the rejection"],
        ["9 / 11", "AcceptTransfer", "Lab examiner", "SHA-256(seal:digest) equals the registered commitment"],
    ], widths=[1.4, 4.0, 2.8, 8.2], caption="One handoff: eight transactions, eleven when the first copy fails.")
    r.p("**Blind verification.** At registration the client draws a random 32-byte seal and registers only "
        "`commitment = SHA-256(seal : imageDigest)` and `SHA-256(seal)`. The seal travels with the file. To "
        "accept, the examiner submits the digest they computed and the seal. The contract recomputes the "
        "commitment, so the examiner cannot accept by copying a value from the ledger. A mismatch can only be "
        "recorded through `RejectTransfer`.")
    r.figure(FIGURES / "seal.png", "Sealed commitment: nothing on chain reveals the digest before acceptance.",
             width=14)

    # ------------------------------------------------------------------ Audit
    r.h1("3  Smart contract audit: pre-audit and post-audit")
    r.p("We followed the course audit lab's method: state the invariants, run an automated scan, review each "
        "function with a checklist, prove every finding with an attack on a test network, then fix and re-run "
        "the attack. The pre-audit release is frozen at git tag `pre-audit`. The post-audit release is the "
        "working tree.")

    r.h2("3.1  Invariants (what the system promises)")
    r.numbered([
        "Only the assigned role, issued by the right organization, can perform each step.",
        "No custody record is written without both organizations' endorsement.",
        "The checklist the lead approves is the one the responder signed, for this evidence.",
        "Custody moves only if the laboratory holds a file matching the registered image.",
        "Every outcome, including a failed verification, leaves a permanent record.",
        "Only the parties to a case can read it.",
        "The ordering service keeps working, and stays honest, if one node fails.",
    ])

    r.h2("3.2  Automated scan")
    pre_scan, post_scan = SCAN["pre"], SCAN["post"]
    r.p("Go has no Remix-style analyser for chaincode, so we combined `go vet`, the race detector, unit tests "
        "with coverage, and a pattern scan for chaincode hazards (non-determinism, name-based authorization, "
        "missing key-level policies, unchecked reads, lenient JSON).")
    r.table(["Check", "Pre-audit", "Post-audit"], [
        ["Contract size", f"{pre_scan['lines']} lines", f"{post_scan['lines']} lines"],
        ["go vet", "pass" if pre_scan["goVet"]["passed"] else "fail", "pass" if post_scan["goVet"]["passed"] else "fail"],
        ["Race detector", "pass (no tests to run)" if not pre_scan["tests"]["testFunctions"] else "pass",
         "pass" if post_scan["race"]["passed"] else "fail"],
        ["Unit tests", f"{pre_scan['tests']['testFunctions']}",
         f"{post_scan['tests']['testFunctions']} (coverage {post_scan['tests']['coveragePercent']}%)"],
        ["Pattern hits", ", ".join(h["rule"] for h in pre_scan["patterns"]),
         ", ".join(h["rule"] for h in post_scan["patterns"])],
    ], widths=[4.0, 6.2, 6.2], caption="Automated checks.")
    r.p("Like the lab's scanner, the pattern rules cannot judge custody rules, so each hit got a verdict. In "
        "the pre-audit code, **ID1** (roles from certificate common names), **ID2** (no attribute check), "
        "**EP1** (no key-level policy) and **RD1** (no read check) are real problems; they became findings P03, "
        "P02 and P06. **JS1** is real for the checklist (P07). In the post-audit code all three hits are false "
        "positives: **ND5** is the TLS file loading in `main()`, outside any transaction; **ID1** uses the common "
        "name only as a display name; **JS1** decodes records the contract itself wrote, while the manifest uses "
        "a strict decoder.")

    r.h2("3.3  Manual review checklist")
    r.p("The lab's six questions, adapted to Fabric, were answered for every transaction:")
    r.table(["#", "Question", "What we found in the pre-audit release"], [
        ["1", "Who may call this, and is it really enforced?",
         "Roles came from certificate names, so any CA-issued \"User1\" was a responder (P03)"],
        ["2", "Which organizations must endorse the write?",
         "The channel default, not the contract, decided (P02)"],
        ["3", "Does it depend on time or client-supplied values?",
         "A future acquisition time was accepted (F04); the checklist digest was taken on trust (F01)"],
        ["4", "Can the input be read two ways?", "Duplicate JSON keys were accepted (P07)"],
        ["5", "Can someone block, or erase, an outcome?",
         "A failed verification left no record, and a pending transfer could not be withdrawn (P01)"],
        ["6", "Who can read the result?", "Every channel member could read every case (P06)"],
    ], widths=[0.8, 5.6, 10.0], caption="Review checklist.")

    r.h2("3.4  Findings")
    r.p("Each finding uses the lab's format. \"How we proved it\" is the outcome of the attack on the live "
        "pre-audit channel. \"After the fix\" is the same attack on the post-audit channel "
        "(`results/security.json`).")
    findings = [
        ("F01", "Checklist not bound to the evidence", "High", "ApproveChecklist",
         "The lead approved any digest string. Nothing checked that the checklist belonged to this evidence or "
         "matched the signed steps.",
         "A checklist for a different device can be approved, and the court sees a valid-looking record.",
         "The manifest is passed as transient data. The contract parses it strictly, checks the evidence ID, "
         "device, commitment and every signed step, computes the digest itself, and the lead must approve the "
         "same bytes."),
        ("P07", "Checklist can be read two ways", "Medium", "FinalizeChecklist",
         "Go's JSON decoder keeps the last of two duplicate keys, while other tools keep the first.",
         "Two readers of the same signed file see different checklists.",
         "Duplicate keys, unknown fields and trailing data are refused; the manifest is capped at 64 KiB."),
        ("F04", "Future acquisition time", "Low", "RegisterEvidence",
         "The acquisition time was only checked for syntax.",
         "Events can be back- or forward-dated.",
         "Acquisition must not be later than the proposal timestamp."),
        ("P01", "Failed verification leaves no record", "High", "AcceptTransfer",
         "A hash mismatch made the transaction fail, so nothing was written. The transfer stayed pending forever.",
         "A copy damaged or tampered with in transit leaves no trace on the ledger.",
         "`RejectTransfer` commits a coded reason and the computed digest. A mismatched acceptance says to "
         "reject. `CancelTransfer` lets the lead withdraw. A contradictory rejection is refused."),
        ("P01B", "Pending transfer cannot be withdrawn", "Medium", "ProposeTransfer",
         "No transaction could undo a proposal.", "Evidence stuck in limbo if the laboratory never answers.",
         "`CancelTransfer` by the response lead."),
        ("P05", "Acceptance without the file (oracle problem)", "High", "AcceptTransfer",
         "The image digest was public on the ledger; the examiner could copy it and accept without the file.",
         "The ledger certifies a verification that never happened.",
         "Sealed commitment: only `SHA-256(seal:digest)` is public until acceptance."),
        ("P06", "Case readable by non-parties", "Medium", "GetEvidence, GetHistory",
         "Any channel member could read any case.", "Case metadata leaks to every future member.",
         "Reads limited to the case's parties."),
        ("P02", "Endorsement policy implicit", "High", "Deployment",
         "The chaincode inherited the channel's MAJORITY rule, which happens to mean both organizations today, "
         "but not after a third joins.",
         "With three members, two could write custody records without the laboratory.",
         "Explicit `AND('Org1MSP.peer','Org2MSP.peer')` plus a key-level policy on every record."),
        ("P03", "Role assignment by certificate name", "Medium", "caller()",
         "The role came from the certificate's common name.",
         "Any identity named like a role gets it; a laboratory certificate could claim a company role.",
         "Role from the Fabric CA attribute `custody.role`, bound to the issuing organization."),
        ("F06", "Plaintext chaincode transport", "Medium", "Deployment",
         "Peer and chaincode service talked plaintext gRPC.",
         "Anyone on the container network can call the chaincode directly.",
         "Mutual TLS: each peer presents a client certificate from its organization's TLS CA."),
        ("P04", "Single ordering node", "High", "Network",
         "One Raft node ordered every transaction.", "One crash halts the network; one operator can censor.",
         "Four SmartBFT nodes (f = 1), evaluated in section 4.5."),
    ]
    for key, title, severity, location, wrong, impact, fix in findings:
        row = ROWS.get(key) or ROWS.get(key[:3] + "A")
        fields = [("ID", key), ("Title", title), ("Severity", severity), ("Location", location),
                  ("What is wrong", wrong), ("Impact", impact)]
        if key == "P03":
            fields += [("How we proved it", f"{mark(ROWS['P03A']['pre'])}; {mark(ROWS['P03B']['pre'])}. "
                                            "Latent: the name list happened to block the identities we tried, "
                                            "but any certificate the company CA issues with the name "
                                            "\"User1@org1.example.com\" is a responder, whoever holds it."),
                       ("How we fixed it", fix),
                       ("After the fix", f"{mark(ROWS['P03A']['post'])}; {mark(ROWS['P03B']['post'])}")]
        elif key == "P04":
            fields += [("How we proved it", "Stopping the only Raft node halted the pre-audit channel "
                                            "(section 4.5)."), ("How we fixed it", fix),
                       ("After the fix", "The post-audit channel kept committing with one of four nodes stopped.")]
        elif key == "P02":
            fields += [("How we proved it", mark(row["pre"]) + ". Latent: with exactly two organizations MAJORITY "
                                            "means both, so the attack fails today; it succeeds once a third "
                                            "organization joins the channel."),
                       ("How we fixed it", fix), ("After the fix", mark(row["post"]))]
        else:
            fields += [("How we proved it", mark(row["pre"])), ("How we fixed it", fix),
                       ("After the fix", mark(row["post"]))]
        r.finding(fields)
    r.p("Two findings (P02, P03) were latent: the pre-audit release resisted our attack because of the current "
        "membership or naming, not because of a control. We count them as resisted in the matrix and fixed "
        "them anyway, because both break silently when the consortium grows.")
    r.p("The three AI-assisted source reviews of the frozen release (in `audit/`) also raised operational "
        "findings: lost transaction IDs on timeout (F02) and non-resumable set-up (F03). Both are fixed: the "
        "client keeps the ID and the `status` command reconciles it, and set-up resumes partial work.")

    # ------------------------------------------------------------------ Evaluation
    r.h1("4  Phase 3: Evaluation")
    r.h2("4.1  KPIs")
    r.table(["Category", "KPI", "Target"], [
        ["Functional", "Handoffs completed; expected refusals; consistent history at both peers", "100%"],
        ["Security", "Audit attacks resisted on the live network", "All, post-audit"],
        ["Performance", "Median and p95 commit latency; per-phase latency", "< 3 s per step"],
        ["Performance", "Throughput (committed tx/s) and block fill under concurrency", "Report"],
        ["Resilience", "Commits with a peer or orderer stopped; recovery time", "Survive 1 orderer fault"],
        ["Storage", "World-state bytes per case; block bytes per transaction", "Report"],
        ["Business", "Steps per handoff; time per handoff; failed checks recorded", "Every failure on record"],
    ], widths=[2.8, 9.6, 4.0], caption="Key performance indicators.")

    r.h2("4.2  Set-up")
    r.p("One Windows 11 laptop, Docker Desktop (Linux containers), Fabric 3.1.5, Go 1.26. Both channels share the "
        "same peers, so differences come from the contract and the orderer. Runs were sequential so they did not "
        "compete for the CPU. Raw results are in `evidence-custody/results/`.")

    r.h2("4.3  Functional results")
    r.table(["Metric", "Pre-audit", "Post-audit"], [
        ["Handoffs completed", f"{PRE['successfulHandoffs']}/{PRE['handoffsAttempted']}",
         f"{POST['successfulHandoffs']}/{POST['handoffsAttempted']}"],
        ["Shared refusals correct (incomplete checklist, wrong role, hash mismatch)",
         f"{PRE['correctRejections']}/{PRE['rejectionChecks']}", f"{POST['correctRejections']}/{POST['rejectionChecks']}"],
        ["Post-audit control refusals correct (10 per case)", "n/a", f"{POST['additionalAuditRejections']}/100"],
        ["Failed verifications committed to the ledger", f"{PRE['committedRejections']}", f"{POST['committedRejections']}"],
        ["Committed transactions", f"{PRE['totalCommittedTransactions']}", f"{POST['totalCommittedTransactions']}"],
        ["Transactions reconciled by ID", f"{PRE['commitLookupsVerified']}", f"{POST['commitLookupsVerified']}"],
        ["Histories identical at both organizations", f"{PRE['completeConsistentHistories']}/10",
         f"{POST['completeConsistentHistories']}/10"],
    ], widths=[9.0, 3.7, 3.7], caption="Sequential replay, ten cases per release.")
    r.p("Every post-audit case first delivers a damaged copy: the laboratory commits a rejection, the lead "
        "re-proposes and the second copy is accepted. That is why post-audit cases have eleven transactions "
        "instead of eight. The pre-audit release has no way to record that event.")

    r.h2("4.4  Security results")
    rows = [[row["id"], row["finding"], mark(row["pre"]), mark(row["post"])] for row in SECURITY["rows"]]
    r.table(["ID", "Finding", "Pre-audit", "Post-audit"], rows, widths=[1.2, 3.8, 5.7, 5.7],
            caption=f"Attack matrix on the live network: pre-audit resisted {SECURITY['resisted']['pre']} of "
                    f"{SECURITY['attacks']}, post-audit {SECURITY['resisted']['post']} of {SECURITY['attacks']}.",
            size=8)

    r.h2("4.5  Performance results")
    level1 = PERF["levels"][0]
    r.p(f"Sequential latency is set by the orderer, not the contract. With one transaction in flight, the "
        f"median commit was {s(PRE['medianCommitMs'])} pre-audit and {s(POST['medianCommitMs'])} post-audit "
        f"(p95 {s(PRE['p95CommitMs'])} and {s(POST['p95CommitMs'])}). In the post-audit replay, endorsement took "
        f"a median of {POST['medianEndorseMs']:.0f} ms and the wait for the block took "
        f"{POST['medianCommitWaitMs']:.0f} ms. The on-chain manifest validation, key-level policies and seal "
        f"checks are lost in the 2 s batch window.")
    r.figure(CHARTS / "latency-phases.png", "Median latency per Fabric phase, one handoff at a time.", width=14)
    rows = []
    for level in PERF["levels"]:
        for release, name in (("pre", "Pre"), ("post", "Post")):
            m = level[release]
            rows.append([f"{level['concurrency']}", name, f"{m['completedHandoffs']}/{level['cases']}",
                         f"{m['throughputTps']:.2f}", f"{m['handoffsPerMinute']:.1f}",
                         s(m['latencyMs']['commitMs']['median']), s(m['latencyMs']['commitMs']['p95']),
                         f"{m['transactionsPerBlock']:.1f}"])
    r.table(["Concurrent", "Release", "Handoffs", "tx/s", "Handoffs/min", "Median", "p95", "tx/block"], rows,
            widths=[1.8, 1.6, 1.9, 1.6, 2.4, 2.2, 2.2, 2.0], caption="Concurrency sweep.", size=8.5)
    r.figure(CHARTS / "throughput.png", "Throughput against concurrent handoffs.", width=10)
    top = PERF["levels"][-1]
    loss = 100 * (1 - top["post"]["throughputTps"] / top["pre"]["throughputTps"])
    r.p("Two regimes appear. Up to eight concurrent handoffs, fewer than ten transactions are in flight, so every "
        "block waits for the 2 s timer: throughput grows linearly with concurrency, latency stays at about 2 s, and "
        "the two releases are indistinguishable. With sixteen handoffs, blocks reach the ten-transaction cap and "
        "are cut immediately, latency drops below 100 ms, and the consensus protocol itself becomes the "
        f"bottleneck. There, Raft committed {top['pre']['throughputTps']:.1f} tx/s and SmartBFT "
        f"{top['post']['throughputTps']:.1f} tx/s, about {loss:.0f}% less. That gap is the price of Byzantine "
        "fault tolerance: three protocol phases and quorum signatures on every block, against a single Raft node "
        "that only writes its own log.")
    r.p("For evidence custody the price is irrelevant. A busy laboratory handles a few handoffs per hour, far "
        "below either ceiling. These numbers come from one laptop and show relative costs, not the capacity of "
        "a production network.")

    r.h2("4.6  Resilience")
    rows = []
    for scenario in FAULTS["scenarios"]:
        def cell(release):
            value = scenario.get(release)
            if value is None:
                return "n/a (no such node)"
            if "committed" in value:
                text = "commits" if value["committed"] else "halts"
                if "companyReadSucceeded" in value:
                    text += ", company reads " + ("succeed" if value["companyReadSucceeded"] else "fail")
                return f"{text} ({value['seconds']} s)"
            if value["recovered"] and value["attempts"] == 1:
                return f"commits ({value['seconds']} s)"
            return (f"recovered in {value['seconds']} s" if value["recovered"] else "did not recover")
        rows.append([scenario["scenario"], cell("pre"), cell("post")])
    r.table(["Fault", "Pre-audit (Raft, 1 node)", "Post-audit (SmartBFT, 4 nodes)"], rows,
            widths=[6.6, 4.9, 4.9], caption="Fault injection.", size=8.5)
    r.p("Stopping the laboratory's peer halts writes on both releases. That is intended: no custody record may "
        "be written without the laboratory, so the policy deliberately trades availability for integrity. The "
        "ordering service is where the releases differ. One Raft node is a single point of failure. SmartBFT "
        "keeps ordering with three of four nodes, and halts rather than risk an unsafe block with only two.")

    r.h2("4.7  Storage")
    pre_storage, post_storage = level1["pre"]["storage"], level1["post"]["storage"]
    r.table(["Metric", "Pre-audit", "Post-audit"], [
        ["World state per case (record and events)", f"{pre_storage.get('worldStateBytesPerCase', 'n/a')} B",
         f"{post_storage.get('worldStateBytesPerCase', 'n/a')} B"],
        ["Mean block size", f"{pre_storage.get('meanBlockBytes', 'n/a')} B", f"{post_storage.get('meanBlockBytes', 'n/a')} B"],
        ["Block bytes per transaction", f"{pre_storage.get('blockBytesPerTransaction', 'n/a')} B",
         f"{post_storage.get('blockBytesPerTransaction', 'n/a')} B"],
    ], widths=[8.0, 4.2, 4.2], caption="Storage cost.")
    r.p("Post-audit blocks are larger because SmartBFT blocks carry signatures from a quorum of orderers, and "
        "because each write also sets a key-level endorsement policy. Images never touch the ledger, so cost "
        "grows with the number of events, not with evidence size.")

    r.h2("4.8  Business KPIs")
    r.bullets([
        f"A handoff is eight transactions (eleven with one failed copy). Sequentially it takes about "
        f"{8 * POST['medianCommitMs'] / 1000:.0f} s of ledger time; the paper process needs forms signed and "
        f"exchanged by hand.",
        "Every failed verification is now on the record with its reason and computed digest, which the "
        "pre-audit release lost.",
        "Two people must sign before evidence leaves the company, and the laboratory must hold the actual "
        "file to accept.",
    ])

    # ------------------------------------------------------------------ Limits
    r.h1("5  Limitations")
    r.bullets([
        "**Confidentiality.** Contract-level read checks hide cases from non-parties, but every peer on the "
        "channel stores the blocks. Production would use private data collections or one channel per case.",
        "**Oracle.** The seal proves the examiner held a matching file when signing. It cannot prove how the "
        "image was acquired or that the physical disk is genuine.",
        "**Time.** Acquisition and step times are client claims, bounded by the proposal timestamp.",
        "**Key custody.** Separate key stores per person, but on one classroom host. Production needs smart "
        "cards or HSMs.",
        "**Scale.** One host, one peer per organization. Fault results describe crashes, not a geographically "
        "distributed network or a truly Byzantine node.",
        "**Identity issuance.** The enrollment certificates were issued from each organization's CA key with the "
        "Fabric CA attribute format; the `network.py ca` command uses a fabric-ca-server container when its "
        "image is available.",
        "**Audit.** The reviews were AI-assisted and done by the team, not by an independent audit firm.",
    ])

    r.h1("6  Conclusion")
    r.p("A federated Fabric network fits evidence custody: two organizations that do not fully trust each other "
        "share one history that neither can rewrite. The first release worked, but the audit showed it trusted "
        "too much: certificate names, client-supplied digests, a public image hash, the channel's default "
        "policy and a single orderer. The post-audit release enforces each of these on chain or in the network, "
        f"resisted all {SECURITY['attacks']} attacks on the live network, and committed at the same speed at the "
        "load a laboratory actually sees. BFT ordering costs throughput only at saturation, a trade we accept "
        "for tolerating a faulty or dishonest ordering node.")

    r.h1("Appendix: reproducing the results")
    r.p("The source code and evidence are in `Deliverable 3 - Source and Audit Evidence.zip` (repository "
        "`evidence-custody`). From that directory:")
    for command in ("python scripts/network.py up", "python scripts/network.py orderers", "python scripts/network.py ca",
                    "python scripts/network.py channel --channel custody-before --consensus raft",
                    "python scripts/network.py deploy --channel custody-before --version 1.0 --ref pre-audit",
                    "python scripts/network.py channel --channel custody-post --consensus bft",
                    "python scripts/network.py deploy --channel custody-post --version 2.0",
                    "python scripts/replay.py --channel custody-before --profile pre --runs 10 --output results/pre-audit.json",
                    "python scripts/replay.py --channel custody-post --profile post --runs 10 --start 301 --output results/post-audit.json",
                    "python scripts/security.py; python scripts/performance.py; python scripts/faults.py",
                    "python scripts/scan.py; python scripts/charts.py"):
        r.p(f"`{command}`", after=1)
    r.h2("References")
    for source in ("Androulaki et al., Hyperledger Fabric: A Distributed Operating System for Permissioned "
                   "Blockchains, EuroSys 2018.",
                   "Barger et al., A Byzantine Fault-Tolerant Consensus Library for Hyperledger Fabric, IEEE ICBC 2021.",
                   "Hyperledger Fabric documentation, release 3.1: endorsement policies, SmartBFT ordering, "
                   "attribute-based access control.",
                   "Wüst and Gervais, Do you need a Blockchain?, CVCBT 2018.",
                   "NIST SP 800-86; NIST IR 8387; ISO/IEC 27037:2012.",
                   "Course material: Smart Contract Audit Lab (The Village Fund); Hyperledger Fabric consensus."):
        r.p(source, size=9)
    r.save(OUT / "Deliverable 3 - Digital Evidence Chain of Custody.docx")


if __name__ == "__main__":
    build()
