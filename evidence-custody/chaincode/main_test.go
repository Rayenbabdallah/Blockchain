package main

import (
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"slices"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/hyperledger/fabric-chaincode-go/v2/pkg/cid"
	"github.com/hyperledger/fabric-chaincode-go/v2/pkg/statebased"
	"github.com/hyperledger/fabric-chaincode-go/v2/shim"
	"github.com/hyperledger/fabric-protos-go-apiv2/ledger/queryresult"
	"google.golang.org/protobuf/types/known/timestamppb"
)

// ledger is committed world state. Each call runs as one transaction whose writes are applied
// only when the contract returns no error, as Fabric discards a failed proposal.
type ledger struct {
	state    map[string][]byte
	policies map[string][]byte
	clock    time.Time
	txs      int
}

type fakeStub struct {
	shim.ChaincodeStubInterface
	committed map[string][]byte
	writes    map[string][]byte
	policies  map[string][]byte
	transient map[string][]byte
	txID      string
	at        time.Time
}

func (s *fakeStub) GetState(key string) ([]byte, error) { return s.committed[key], nil }
func (s *fakeStub) PutState(key string, value []byte) error {
	s.writes[key] = value
	return nil
}
func (s *fakeStub) SetStateValidationParameter(key string, policy []byte) error {
	s.policies[key] = policy
	return nil
}
func (s *fakeStub) CreateCompositeKey(objectType string, attributes []string) (string, error) {
	return shim.CreateCompositeKey(objectType, attributes)
}
func (s *fakeStub) GetTransient() (map[string][]byte, error) { return s.transient, nil }
func (s *fakeStub) GetTxID() string                          { return s.txID }
func (s *fakeStub) GetTxTimestamp() (*timestamppb.Timestamp, error) {
	return timestamppb.New(s.at), nil
}
func (s *fakeStub) GetStateByPartialCompositeKey(objectType string, keys []string) (shim.StateQueryIteratorInterface, error) {
	prefix, err := shim.CreateCompositeKey(objectType, keys)
	if err != nil {
		return nil, err
	}
	var matches []string
	for key := range s.committed {
		if strings.HasPrefix(key, prefix) {
			matches = append(matches, key)
		}
	}
	sort.Strings(matches)
	it := &iterator{}
	for _, key := range matches {
		it.items = append(it.items, &queryresult.KV{Key: key, Value: s.committed[key]})
	}
	return it, nil
}

type iterator struct{ items []*queryresult.KV }

func (i *iterator) HasNext() bool { return len(i.items) > 0 }
func (i *iterator) Close() error  { return nil }
func (i *iterator) Next() (*queryresult.KV, error) {
	item := i.items[0]
	i.items = i.items[1:]
	return item, nil
}

// fakeIdentity mimics an enrollment certificate issued by an organization's Fabric CA.
type fakeIdentity struct {
	cid.ClientIdentity
	msp, name, issuer, role string
}

func (f fakeIdentity) GetMSPID() (string, error) { return f.msp, nil }
func (f fakeIdentity) GetX509Certificate() (*x509.Certificate, error) {
	return &x509.Certificate{Subject: pkix.Name{CommonName: f.name}}, nil
}
func (f fakeIdentity) GetID() (string, error) {
	id := fmt.Sprintf("x509::CN=%s::CN=%s", f.name, f.issuer)
	return base64.StdEncoding.EncodeToString([]byte(id)), nil
}
func (f fakeIdentity) GetAttributeValue(name string) (string, bool, error) {
	if name != roleAttribute || f.role == "" {
		return "", false, nil
	}
	return f.role, true, nil
}

type fakeContext struct {
	stub     *fakeStub
	identity fakeIdentity
}

func (c fakeContext) GetStub() shim.ChaincodeStubInterface  { return c.stub }
func (c fakeContext) GetClientIdentity() cid.ClientIdentity { return c.identity }

var (
	alice  = fakeIdentity{msp: company, name: "alice", issuer: "ca.org1.example.com", role: responder}
	bob    = fakeIdentity{msp: company, name: "bob", issuer: "ca.org1.example.com", role: lead}
	carol  = fakeIdentity{msp: lab, name: "carol", issuer: "ca.org2.example.com", role: examiner}
	nobody = fakeIdentity{msp: company, name: "dave", issuer: "ca.org1.example.com"}
)

func (l *ledger) as(who fakeIdentity, transient map[string][]byte, call func(*CustodyContract, fakeContext) error) error {
	l.txs++
	l.clock = l.clock.Add(time.Second)
	stub := &fakeStub{committed: l.state, writes: map[string][]byte{}, policies: map[string][]byte{},
		transient: transient, txID: fmt.Sprintf("tx-%03d", l.txs), at: l.clock}
	if err := call(&CustodyContract{}, fakeContext{stub: stub, identity: who}); err != nil {
		return err
	}
	for key, value := range stub.writes {
		l.state[key] = value
	}
	for key, value := range stub.policies {
		l.policies[key] = value
	}
	return nil
}

