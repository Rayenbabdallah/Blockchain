# Digital Evidence Chain of Custody

A course prototype on Hyperledger Fabric 3.1.5 that records the handoff of a
forensic disk image from an affected company (Org1MSP) to an independent
forensic laboratory (Org2MSP).

The company responder registers the image and signs four acquisition steps,
then finalizes a checklist manifest. The response lead approves that same
manifest and proposes the transfer. The laboratory examiner opens a sealed
commitment with the delivered file and either accepts custody or commits a
coded rejection. Each step is a custody event that both organizations endorse.

The repository holds two releases of the contract and client:

| Release | Source | Channel | Ordering | Contract |
| --- | --- | --- | --- | --- |
| Pre-audit | git tag `pre-audit` | `custody-before` | 1 Raft node | v1.0 |
| Post-audit | working tree | `custody-post` | 4 SmartBFT nodes (f = 1) | v2.0 |

Both channels run on the same local network. The first ordering node serves
both the Raft channel and the SmartBFT channel, so one start-up brings up both
releases side by side and the evaluation compares them on the same hardware.

## What the audit changed

| ID | Finding in the pre-audit release | Post-audit control |
| --- | --- | --- |
| F01 | Checklist bytes were never checked against the evidence | Manifest passed as transient data and validated on chain against the record and the signed steps; the digest is computed on chain |
| P07 | Checklist JSON could be read two ways | Strict decoding: no duplicate keys, no unknown fields, no trailing data, 64 KiB limit |
| F04 | Acquisition time could be in the future | Rejected if later than the proposal timestamp |
| P01 | A failed hash check left no ledger record | `RejectTransfer` commits a coded reason and the hash the lab computed; `CancelTransfer` lets the lead withdraw |
| P05 | The lab could copy the digest from the ledger (oracle problem) | Only `SHA-256(seal:digest)` and `SHA-256(seal)` are on chain until acceptance; the seal travels with the file |
| P06 | Any channel member could read any case | Reads limited to the case's parties; the lab joins when a transfer is proposed |
| P02 | Endorsement policy inherited from the channel default | Explicit `AND('Org1MSP.peer','Org2MSP.peer')` plus a key-level policy on every case record and event |
| P03 | Roles came from certificate common names | Roles come from the Fabric CA attribute `custody.role` in the enrollment certificate and must match the issuing organization |
| P04 | One Raft ordering node: a single point of failure | Four SmartBFT nodes; the service keeps ordering with one node down or misbehaving |
| F06 | Plaintext chaincode service | Mutual TLS between each peer and its own organization's chaincode service |
| F02, F03 | Lost transaction IDs; non-resumable set-up | Kept from the earlier fix: `status` reconciles by transaction ID and set-up resumes |

[audit/disposition.md](audit/disposition.md) gives each finding's verification
evidence. `results/security.json` holds the same attacks run against both
releases.

## Local setup

Requirements: Docker Desktop with Linux containers, Python 3.11+ with PyYAML
and `cryptography`, Go 1.26+, and an amd64 host. All ports are bound to
loopback. Every credential is a local test value for the synthetic case.

    python scripts/network.py up                       # peers, first orderer
    python scripts/network.py orderers                 # orderer2-4 for SmartBFT
    python scripts/network.py ca                       # Fabric CA, enroll staff with custody.role
    python scripts/network.py channel --channel custody-before --consensus raft
    python scripts/network.py deploy  --channel custody-before --version 1.0 --ref pre-audit
    python scripts/network.py channel --channel custody-post --consensus bft
    python scripts/network.py deploy  --channel custody-post --version 2.0

`ca` runs each organization's Fabric CA on the root already in its MSP, then
registers and enrolls five identities:

| Identity | Organization | custody.role | Purpose |
| --- | --- | --- | --- |
| responder | Org1 | responder | Registers, signs steps, finalizes |
| lead | Org1 | response-lead | Approves, proposes, cancels |
| examiner | Org2 | lab-examiner | Accepts or rejects |
| unassigned | Org1 | none | Must be refused |
| impostor | Org2 | responder | Company role from the lab CA; must be refused |

Each key store sits in its own directory under `.fabric/identities`. The CA
runs from the `hyperledger/fabric-ca` image when available, otherwise from the
release binaries in `.fabric/tools/fabric-ca/bin`.

## Evaluation

Run these one at a time, since the timings share one host:

    python scripts/replay.py --channel custody-before --profile pre  --runs 10 --output results/pre-audit.json
    python scripts/replay.py --channel custody-post   --profile post --runs 10 --start 301 --output results/post-audit.json
    python scripts/security.py      # attack matrix, both releases  -> results/security.json
    python scripts/performance.py   # concurrency sweep 1/4/8/16    -> results/performance.json
    python scripts/faults.py        # peer and orderer failures     -> results/faults.json

The contract unit tests need neither Docker nor a network:

    cd chaincode && go test ./...

The replay records transaction IDs, blocks, per-phase latency (endorse, order,
commit wait), expected refusals, and the history each organization sees.
Sequential latency is dominated by the 2 s batch window on both channels, so
`performance.py` runs concurrent handoffs to measure throughput and block
filling.

## Client

`bin/custody-tool` (built from `client/`) wraps the Fabric Gateway API:

    custody-tool -role responder register ID CASE DEVICE IMAGE ACQUIRED SEAL_OUT
    custody-tool -role responder sign-step ID STEP RESULT
    custody-tool -role responder manifest ID NOTES MANIFEST_OUT
    custody-tool -role responder finalize ID MANIFEST
    custody-tool -role response-lead approve ID MANIFEST
    custody-tool -role response-lead propose ID
    custody-tool -role lab-examiner accept ID IMAGE SEAL
    custody-tool -role lab-examiner reject ID IMAGE SEAL REASON
    custody-tool -role response-lead cancel ID
    custody-tool read ID | history ID | status TXID

`register` writes a random 32-byte seal to `SEAL_OUT` before submitting. The
seal leaves the company with the image and is never written to the ledger
before acceptance. Add `-legacy` to drive the pre-audit release.

## Browser demo

    python scripts/web_demo.py

Open http://127.0.0.1:8765. Recorded results load at once. With the network
running, **Run live comparison** commits a fresh case on both channels.

## Limits

- Confidentiality: the image and detailed notes stay off chain. Case records
  are hidden from non-parties at the contract level, but every peer on the
  channel still stores the blocks. A production system would use private data
  collections or a channel per case.
- Time: acquisition and step times are client assertions bounded by the
  proposal timestamp. Ledger order comes from the block sequence.
- Oracle: the seal proves the lab held a file matching the registered digest
  when it signed. It cannot prove how the image was acquired, or that the
  physical media is genuine.
- Key custody: the roles have separate key stores, but they share one
  classroom host. Production needs HSMs or smart cards held by each person.
- Scale: one peer per organization and four orderers on one machine. The
  SmartBFT fault-tolerance figures describe node crashes, not a geographically
  distributed deployment.
