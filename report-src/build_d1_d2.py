"""Build Deliverables 1 and 2 (Word); export to PDF with export_pdf.ps1."""

from pathlib import Path

from docbuild import FIGURES, Report

OUT = Path(__file__).resolve().parents[1]


def d1():
    r = Report("Digital Evidence Chain of Custody", "Deliverable 1 | Application Description")
    r.p("After a suspected cyber incident, a company images the affected disk and hands a copy to an "
        "independent forensic laboratory. Months later, a court, an insurer or the company's own counsel may "
        "ask who collected that image, whether it was changed, and who held it at every moment. Today those "
        "answers sit in paper forms and emails kept by each party, and any one of them can edit its own copy.")
    r.p("The application records each handoff on a ledger that the company and the laboratory maintain "
        "together. Neither organization can rewrite the history alone, and both can check it without asking "
        "the other.")

    r.h1("Business network")
    r.table(["Organization", "Involvement", "On the ledger"], [
        ["Affected company", "Assigns responders to image the device, reviews the acquisition checklist, "
                             "and sends the image to the laboratory.", "Member, runs a peer"],
        ["Independent forensic laboratory", "Receives the copy, verifies it, examines it, and accepts or refuses "
                                            "custody.", "Member, runs a peer"],
        ["Investigating authority", "Receives the evidence if a case is referred (the FBI is a U.S. example).",
         "Later member, read access per case"],
        ["Cloud or IT provider", "May supply logs or exports from hosted systems.", "Off-ledger supplier"],
        ["Outside counsel, cyber insurer", "Review the custody record when advising or settling a claim.",
         "Off-ledger readers of exported history"],
    ], widths=[4.2, 8.2, 4.0], caption="Organizations in the business network.")
    r.p("The prototype implements the company-to-laboratory scenario. The two organizations run one peer each "
        "and share a four-node ordering service.")

    r.h1("Provenance")
    r.p("Provenance here means being able to trace each evidence copy back to its acquisition and through every "
        "transfer. The ledger records:")
    r.bullets([
        "**Origin.** Evidence ID, case reference, source device, acquisition time, and the collecting responder "
        "as identified by an enrollment certificate.",
        "**Integrity.** A sealed commitment to the image's SHA-256 digest. The digest is revealed only when the "
        "laboratory proves it holds a matching file.",
        "**Procedure.** Four acquisition steps, each signed by the assigned responder. A different person, the "
        "response lead, approves the same checklist bytes before any transfer.",
        "**Movement.** Who proposed each transfer, when, and to whom. Who accepted or refused it, and why.",
    ])
    r.p("The image and the detailed checklist stay in restricted storage. The ledger keeps digests and signed "
        "events, so no evidence content is replicated.")

    r.h1("Finality")
    r.p("Custody changes only when the laboratory's acceptance commits as a valid transaction. Until then, the "
        "company stays the custodian of record, even with a transfer pending.")
    r.p("Fabric gives deterministic finality. Once a block is ordered and the peers have validated it, the "
        "transaction cannot be reverted, and there are no forks or probabilistic confirmations to wait for. A "
        "refused transfer is final in the same way: the refusal, its coded reason and the digest the laboratory "
        "computed are committed, so a failed verification can never quietly disappear from the record.")
    r.figure(FIGURES / "states.png", "Custody states. Every arrow is a committed transaction.", width=16)

    r.h1("References")
    for source in ("NIST SP 800-86, Guide to Integrating Forensic Techniques into Incident Response (2006).",
                   "NIST IR 8387, Digital Evidence Preservation: Considerations for Evidence Handlers (2022).",
                   "ISO/IEC 27037:2012, Guidelines for identification, collection, acquisition and preservation of "
                   "digital evidence.",
                   "Hyperledger Fabric documentation, release 3.1."):
        r.p(source, size=9)
    r.save(OUT / "Deliverable 1 - Application Description.docx")


def d2():
    r = Report("Digital Evidence Chain of Custody", "Deliverable 2 | Participants, Assets, and Blockchain Type")
    r.p("The application records the custody of forensic disk images exchanged during an incident "
        "investigation. Each registered copy has its own history, and a smart contract enforces who may do what "
        "at each step.")

    r.h1("Participants and roles")
    r.p("People act through individual X.509 identities issued by their own organization's certificate "
        "authority. The role is an attribute inside the certificate (`custody.role`). It is not inferred from a "
        "user name, and the contract refuses any role issued by the wrong organization's CA.")
    r.table(["Participant", "Organization", "Role on the ledger"], [
        ["Responder", "Affected company", "Registers the evidence, signs the acquisition steps assigned to them "
                                          "(device identification, write protection, imaging, hash "
                                          "verification), and finalizes the checklist."],
        ["Response lead", "Affected company", "Approves the exact checklist the responder finalized (never their "
                                              "own), proposes the transfer, and can withdraw an unanswered one."],
        ["Lab examiner", "Forensic laboratory", "Opens the sealed digest with the delivered file, then accepts "
                                                "custody or commits a coded refusal."],
        ["Investigating authority", "Later member (design only)", "Would become a case party when a transfer to it is proposed, "
                                                    "then verify and accept like the laboratory. Not in the prototype."],
        ["Peer administrators", "Each organization", "Run their organization's peer and endorse every custody "
                                                     "transaction. They cannot write one alone."],
    ], widths=[3.4, 3.4, 9.6], caption="Participants and their roles.")

    r.h1("Assets and attributes")
    r.table(["Asset", "Attributes"], [
        ["Evidence record (the asset)", "Evidence ID, case reference, source device, acquisition time, "
                                        "collector, image commitment `SHA-256(seal:digest)`, seal digest, "
                                        "current custodian, pending recipient, case parties, status, event count; "
                                        "after acceptance, the verified image digest and seal."],
        ["Acquisition checklist", "Version, evidence ID, source device, image commitment, the signed steps with "
                                  "actors and times, and procedure notes. Only its SHA-256 digest is on the "
                                  "ledger; the contract checks the full document when it is finalized and "
                                  "approved."],
        ["Custody event", "Sequence number, kind (registered, step-signed, finalized, approved, proposed, accepted, "
                          "rejected, cancelled), transaction ID, time, actor, and detail. Events are never "
                          "updated, only appended."],
    ], widths=[4.0, 12.4], caption="Assets recorded on the ledger.")

    r.h1("Blockchain type: federated (consortium)")
    r.p("The network is permissioned and federated. A small, known group of organizations governs membership "
        "and validates transactions together.")
    r.bullets([
        "**Not public.** Case references and custody patterns are sensitive. Anonymous participants are "
        "unacceptable as evidence handlers, and a public chain would expose metadata and charge a fee for every "
        "step.",
        "**Not private (single owner).** If the company ran the ledger alone, the laboratory and a court would "
        "have to trust the company's database, which is the problem we started with.",
        "**Federated.** Each organization runs its own peer and its own CA. Every write needs both organizations' "
        "endorsements, and the ordering service is Byzantine fault tolerant, so no single member can forge or "
        "suppress history.",
    ])
    r.p("Evidence files stay off chain. A case's records can be read only by its parties, and new members such "
        "as an investigating authority join through a channel configuration update signed by the existing "
        "members.")
    r.figure(FIGURES / "architecture.png", "Federated network: two organizations, each with its own CA and peer, "
                                           "sharing a four-node SmartBFT ordering service.", width=16)
    r.save(OUT / "Deliverable 2 - Participants, Assets, and Blockchain Type.docx")


if __name__ == "__main__":
    d1()
    d2()
