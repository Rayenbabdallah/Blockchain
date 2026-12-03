# Audit disposition and verification

The three static reviews used the frozen pre-audit code at
`c0885473cb43a36d704ec1da9e6656f43e0a8e1e` and independently rechecked
the remediated source at `23e19da03368cdedf711c1ca061166210a892555`.
Findings below consolidate overlapping observations from
[the individual reviews](independent-reviews.md).

| ID | Classification | Change and verification |
| --- | --- | --- |
| F01 | High, mitigated | `verifiedManifest` checks the evidence ID, source device, image digest, version, and signed steps. `FinalizeChecklist` pins the assigned responder's digest. `ApproveChecklist` requires a separate role and the same digest. The measured post-audit run rejected five unrelated manifests and five changed checklist revisions. The full file is validated by the supplied client, while the contract enforces digest agreement between signing roles. Human review remains a procedural control. |
| F02 | Medium, addressed | The client retains the transaction ID when submission or commit status is unknown. The `status` command queries a peer for its committed validation result. It returned VALID for all five measured post-audit acceptances. The error path was rechecked in source. An unavailable result at a peer leaves the outcome unconfirmed. |
| F03 | Medium, addressed for sequential local retry | Bootstrap validates the existing block and rejoins only missing members. Deployment checks the existing service, its installed binary and package, and the current chaincode definition before resuming. An initial join produced a trust-name error after writing a genesis block. Recovery used the existing block. A repeat deployment on the final audited channel preserved the already committed lab custody record. Local bootstrap assumes a trusted genesis file and one operator at a time. |
| F04 | Low, addressed | Acquisition time must precede or equal the signed registration proposal time. Five future dates were rejected. Committed sequence and block data establish ledger ordering. The two time values are client assertions. |
| F05 | Retained assurance limit | The supplied lab client hashes the received file and signs acceptance. The ledger records the examiner's digest attestation and the final transaction result. Verification of physical receipt and the examiner's procedure depends on operational evidence-handling controls. |
| F06 | Retained deployment limit | Separate X.509 credentials and role checks operate on a shared classroom host. Independent custody of keys, authenticated internal chaincode transport, and case-level visibility policies are production requirements. |

## Recheck conclusions

- **gpt-6.2-astra** confirmed digest agreement across separate roles, the
  transaction ID and lookup path, recoverable channel joins, and the
  relative chronology guard.
- **gpt-6.2-sol** confirmed the client manifest checks and ledger digest
  agreement, commit reconciliation, improved setup retries, and relative
  chronology. The reviewer recommended clean source extraction for the
  final tagged build. The deployment script now extracts each selected
  source snapshot into a fresh directory.
- **gpt-6.1-terra** confirmed that the supported client validates the
  manifest and that the two roles attest the same digest. The reviewer
  identified the client-side boundary of semantic validation and the
  operational limits of signed receipts. Commit lookup was confirmed by
  inspection and then measured on Fabric.

## Recorded evidence

- [Pre-audit run](../results/pre-audit.json) has five completed cases on
  `custody-before`.
- [Post-audit run](../results/post-audit.json) has five completed cases on
  `custody-after-eval`, with 15 additional audit-specific rejections
  and five successful acceptance transaction lookups.

A preliminary post-audit batch ended after a transient read timeout. The
final five-case batch ran from a fresh channel. The replay can retry
transient read-only requests, while an uncertain write is reconciled by
transaction ID.