func (l *ledger) evidence(t *testing.T, who fakeIdentity) *Evidence {
	t.Helper()
	var record *Evidence
	if err := l.as(who, nil, func(c *CustodyContract, ctx fakeContext) (err error) {
		record, err = c.GetEvidence(ctx, id)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	return record
}

func (l *ledger) kinds(t *testing.T) []string {
	t.Helper()
	var history []CustodyEvent
	if err := l.as(alice, nil, func(c *CustodyContract, ctx fakeContext) (err error) {
		history, err = c.GetHistory(ctx, id)
		return err
	}); err != nil {
		t.Fatal(err)
	}
	var kinds []string
	for _, event := range history {
		kinds = append(kinds, event.Kind)
	}
	return kinds
}

var (
	imageHash = sha([]byte("synthetic image"))
	otherHash = sha([]byte("tampered image"))
	seal      = sha([]byte("seal delivered with the copy"))
)

const id = "EVIDENCE-001"

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func refuses(t *testing.T, err error, message string) {
	t.Helper()
	if err == nil || !strings.Contains(err.Error(), message) {
		t.Fatalf("expected an error containing %q, got %v", message, err)
	}
}

func newLedger() *ledger {
	return &ledger{state: map[string][]byte{}, policies: map[string][]byte{},
		clock: time.Date(2026, 1, 1, 10, 0, 0, 0, time.UTC)}
}

func register(l *ledger, who fakeIdentity, evidence, acquired string) error {
	return l.as(who, nil, func(c *CustodyContract, ctx fakeContext) error {
		return c.RegisterEvidence(ctx, evidence, "DEMO-CASE", "DEMO-DEVICE", commitment(seal, imageHash), sha([]byte(seal)), acquired)
	})
}

func signedCase(t *testing.T) *ledger {
	t.Helper()
	l := newLedger()
	must(t, register(l, alice, id, "2026-01-01T09:00:00Z"))
	for _, step := range requiredSteps {
		result := "complete"
		if step == "write-protection" {
			result = "not-applicable"
		}
		must(t, l.as(alice, nil, func(c *CustodyContract, ctx fakeContext) error {
			return c.SignChecklistStep(ctx, id, step, result)
		}))
	}
	return l
}

// manifest builds the checklist document from the ledger record, as the responder's client does.
func manifest(t *testing.T, l *ledger, edit func(map[string]any)) []byte {
	t.Helper()
	record := l.evidence(t, alice)
	notes := map[string]string{}
	for _, step := range requiredSteps {
		notes[step] = "Performed " + step + " on the synthetic fixture."
	}
	document := map[string]any{
		"version": checklistVersion, "evidenceId": record.ID, "sourceDevice": record.SourceDevice,
		"imageCommitment": record.ImageCommitment, "signedSteps": record.Steps, "procedureNotes": notes,
	}
	if edit != nil {
		edit(document)
	}
	data, err := json.MarshalIndent(document, "", "  ")
	must(t, err)
	return data
}

func finalize(document []byte) (map[string][]byte, func(*CustodyContract, fakeContext) error) {
	return map[string][]byte{manifestField: document}, func(c *CustodyContract, ctx fakeContext) error {
		return c.FinalizeChecklist(ctx, id)
	}
}

func approve(c *CustodyContract, ctx fakeContext) error { return c.ApproveChecklist(ctx, id) }
func propose(c *CustodyContract, ctx fakeContext) error { return c.ProposeTransfer(ctx, id) }
func cancel(c *CustodyContract, ctx fakeContext) error  { return c.CancelTransfer(ctx, id) }

func accept(hash, seal string) func(*CustodyContract, fakeContext) error {
	return func(c *CustodyContract, ctx fakeContext) error { return c.AcceptTransfer(ctx, id, hash, seal) }
}

func reject(hash, seal, reason string) func(*CustodyContract, fakeContext) error {
	return func(c *CustodyContract, ctx fakeContext) error { return c.RejectTransfer(ctx, id, hash, seal, reason) }
}

// pendingCase finalizes and approves the checklist and proposes the transfer to the laboratory.
func pendingCase(t *testing.T) *ledger {
	t.Helper()
	l := signedCase(t)
	document := manifest(t, l, nil)
	transient, call := finalize(document)
	must(t, l.as(alice, transient, call))
	must(t, l.as(bob, map[string][]byte{manifestField: document}, approve))
	must(t, l.as(bob, nil, propose))
	return l
}

func TestHandoffCompletes(t *testing.T) {
	l := pendingCase(t)
	must(t, l.as(carol, nil, accept(imageHash, seal)))
	record := l.evidence(t, carol)
	if record.Status != accepted || record.CurrentCustodian != lab || record.ImageHash != imageHash || record.Seal != seal {
		t.Fatalf("unexpected final record %+v", record)
	}
	want := []string{"registered", "step-signed", "step-signed", "step-signed", "step-signed",
		"checklist-finalized", "checklist-approved", "transfer-proposed", "transfer-accepted"}
	if got := l.kinds(t); !slices.Equal(got, want) {
		t.Fatalf("history %v, want %v", got, want)
	}
}

func TestRolesComeFromCertificateAttributes(t *testing.T) {
	l := newLedger()
	refuses(t, register(l, nobody, id, "2026-01-01T09:00:00Z"), "has no custody.role attribute")
	forged := fakeIdentity{msp: lab, name: "mallory", issuer: "ca.org2.example.com", role: responder}
	refuses(t, register(l, forged, id, "2026-01-01T09:00:00Z"), "cannot be held by an identity from Org2MSP")
	unknown := fakeIdentity{msp: company, name: "erin", issuer: "ca.org1.example.com", role: "administrator"}
	refuses(t, register(l, unknown, id, "2026-01-01T09:00:00Z"), "cannot be held")
	refuses(t, register(l, bob, id, "2026-01-01T09:00:00Z"), "responder role is required")
	must(t, register(l, alice, id, "2026-01-01T09:00:00Z"))
}

func TestCollectorCannotApproveOwnChecklist(t *testing.T) {
	l := signedCase(t)
	document := manifest(t, l, nil)
	transient, call := finalize(document)
	must(t, l.as(alice, transient, call))
	// The same enrolled person re-enrolled with the lead attribute keeps the same Fabric identity.
	aliceAsLead := alice
	aliceAsLead.role = lead
	refuses(t, l.as(aliceAsLead, map[string][]byte{manifestField: document}, approve), "different person")
}

func TestManifestIsValidatedOnChain(t *testing.T) {
	l := signedCase(t)
	cases := map[string]struct {
		document []byte
		message  string
	}{
		"missing":          {nil, "transient data"},
		"unrelated":        {manifest(t, l, func(m map[string]any) { m["evidenceId"] = "UNRELATED-EVIDENCE" }), "references differ"},
		"commitment":       {manifest(t, l, func(m map[string]any) { m["imageCommitment"] = otherHash }), "references differ"},
		"steps":            {manifest(t, l, func(m map[string]any) { m["signedSteps"] = []ChecklistStep{} }), "step records differ"},
		"version":          {manifest(t, l, func(m map[string]any) { m["version"] = "1.0" }), "unsupported"},
		"unknown field":    {manifest(t, l, func(m map[string]any) { m["note"] = "extra" }), "unknown field"},
		"missing note":     {manifest(t, l, func(m map[string]any) { delete(m["procedureNotes"].(map[string]string), "image-media") }), "one procedure note"},
		"duplicate key":    {[]byte(`{"version":"2.0","version":"2.0"}`), "duplicate manifest field"},
		"trailing content": {append(manifest(t, l, nil), []byte(" {}")...), "unexpected data"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			transient, call := finalize(tc.document)
			refuses(t, l.as(alice, transient, call), tc.message)
		})
	}
	if record := l.evidence(t, alice); record.Status != collecting {
		t.Fatalf("refused manifests must not change the record, got %s", record.Status)
	}
}

func TestReviewerMustApproveTheSameBytes(t *testing.T) {
	l := signedCase(t)
	document := manifest(t, l, nil)
	transient, call := finalize(document)
	must(t, l.as(alice, transient, call))
	reformatted := manifest(t, l, func(m map[string]any) {
		m["procedureNotes"].(map[string]string)["image-media"] = "A different off-chain revision."
	})
	refuses(t, l.as(bob, map[string][]byte{manifestField: reformatted}, approve), "differs from the responder's finalized hash")
	must(t, l.as(bob, map[string][]byte{manifestField: document}, approve))
}

func TestImageDigestStaysHiddenUntilVerified(t *testing.T) {
	l := pendingCase(t)
	record := l.evidence(t, carol)
	if record.ImageHash != "" || record.Seal != "" || strings.Contains(string(mustJSON(t, record)), imageHash) {
		t.Fatalf("the image digest must not be readable before acceptance: %+v", record)
	}
	refuses(t, l.as(carol, nil, accept(imageHash, otherHash)), "seal does not belong")
}

func mustJSON(t *testing.T, value any) []byte {
	t.Helper()
	data, err := json.Marshal(value)
	must(t, err)
	return data
}

func TestMismatchedAcceptanceChangesNothing(t *testing.T) {
	l := pendingCase(t)
	before := l.evidence(t, carol)
	refuses(t, l.as(carol, nil, accept(otherHash, seal)), "RejectTransfer")
	if after := l.evidence(t, carol); after.Status != pending || after.EventCount != before.EventCount {
		t.Fatalf("a refused acceptance must leave the record unchanged, got %+v", after)
	}
}

func TestFailedVerificationIsRecorded(t *testing.T) {
	l := pendingCase(t)
	must(t, l.as(carol, nil, reject(otherHash, seal, hashMismatch)))
	record := l.evidence(t, carol)
	if record.Status != rejected || record.CurrentCustodian != company || record.PendingRecipient != "" {
		t.Fatalf("rejection must return the case to the company, got %+v", record)
	}
	refuses(t, l.as(carol, nil, accept(imageHash, seal)), "no pending transfer")
	must(t, l.as(bob, nil, propose))
	must(t, l.as(carol, nil, accept(imageHash, seal)))
	want := []string{"transfer-proposed", "transfer-rejected", "transfer-proposed", "transfer-accepted"}
	if got := l.kinds(t); !slices.Equal(got[len(got)-4:], want) {
		t.Fatalf("expected history to end with %v, got %v", want, got)
	}
}

func TestRejectionRules(t *testing.T) {
	l := pendingCase(t)
	refuses(t, l.as(alice, nil, reject(otherHash, seal, hashMismatch)), "lab-examiner role is required")
	refuses(t, l.as(carol, nil, reject(imageHash, seal, hashMismatch)), "received hash matches")
	refuses(t, l.as(carol, nil, reject(otherHash, otherHash, hashMismatch)), "seal does not belong")
	refuses(t, l.as(carol, nil, reject(otherHash, seal, "changed-my-mind")), "rejection reason must be one of")
	refuses(t, l.as(carol, nil, reject("not-a-digest", seal, hashMismatch)), "SHA-256")
	must(t, l.as(carol, nil, reject(imageHash, seal, "media-damaged")))
	refuses(t, l.as(carol, nil, reject(otherHash, seal, hashMismatch)), "no pending transfer")
}

func TestLeadCanCancelUnansweredTransfer(t *testing.T) {
	l := pendingCase(t)
	refuses(t, l.as(alice, nil, cancel), "response-lead role is required")
	refuses(t, l.as(carol, nil, cancel), "response-lead role is required")
	must(t, l.as(bob, nil, cancel))
	if record := l.evidence(t, alice); record.Status != approved || record.PendingRecipient != "" {
		t.Fatalf("cancellation must reopen the approved case, got %+v", record)
	}
	refuses(t, l.as(carol, nil, accept(imageHash, seal)), "no pending transfer")
	refuses(t, l.as(bob, nil, cancel), "no pending company transfer")
	must(t, l.as(bob, nil, propose))
	must(t, l.as(carol, nil, accept(imageHash, seal)))
	refuses(t, l.as(bob, nil, cancel), "no pending company transfer")
}

func TestReadsAreLimitedToCaseParties(t *testing.T) {
	l := signedCase(t)
	refuses(t, l.as(carol, nil, func(c *CustodyContract, ctx fakeContext) error {
		_, err := c.GetEvidence(ctx, id)
		return err
	}), "Org2MSP is not a party")
	l = pendingCase(t)
	if record := l.evidence(t, carol); !slices.Equal(record.Parties, []string{company, lab}) {
		t.Fatalf("the proposed recipient must become a party, got %v", record.Parties)
	}
}

func TestKeysRequireBothOrganizationsToEndorse(t *testing.T) {
	l := pendingCase(t)
	if len(l.policies) == 0 {
		t.Fatal("expected key-level endorsement policies")
	}
	for key, policy := range l.policies {
		ep, err := statebased.NewStateEP(policy)
		must(t, err)
		orgs := ep.ListOrgs()
		sort.Strings(orgs)
		if !slices.Equal(orgs, []string{company, lab}) {
			t.Fatalf("key %q is endorsed by %v", key, orgs)
		}
	}
}

func TestRegistrationChecks(t *testing.T) {
	l := newLedger()
	refuses(t, register(l, alice, id, "2099-01-01T09:00:00Z"), "acquisition time cannot be after")
	refuses(t, register(l, alice, "bad id", "2026-01-01T09:00:00Z"), "invalid evidence ID")
	must(t, register(l, alice, id, "2026-01-01T09:00:00Z"))
	refuses(t, register(l, alice, id, "2026-01-01T09:00:00Z"), "already registered")
	refuses(t, l.as(bob, nil, approve), "finalized for separate review")
}
