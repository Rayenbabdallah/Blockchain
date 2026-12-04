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
    python scripts/network.py channel --channel demo-before
    python scripts/network.py deploy --channel demo-before --version 1.0 --ref pre-audit
    python scripts/replay.py --channel demo-before --profile before --runs 5 --output results/demo-before.json
    python scripts/network.py channel --channel demo-after
    python scripts/network.py deploy --channel demo-after --version 1.1 --ref post-audit
    python scripts/replay.py --channel demo-after --profile after --runs 5 --output results/demo-after.json

Use a fresh channel name when repeating the full deployment. For another batch
on an existing channel, use a new range of evidence IDs, for example
`--start 101`. The replay records transaction IDs, commit block numbers,
latencies, expected rejection outcomes, and the custody history seen by both
organizations. The replay retries transient read-only failures. If a write has
an unknown outcome, consult the transaction status before submitting it again.

## Browser demo

From the repository directory, run:

    python scripts/web_demo.py

Open [the local demo](http://127.0.0.1:8765) in a browser. Recorded evidence is
available as soon as the demo loads. With Docker Desktop and the two Fabric
channels running, select **Run live comparison** to commit a fresh synthetic
case on both releases and view its event history.

The app defaults to the presentation computer's channels, `custody-before`
and `custody-after-eval`. With the fresh channels created above, use:

    python scripts/web_demo.py --before-channel demo-before --after-channel demo-after

Keep the terminal open while presenting. The app listens on the local machine
and uses the same Fabric client as the command-line replay.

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

## Audit and evaluation

- [Independent review reports](audit/independent-reviews.md)
- [Finding disposition and verification](audit/disposition.md)
- [Measured pre-audit run](results/pre-audit.json)
- [Measured post-audit run](results/post-audit.json)

In the audited release, the client checks that the versioned checklist
manifest matches the recorded evidence, image digest, and signed steps. The
responder finalizes the document hash and the lead approves those exact
bytes. The client's status command reconciles a committed transaction by ID.
The post-audit chaincode is demonstrated on a separate channel so that the
baseline chain and its transaction history remain available for comparison.
