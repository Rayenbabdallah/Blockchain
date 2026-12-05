# Three AI-assisted source reviews

Three language models each reviewed the frozen pre-audit source (commit
`c0885473cb43a36d704ec1da9e6656f43e0a8e1e`, tag `pre-audit`) using the scope in
[review-instructions.md](review-instructions.md). These are AI-assisted
static reviews, not reviews by an external audit firm. Each model worked
separately from the same instructions. The team checked every finding against
the source and reproduced it on the running network before accepting it
([disposition.md](disposition.md)).

A second review of the pre-audit design added findings P01 to P07. It
covered identity, endorsement, consensus, data exposure and verification
semantics, and it is also AI-assisted. These findings are listed in the
disposition.

## gpt-6.2-astra

| ID | Severity | Finding and recommendation |
| --- | --- | --- |
| A1 | Medium | The responder signs individual steps, while the lead supplies the first checklist digest. Make the responder finalize the complete checklist and have the lead approve that same digest. |
| A2 | Medium | The client loses the useful transaction ID when commit status is unavailable. Report the ID and let the operator reconcile before retrying. |
| A3 | Medium | A partial channel join strands the genesis artifact and a rerun halts. Validate and reuse the original block and join only missing members. |
| A4 | Low | Registration accepts logically future acquisition times. Compare the claimed acquisition time with the signed proposal time and label its origin accurately. |

The reviewer also identified co-located credentials, a shared plaintext
internal chaincode service, and the assurance limits of digest equality.

## gpt-6.2-sol

| ID | Severity | Finding and recommendation |
| --- | --- | --- |
| S1 | High | The checklist file is hashed without validating its relationship to the evidence, image digest, or signed steps. Validate a versioned manifest against ledger state and bind approval to its commitment. |
| S2 | High for a shared-workspace separation claim | The same local workspace holds the signing enrollment of every role. Use independently controlled stores for a real deployment and label the shared-host demonstration accordingly. |
| S3 | Medium | Digest equality records an examiner assertion. The workflow also needs independently performed verification and a receipt bound to the transfer; describe the assurance that the ledger supplies. |
| S4 | Medium | Distinguish unknown commit outcome from an invalid commit, preserve the transaction ID, and support reconciliation. |
| S5 | Medium | Repeated bootstrap or deployment after a partial failure can halt on an existing block or container. Verify existing resources and continue only incomplete stages. |
| S6 | Low | Acquisition time is accepted by syntax. Treat proposal timestamps as client assertions and retain committed ordering information. |

The reviewer confirmed role checks, duplicate step rejection, the pending
custodian rule, both organization boundaries in application logic, and atomic
state and event writes by inspection.

## gpt-6.1-terra

| ID | Severity | Finding and recommendation |
| --- | --- | --- |
| T1 | High | The signed ledger steps and off-chain checklist digest can describe different acquisitions. Define an evidence-bound checklist manifest and verify its content against the signed step records. |
| T2 | Medium | A commit-status timeout discards information needed for reconciliation. Report the transaction ID and explicitly mark the outcome as unknown. |
| T3 | Medium | The receiver's signed digest establishes their attestation. Actual receipt and independent hashing depend on operational controls and separately controlled evidence handling. |

The reviewer also identified shared-host credentials, fixture certificate
mapping, internal transport assumptions, and limits on the trustworthiness of
proposal time.
