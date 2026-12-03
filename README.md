# Digital Evidence Chain of Custody

The course prototype runs one company-to-laboratory handoff on Hyperledger Fabric.
The company responder registers a synthetic image and signs assigned acquisition
steps. The response lead reviews the checklist and proposes the transfer. The lab
examiner signs acceptance after computing the received image's SHA-256 digest.
A successful ledger commit updates custody and preserves the earlier events.

## Local setup

Use Docker Desktop in Linux-container mode on Windows, Python 3.11+, Go 1.26.7+
and an amd64 host. The two local peers and orderer use Fabric 3.1.5. Setup uses a
pinned copy of the official Fabric samples. All peer and orderer ports are
published on loopback. The container network and test credentials are for this
project's synthetic case.

Run from this directory:

    python scripts/network.py up
    python scripts/network.py channel --channel custody
    python scripts/network.py deploy --channel custody --version 1.0
    python scripts/replay.py --channel custody --runs 5 --output results/demo.json

Use a fresh channel name when repeating the full deployment. For another batch
on an existing channel, use a new range of evidence IDs, for example
`--start 101`. The replay records transaction IDs, commit block numbers,
latencies, expected rejection outcomes, and the custody history seen by both
organizations.

## Design

- Company peer (Org1), independent laboratory peer (Org2), and a local single
  Raft orderer. The sample channel requires endorsement by both organizations.
- Separate X.509 enrollments identify the company responder, the company
  response lead, and the lab examiner. The contract applies role and workflow
  checks in addition to organization-level endorsement.
- The file and detailed checklist stay off-chain. The contract stores a coded
  evidence ID, file digest, signed acquisition step entries, checklist digest,
  current custody state, and custody events.
- Synthetic fixture acquisition demonstrates the custody workflow. The
  acquisition procedure itself is reviewed by the response lead.

The investigating authority remains an optional later recipient in the course
design. The prototype implements the company-to-lab scenario. Its ordering
service and test credentials are intentionally limited to classroom deployment.
