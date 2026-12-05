package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/hyperledger/fabric-chaincode-go/v2/pkg/statebased"
	"github.com/hyperledger/fabric-chaincode-go/v2/shim"
	"github.com/hyperledger/fabric-contract-api-go/v2/contractapi"
)

const (
	company = "Org1MSP"
	lab     = "Org2MSP"

	responder = "responder"
	lead      = "response-lead"
	examiner  = "lab-examiner"

	// Fabric CA embeds this enrollment attribute in the X.509 certificate (custody.role=...:ecert).
	roleAttribute = "custody.role"

	collecting = "collecting"
	reviewing  = "awaiting-review"
	approved   = "approved"
	pending    = "pending"
	accepted   = "accepted"
	rejected   = "rejected"

	checklistVersion = "2.0"
	manifestField    = "manifest"
	maxManifestBytes = 64 << 10

	hashMismatch = "hash-mismatch"
)

var evidenceID = regexp.MustCompile(`^[A-Z][A-Z0-9-]{2,39}$`)
var requiredSteps = []string{"identify-device", "write-protection", "image-media", "verify-hash"}

// Coded reasons a recipient can give when refusing a transfer. Free text stays off-chain.
var rejectionReasons = []string{hashMismatch, "media-damaged", "wrong-item"}

// Each custody role can only be held by an identity from the organization that performs it,
// so one organization's CA cannot issue a certificate that acts for the other organization.
var roleOrganization = map[string]string{responder: company, lead: company, examiner: lab}

type CustodyContract struct {
	contractapi.Contract
}

type Staff struct {
	Organization string `json:"organization"`
	ID           string `json:"id"`
	Name         string `json:"name"`
	Role         string `json:"role"`
}

type ChecklistStep struct {
	Step       string `json:"step"`
	Result     string `json:"result"`
	Actor      Staff  `json:"actor"`
	RecordedAt string `json:"recordedAt"`
}

type Evidence struct {
	ID               string          `json:"id"`
	CaseRef          string          `json:"caseRef"`
	SourceDevice     string          `json:"sourceDevice"`
	ImageCommitment  string          `json:"imageCommitment"`
	SealDigest       string          `json:"sealDigest"`
	ImageHash        string          `json:"imageHash"`
	Seal             string          `json:"seal"`
	AcquiredAt       string          `json:"acquiredAt"`
	Collector        Staff           `json:"collector"`
	Steps            []ChecklistStep `json:"steps"`
	ChecklistHash    string          `json:"checklistHash"`
	ChecklistVersion string          `json:"checklistVersion"`
	CurrentCustodian string          `json:"currentCustodian"`
	PendingRecipient string          `json:"pendingRecipient"`
	Parties          []string        `json:"parties"`
	Status           string          `json:"status"`
	EventCount       int             `json:"eventCount"`
}

type CustodyEvent struct {
	Sequence    int    `json:"sequence"`
	Kind        string `json:"kind"`
	Transaction string `json:"transaction"`
	AssertedAt  string `json:"assertedAt"`
	Actor       Staff  `json:"actor"`
	Detail      string `json:"detail"`
}

// Manifest is the off-chain acquisition checklist. It reaches the contract as transient data,
// which endorsing peers read but which is not written to the block.
type Manifest struct {
	Version         string            `json:"version"`
	EvidenceID      string            `json:"evidenceId"`
	SourceDevice    string            `json:"sourceDevice"`
	ImageCommitment string            `json:"imageCommitment"`
	SignedSteps     []ChecklistStep   `json:"signedSteps"`
	ProcedureNotes  map[string]string `json:"procedureNotes"`
}

