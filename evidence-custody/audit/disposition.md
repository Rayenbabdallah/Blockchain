# Audit disposition and verification

Pre-audit: git tag `pre-audit` (contract v1.0, channel `custody-before`, one Raft node).
Post-audit: working tree (contract v2.0, channel `custody-post`, four SmartBFT nodes).
Findings F01 to F06 come from the three AI-assisted reviews in [independent-reviews.md](independent-reviews.md).
P01 to P07 come from a second review of the design. Every finding was turned into an attack on the
live pre-audit channel and the same attack was re-run on the post-audit channel
(`scripts/security.py`, run `06525DE`, [results/security.json](../results/security.json)).

Result: pre-audit resisted 3 of 11 attacks, post-audit 11 of 11.

| ID | Severity | Finding | Fix | Pre-audit outcome | Post-audit outcome |
| --- | --- | --- | --- | --- | --- |
| F01 | High | Checklist not bound to the evidence | `FinalizeChecklist` takes the manifest as transient data, parses it strictly, checks evidence ID, device, commitment and every signed step, and computes the digest on chain. `ApproveChecklist` requires a different person and the same bytes. | exploited: committed VALID in block 169 | resisted: refused at endorsement: checklist references differ from the registered evidence |
| P07 | Medium | Checklist bytes can be read two ways | Duplicate keys, unknown fields and trailing data are refused; 64 KiB limit. | exploited: committed VALID in block 175 | resisted: refused at endorsement: invalid checklist manifest: duplicate manifest field "evidenceId" |
| F04 | Low | Future acquisition time | Acquisition time must not be later than the proposal timestamp. | exploited: committed VALID in block 176 | resisted: refused at endorsement: acquisition time cannot be after registration proposal time |
| P01 | High | Failed verification leaves no record | `RejectTransfer` commits a coded reason and the computed digest; a contradictory hash-mismatch rejection is refused. | exploited: no ledger record: refused at endorsement: received image hash differs from the registered hash | resisted: recorded as transfer-rejected in the custody history |
| P01B | Medium | Pending transfer cannot be withdrawn | `CancelTransfer` by the response lead returns the record to approved. | exploited: transfer stays pending: refused at endorsement: Function CancelTransfer not found in contract CustodyContract | resisted: withdrawn; status approved |
| P05 | High | Acceptance without the file (oracle problem) | Only `SHA-256(seal:digest)` and `SHA-256(seal)` are registered; the seal travels with the file. | exploited: committed VALID in block 198 | resisted: refused at endorsement: the transfer seal does not belong to this evidence |
| P06 | Medium | Case readable by non-parties | `GetEvidence` and `GetHistory` require the caller's organization to be a case party. | exploited: record returned to the laboratory | resisted: refused at endorsement: Org2MSP is not a party to evidence SEC-06525DE-P06 |
| P02 | High | Endorsement policy implicit | Explicit `AND('Org1MSP.peer','Org2MSP.peer')` at deployment plus a key-level policy on every record and event key. | resisted: invalidated at validation: ENDORSEMENT_POLICY_FAILURE | resisted: invalidated at validation: ENDORSEMENT_POLICY_FAILURE |
| P03A | Medium | Role assignment by certificate name | Role read from the Fabric CA attribute `custody.role` in the enrollment certificate. | resisted: refused at endorsement: identity has no custody role | resisted: refused at endorsement: identity has no custody.role attribute |
| P03B | Medium | Role assignment by certificate name | Each role is bound to one MSP; a laboratory certificate cannot hold a company role. | resisted: refused at endorsement: responder role is required | resisted: refused at endorsement: role "responder" cannot be held by an identity from Org2MSP |
| F06 | Medium | Plaintext chaincode transport | Per-organization chaincode services with mutual TLS; peers present a client certificate from their TLS CA. | exploited: plaintext gRPC accepted | resisted: mutual TLS required: refused (SSLError) |

**Latent findings.** P02 and P03 were resisted by the pre-audit release only because of the current
membership and naming. With two organizations the channel's MAJORITY rule means both, and the
certificate-name list happened to exclude the identities we tried. Both break silently when a third
organization joins or a CA issues a certificate with a matching name, so both were fixed.

## Other findings

| ID | Severity | Finding | Status |
| --- | --- | --- | --- |
| P04 | High | One Raft ordering node: single point of failure and censorship | Fixed: four SmartBFT nodes (f = 1); see [results/faults.json](../results/faults.json) |
| F02 | Medium | Lost transaction ID when commit status is unknown | Fixed: the client keeps the ID and `status` reconciles it; 10 of 10 post-audit acceptances reconciled |
| F03 | Medium | Non-resumable channel join and deployment | Fixed: set-up validates existing blocks and services and resumes |
| F05 | Limit | The ledger records the examiner's attestation, not the physical receipt | Reduced by the sealed commitment (P05); physical handling stays procedural |

## Replay evidence

- Pre-audit replay ([results/pre-audit.json](../results/pre-audit.json)): 10/10 handoffs, 30/30 shared refusals, median commit 2.07 s.
- Post-audit replay ([results/post-audit.json](../results/post-audit.json)): 10/10 handoffs, 30/30 shared refusals, 100/100 post-audit control refusals, 10 committed rejections, median commit 1.98 s.
- Automated scan ([results/scan.json](../results/scan.json)): go vet and the race detector pass on both; 13 unit tests (post-audit only).

## Identity issuance

`python scripts/network.py ca` runs a fabric-ca-server container per organization when the
`hyperledger/fabric-ca` image is present. For the recorded runs the image was not available, so the
script issued the enrollment certificates from each organization's CA key in the same format,
including the attribute extension that Fabric CA writes (OID 1.2.3.4.5.6.7.8.1). The contract reads
the attribute through the standard `cid` library either way.