func caller(ctx contractapi.TransactionContextInterface) (Staff, error) {
	identity := ctx.GetClientIdentity()
	org, err := identity.GetMSPID()
	if err != nil {
		return Staff{}, err
	}
	role, found, err := identity.GetAttributeValue(roleAttribute)
	if err != nil {
		return Staff{}, err
	}
	if !found {
		return Staff{}, fmt.Errorf("identity has no %s attribute", roleAttribute)
	}
	if expected, known := roleOrganization[role]; !known || expected != org {
		return Staff{}, fmt.Errorf("role %q cannot be held by an identity from %s", role, org)
	}
	encoded, err := identity.GetID()
	if err != nil {
		return Staff{}, err
	}
	id, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return Staff{}, err
	}
	cert, err := identity.GetX509Certificate()
	if err != nil || cert == nil {
		return Staff{}, fmt.Errorf("a recognized X.509 enrollment is required")
	}
	return Staff{Organization: org, ID: string(id), Name: cert.Subject.CommonName, Role: role}, nil
}

func requireRole(ctx contractapi.TransactionContextInterface, role string) (Staff, error) {
	staff, err := caller(ctx)
	if err != nil {
		return Staff{}, err
	}
	if staff.Role != role {
		return Staff{}, fmt.Errorf("%s role is required", role)
	}
	return staff, nil
}

// The proposal timestamp is chosen by the submitting client; the ledger's block order is the
// trustworthy sequence. The value is stored as an assertion, not as an independent clock.
func timestamp(ctx contractapi.TransactionContextInterface) (string, error) {
	ts, err := ctx.GetStub().GetTxTimestamp()
	if err != nil {
		return "", err
	}
	return ts.AsTime().UTC().Format(time.RFC3339Nano), nil
}

func digest(value string) (string, error) {
	if len(value) != sha256.Size*2 {
		return "", fmt.Errorf("expected a SHA-256 digest")
	}
	if _, err := hex.DecodeString(value); err != nil {
		return "", fmt.Errorf("expected a hexadecimal SHA-256 digest")
	}
	return strings.ToLower(value), nil
}

func sha(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// commitment hides the image digest on the shared ledger until the recipient, who holds the
// seal delivered with the copy, reveals a digest it computed from the received file.
func commitment(seal, imageHash string) string {
	return sha([]byte(seal + ":" + imageHash))
}

func evidenceKey(ctx contractapi.TransactionContextInterface, id string) (string, error) {
	if !evidenceID.MatchString(id) {
		return "", fmt.Errorf("invalid evidence ID")
	}
	return ctx.GetStub().CreateCompositeKey("evidence", []string{id})
}

func load(ctx contractapi.TransactionContextInterface, id string) (*Evidence, error) {
	key, err := evidenceKey(ctx, id)
	if err != nil {
		return nil, err
	}
	value, err := ctx.GetStub().GetState(key)
	if err != nil {
		return nil, err
	}
	if value == nil {
		return nil, fmt.Errorf("evidence %s was not registered", id)
	}
	var record Evidence
	if err := json.Unmarshal(value, &record); err != nil {
		return nil, err
	}
	return &record, nil
}

// endorsers are both channel organizations plus every organization that has been a party to the
// case. The key-level policy keeps a later channel member from endorsing a case it is not part of.
func endorsers(record *Evidence) []string {
	orgs := []string{company, lab}
	for _, party := range record.Parties {
		if !slices.Contains(orgs, party) {
			orgs = append(orgs, party)
		}
	}
	return orgs
}

func protect(ctx contractapi.TransactionContextInterface, key string, orgs []string) error {
	policy, err := statebased.NewStateEP(nil)
	if err != nil {
		return err
	}
	if err := policy.AddOrgs(statebased.RoleTypePeer, orgs...); err != nil {
		return err
	}
	value, err := policy.Policy()
	if err != nil {
		return err
	}
	return ctx.GetStub().SetStateValidationParameter(key, value)
}

func saveEvent(ctx contractapi.TransactionContextInterface, record *Evidence, actor Staff, kind, detail string) error {
	record.EventCount++
	at, err := timestamp(ctx)
	if err != nil {
		return err
	}
	event := CustodyEvent{
		Sequence: record.EventCount, Kind: kind, Actor: actor,
		Transaction: ctx.GetStub().GetTxID(), AssertedAt: at, Detail: detail,
	}
	eventKey, err := ctx.GetStub().CreateCompositeKey("custody", []string{record.ID, fmt.Sprintf("%06d", event.Sequence)})
	if err != nil {
		return err
	}
	eventData, err := json.Marshal(event)
	if err != nil {
		return err
	}
	if err := ctx.GetStub().PutState(eventKey, eventData); err != nil {
		return err
	}
	key, err := evidenceKey(ctx, record.ID)
	if err != nil {
		return err
	}
	evidenceData, err := json.Marshal(record)
	if err != nil {
		return err
	}
	if err := ctx.GetStub().PutState(key, evidenceData); err != nil {
		return err
	}
	orgs := endorsers(record)
	if err := protect(ctx, eventKey, orgs); err != nil {
		return err
	}
	return protect(ctx, key, orgs)
}

// rejectDuplicateKeys refuses JSON that repeats an object key, which different parsers resolve
// differently and which would let one document show two readers two different values.
func rejectDuplicateKeys(document []byte) error {
	decoder := json.NewDecoder(bytes.NewReader(document))
	var walk func() error
	walk = func() error {
		token, err := decoder.Token()
		if err != nil {
			return err
		}
		switch token {
		case json.Delim('{'):
			seen := map[string]bool{}
			for decoder.More() {
				keyToken, err := decoder.Token()
				if err != nil {
					return err
				}
				key := keyToken.(string)
				if seen[key] {
					return fmt.Errorf("duplicate manifest field %q", key)
				}
				seen[key] = true
				if err := walk(); err != nil {
					return err
				}
			}
			_, err = decoder.Token()
			return err
		case json.Delim('['):
			for decoder.More() {
				if err := walk(); err != nil {
					return err
				}
			}
			_, err = decoder.Token()
			return err
		}
		return nil
	}
	if err := walk(); err != nil {
		return err
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return fmt.Errorf("unexpected data after the manifest")
	}
	return nil
}

// verifiedManifest validates the checklist document against the ledger record on every
// endorsing peer and returns its SHA-256 digest. No client-side check is trusted.
func verifiedManifest(ctx contractapi.TransactionContextInterface, record *Evidence) (string, error) {
	transient, err := ctx.GetStub().GetTransient()
	if err != nil {
		return "", err
	}
	document := transient[manifestField]
	if len(document) == 0 {
		return "", fmt.Errorf("the checklist manifest must be supplied as transient data")
	}
	if len(document) > maxManifestBytes {
		return "", fmt.Errorf("the checklist manifest exceeds %d bytes", maxManifestBytes)
	}
	if err := rejectDuplicateKeys(document); err != nil {
		return "", fmt.Errorf("invalid checklist manifest: %w", err)
	}
	decoder := json.NewDecoder(bytes.NewReader(document))
	decoder.DisallowUnknownFields()
	var manifest Manifest
	if err := decoder.Decode(&manifest); err != nil {
		return "", fmt.Errorf("invalid checklist manifest: %w", err)
	}
	if manifest.Version != checklistVersion {
		return "", fmt.Errorf("unsupported acquisition checklist version")
	}
	if manifest.EvidenceID != record.ID || manifest.SourceDevice != record.SourceDevice ||
		manifest.ImageCommitment != record.ImageCommitment {
		return "", fmt.Errorf("checklist references differ from the registered evidence")
	}
	if !slices.Equal(manifest.SignedSteps, record.Steps) {
		return "", fmt.Errorf("checklist step records differ from the signed ledger entries")
	}
	if len(manifest.ProcedureNotes) != len(requiredSteps) {
		return "", fmt.Errorf("checklist must contain one procedure note per required step")
	}
	for _, step := range requiredSteps {
		if strings.TrimSpace(manifest.ProcedureNotes[step]) == "" {
			return "", fmt.Errorf("checklist procedure note for %s is missing", step)
		}
	}
	return sha(document), nil
}

func (c *CustodyContract) RegisterEvidence(ctx contractapi.TransactionContextInterface, id, caseRef, sourceDevice, imageCommitment, sealDigest, acquiredAt string) error {
	actor, err := requireRole(ctx, responder)
	if err != nil {
		return err
	}
	key, err := evidenceKey(ctx, id)
	if err != nil {
		return err
	}
	existing, err := ctx.GetStub().GetState(key)
	if err != nil {
		return err
	}
	if existing != nil {
		return fmt.Errorf("evidence %s is already registered", id)
	}
	if !evidenceID.MatchString(caseRef) || !evidenceID.MatchString(sourceDevice) {
		return fmt.Errorf("case and source references must be coded identifiers")
	}
	committed, err := digest(imageCommitment)
	if err != nil {
		return err
	}
	seal, err := digest(sealDigest)
	if err != nil {
		return err
	}
	acquired, err := time.Parse(time.RFC3339, acquiredAt)
	if err != nil {
		return fmt.Errorf("acquisition time must be RFC 3339")
	}
	proposalTime, err := ctx.GetStub().GetTxTimestamp()
	if err != nil {
		return err
	}
	if acquired.After(proposalTime.AsTime()) {
		return fmt.Errorf("acquisition time cannot be after registration proposal time")
	}
	record := &Evidence{
		ID: id, CaseRef: caseRef, SourceDevice: sourceDevice, ImageCommitment: committed, SealDigest: seal,
		AcquiredAt: acquired.UTC().Format(time.RFC3339Nano), Collector: actor,
		CurrentCustodian: company, Status: collecting, Steps: []ChecklistStep{}, Parties: []string{company},
	}
	return saveEvent(ctx, record, actor, "registered", "")
}

func (c *CustodyContract) SignChecklistStep(ctx contractapi.TransactionContextInterface, id, step, result string) error {
	actor, err := requireRole(ctx, responder)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != collecting || record.Collector.ID != actor.ID {
		return fmt.Errorf("the assigned responder can sign steps during collection")
	}
	if !slices.Contains(requiredSteps, step) ||
		(result != "complete" && !(step == "write-protection" && result == "not-applicable")) {
		return fmt.Errorf("invalid checklist step or result")
	}
	for _, entry := range record.Steps {
		if entry.Step == step {
			return fmt.Errorf("checklist step %s was already signed", step)
		}
	}
	at, err := timestamp(ctx)
	if err != nil {
		return err
	}
	record.Steps = append(record.Steps, ChecklistStep{Step: step, Result: result, Actor: actor, RecordedAt: at})
	return saveEvent(ctx, record, actor, "step-signed", step)
}

// FinalizeChecklist commits the responder to the exact checklist bytes, which every endorsing
// peer validates against the registered evidence and signed steps.
func (c *CustodyContract) FinalizeChecklist(ctx contractapi.TransactionContextInterface, id string) error {
	actor, err := requireRole(ctx, responder)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != collecting || record.Collector.ID != actor.ID || len(record.Steps) != len(requiredSteps) {
		return fmt.Errorf("the assigned responder must complete all checklist steps before finalizing")
	}
	hash, err := verifiedManifest(ctx, record)
	if err != nil {
		return err
	}
	record.ChecklistHash = hash
	record.ChecklistVersion = checklistVersion
	record.Status = reviewing
	return saveEvent(ctx, record, actor, "checklist-finalized", hash)
}

// ApproveChecklist requires a different person to submit the same bytes the responder finalized.
func (c *CustodyContract) ApproveChecklist(ctx contractapi.TransactionContextInterface, id string) error {
	actor, err := requireRole(ctx, lead)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != reviewing {
		return fmt.Errorf("the acquisition checklist must be complete and finalized for separate review")
	}
	if record.Collector.ID == actor.ID {
		return fmt.Errorf("the reviewer must be a different person from the collector")
	}
	hash, err := verifiedManifest(ctx, record)
	if err != nil {
		return err
	}
	if hash != record.ChecklistHash {
		return fmt.Errorf("reviewed checklist hash differs from the responder's finalized hash")
	}
	record.Status = approved
	return saveEvent(ctx, record, actor, "checklist-approved", hash)
}

func (c *CustodyContract) ProposeTransfer(ctx contractapi.TransactionContextInterface, id string) error {
	actor, err := requireRole(ctx, lead)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	// A rejected transfer leaves custody with the company, which may send a fresh copy.
	if (record.Status != approved && record.Status != rejected) || record.CurrentCustodian != company {
		return fmt.Errorf("the company must hold custody with an approved checklist")
	}
	record.Status = pending
	record.PendingRecipient = lab
	if !slices.Contains(record.Parties, lab) {
		record.Parties = append(record.Parties, lab)
	}
	return saveEvent(ctx, record, actor, "transfer-proposed", "forensic-examination")
}

// openSeal checks that the recipient holds the seal delivered with the copy.
func openSeal(record *Evidence, seal string) error {
	if _, err := digest(seal); err != nil {
		return fmt.Errorf("the transfer seal must be 32 bytes of hexadecimal data")
	}
	if sha([]byte(strings.ToLower(seal))) != record.SealDigest {
		return fmt.Errorf("the transfer seal does not belong to this evidence")
	}
	return nil
}

func pendingForLab(ctx contractapi.TransactionContextInterface, id string) (Staff, *Evidence, error) {
	actor, err := requireRole(ctx, examiner)
	if err != nil {
		return Staff{}, nil, err
	}
	record, err := load(ctx, id)
	if err != nil {
		return Staff{}, nil, err
	}
	if record.Status != pending || record.PendingRecipient != actor.Organization {
		return Staff{}, nil, fmt.Errorf("no pending transfer for the laboratory")
	}
	return actor, record, nil
}

func (c *CustodyContract) AcceptTransfer(ctx contractapi.TransactionContextInterface, id, receivedHash, seal string) error {
	actor, record, err := pendingForLab(ctx, id)
	if err != nil {
		return err
	}
	if err := openSeal(record, seal); err != nil {
		return err
	}
	hash, err := digest(receivedHash)
	if err != nil {
		return err
	}
	seal = strings.ToLower(seal)
	if commitment(seal, hash) != record.ImageCommitment {
		return fmt.Errorf("received image hash differs from the registered hash; record the failed verification with RejectTransfer")
	}
	// The digest and seal become public once the recipient has proven it computed the digest.
	record.ImageHash = hash
	record.Seal = seal
	record.CurrentCustodian = actor.Organization
	record.PendingRecipient = ""
	record.Status = accepted
	return saveEvent(ctx, record, actor, "transfer-accepted", hash)
}

// RejectTransfer commits the recipient's refusal, including a failed hash verification, so
// that the event becomes part of the custody history instead of an unrecorded endorsement error.
// Custody stays with the sender and the pending transfer is closed.
func (c *CustodyContract) RejectTransfer(ctx contractapi.TransactionContextInterface, id, receivedHash, seal, reason string) error {
	actor, record, err := pendingForLab(ctx, id)
	if err != nil {
		return err
	}
	if err := openSeal(record, seal); err != nil {
		return err
	}
	hash, err := digest(receivedHash)
	if err != nil {
		return err
	}
	if !slices.Contains(rejectionReasons, reason) {
		return fmt.Errorf("rejection reason must be one of %s", strings.Join(rejectionReasons, ", "))
	}
	if reason == hashMismatch && commitment(strings.ToLower(seal), hash) == record.ImageCommitment {
		return fmt.Errorf("received hash matches the registered hash; accept the transfer or give another reason")
	}
	record.PendingRecipient = ""
	record.Status = rejected
	return saveEvent(ctx, record, actor, "transfer-rejected", fmt.Sprintf("reason=%s received=%s", reason, hash))
}

// CancelTransfer lets the response lead withdraw a transfer the recipient has not answered,
// so a pending handoff cannot remain open indefinitely.
func (c *CustodyContract) CancelTransfer(ctx contractapi.TransactionContextInterface, id string) error {
	actor, err := requireRole(ctx, lead)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != pending || record.CurrentCustodian != company {
		return fmt.Errorf("no pending company transfer to cancel")
	}
	recipient := record.PendingRecipient
	record.PendingRecipient = ""
	record.Status = approved
	return saveEvent(ctx, record, actor, "transfer-cancelled", recipient)
}

// Reads are limited to organizations that are parties to the case. Peer administrators of
// every channel member can still read world state directly; see the README on confidentiality.
func readable(ctx contractapi.TransactionContextInterface, id string) (*Evidence, error) {
	staff, err := caller(ctx)
	if err != nil {
		return nil, err
	}
	record, err := load(ctx, id)
	if err != nil {
		return nil, err
	}
	if !slices.Contains(record.Parties, staff.Organization) {
		return nil, fmt.Errorf("%s is not a party to evidence %s", staff.Organization, id)
	}
	return record, nil
}

func (c *CustodyContract) GetEvidence(ctx contractapi.TransactionContextInterface, id string) (*Evidence, error) {
	return readable(ctx, id)
}

func (c *CustodyContract) GetHistory(ctx contractapi.TransactionContextInterface, id string) ([]CustodyEvent, error) {
	if _, err := readable(ctx, id); err != nil {
		return nil, err
	}
	iterator, err := ctx.GetStub().GetStateByPartialCompositeKey("custody", []string{id})
	if err != nil {
		return nil, err
	}
	defer iterator.Close()
	history := []CustodyEvent{}
	for iterator.HasNext() {
		item, err := iterator.Next()
		if err != nil {
			return nil, err
		}
		var event CustodyEvent
		if err := json.Unmarshal(item.Value, &event); err != nil {
			return nil, err
		}
		history = append(history, event)
	}
	return history, nil
}

// serverTLS loads the chaincode service's TLS key pair and the CA certificates that peers'
// client certificates must chain to. The peer-to-chaincode connection is mutually authenticated.
func serverTLS() (shim.TLSProperties, error) {
	files := map[string]string{}
	for _, name := range []string{"CHAINCODE_TLS_KEY", "CHAINCODE_TLS_CERT", "CHAINCODE_CLIENT_CA"} {
		path := os.Getenv(name)
		if path == "" {
			return shim.TLSProperties{}, fmt.Errorf("%s is required: the chaincode service only accepts mutually authenticated TLS", name)
		}
		files[name] = path
	}
	key, err := os.ReadFile(files["CHAINCODE_TLS_KEY"])
	if err != nil {
		return shim.TLSProperties{}, err
	}
	cert, err := os.ReadFile(files["CHAINCODE_TLS_CERT"])
	if err != nil {
		return shim.TLSProperties{}, err
	}
	clientCAs, err := os.ReadFile(files["CHAINCODE_CLIENT_CA"])
	if err != nil {
		return shim.TLSProperties{}, err
	}
	return shim.TLSProperties{Key: key, Cert: cert, ClientCACerts: clientCAs}, nil
}

func main() {
	packageID := os.Getenv("CHAINCODE_ID")
	if packageID == "" {
		log.Fatal("CHAINCODE_ID is required")
	}
	tls, err := serverTLS()
	if err != nil {
		log.Fatal(err)
	}
	chaincode, err := contractapi.NewChaincode(&CustodyContract{})
	if err != nil {
		log.Fatal(err)
	}
	server := shim.ChaincodeServer{CCID: packageID, Address: "0.0.0.0:9999", CC: chaincode, TLSProps: tls}
	if err := server.Start(); err != nil {
		log.Fatal(err)
	}
}
