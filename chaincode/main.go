package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"regexp"
	"strings"
	"time"

	"github.com/hyperledger/fabric-chaincode-go/v2/shim"
	"github.com/hyperledger/fabric-contract-api-go/v2/contractapi"
)

const (
	company = "Org1MSP"
	lab     = "Org2MSP"

	responder = "responder"
	lead      = "response-lead"
	examiner  = "lab-examiner"

	collecting       = "collecting"
	reviewing        = "awaiting-review"
	approved         = "approved"
	pending          = "pending"
	accepted         = "accepted"
	checklistVersion = "1.0"
)

var evidenceID = regexp.MustCompile(`^[A-Z][A-Z0-9-]{2,39}$`)
var requiredSteps = []string{"identify-device", "write-protection", "image-media", "verify-hash"}

type CustodyContract struct {
	contractapi.Contract
}

type Staff struct {
	Organization string `json:"organization"`
	Identity     string `json:"identity"`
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
	ImageHash        string          `json:"imageHash"`
	AcquiredAt       string          `json:"acquiredAt"`
	Collector        Staff           `json:"collector"`
	Steps            []ChecklistStep `json:"steps"`
	ChecklistHash    string          `json:"checklistHash"`
	ChecklistVersion string          `json:"checklistVersion"`
	CurrentCustodian string          `json:"currentCustodian"`
	PendingRecipient string          `json:"pendingRecipient"`
	Status           string          `json:"status"`
	EventCount       int             `json:"eventCount"`
}

type CustodyEvent struct {
	Sequence    int    `json:"sequence"`
	Kind        string `json:"kind"`
	Transaction string `json:"transaction"`
	RecordedAt  string `json:"recordedAt"`
	Actor       Staff  `json:"actor"`
	Detail      string `json:"detail"`
}

// The demo maps the test network's separately issued end-user certificates to roles.
func caller(ctx contractapi.TransactionContextInterface) (Staff, error) {
	identity := ctx.GetClientIdentity()
	org, err := identity.GetMSPID()
	if err != nil {
		return Staff{}, err
	}
	cert, err := identity.GetX509Certificate()
	if err != nil || cert == nil {
		return Staff{}, fmt.Errorf("a recognized X.509 enrollment is required")
	}

	name := cert.Subject.CommonName
	var role string
	switch {
	case org == company && name == "User1@org1.example.com":
		role = responder
	case org == company && name == "User2@org1.example.com":
		role = lead
	case org == lab && name == "User1@org2.example.com":
		role = examiner
	default:
		return Staff{}, fmt.Errorf("identity has no custody role")
	}
	return Staff{Organization: org, Identity: name, Role: role}, nil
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

func saveEvent(ctx contractapi.TransactionContextInterface, record *Evidence, actor Staff, kind, detail string) error {
	record.EventCount++
	at, err := timestamp(ctx)
	if err != nil {
		return err
	}
	event := CustodyEvent{
		Sequence: record.EventCount, Kind: kind, Actor: actor,
		Transaction: ctx.GetStub().GetTxID(), RecordedAt: at, Detail: detail,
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
	return ctx.GetStub().PutState(key, evidenceData)
}

func (c *CustodyContract) RegisterEvidence(ctx contractapi.TransactionContextInterface, id, caseRef, sourceDevice, imageHash, acquiredAt string) error {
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
	hash, err := digest(imageHash)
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
		ID: id, CaseRef: caseRef, SourceDevice: sourceDevice, ImageHash: hash,
		AcquiredAt: acquired.UTC().Format(time.RFC3339Nano), Collector: actor,
		CurrentCustodian: company, Status: collecting, Steps: []ChecklistStep{},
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
	if record.Status != collecting || record.Collector.Identity != actor.Identity {
		return fmt.Errorf("the assigned responder can sign steps during collection")
	}
	recognized := false
	for _, required := range requiredSteps {
		if step == required {
			recognized = true
			break
		}
	}
	if !recognized || (result != "complete" && !(step == "write-protection" && result == "not-applicable")) {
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

func (c *CustodyContract) FinalizeChecklist(ctx contractapi.TransactionContextInterface, id, version, checklistHash string) error {
	actor, err := requireRole(ctx, responder)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != collecting || record.Collector != actor || len(record.Steps) != len(requiredSteps) {
		return fmt.Errorf("the assigned responder must complete all checklist steps before finalizing")
	}
	if version != checklistVersion {
		return fmt.Errorf("unsupported acquisition checklist version")
	}
	hash, err := digest(checklistHash)
	if err != nil {
		return err
	}
	record.ChecklistHash = hash
	record.ChecklistVersion = version
	record.Status = reviewing
	return saveEvent(ctx, record, actor, "checklist-finalized", hash)
}

func (c *CustodyContract) ApproveChecklist(ctx contractapi.TransactionContextInterface, id, checklistHash string) error {
	actor, err := requireRole(ctx, lead)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != reviewing || record.Collector.Identity == actor.Identity {
		return fmt.Errorf("the acquisition checklist must be complete and finalized for separate review")
	}
	hash, err := digest(checklistHash)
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
	if record.Status != approved || record.CurrentCustodian != company {
		return fmt.Errorf("the company must hold custody with an approved checklist")
	}
	record.Status = pending
	record.PendingRecipient = lab
	return saveEvent(ctx, record, actor, "transfer-proposed", "forensic-examination")
}

func (c *CustodyContract) AcceptTransfer(ctx contractapi.TransactionContextInterface, id, receivedHash string) error {
	actor, err := requireRole(ctx, examiner)
	if err != nil {
		return err
	}
	record, err := load(ctx, id)
	if err != nil {
		return err
	}
	if record.Status != pending || record.PendingRecipient != actor.Organization {
		return fmt.Errorf("no pending transfer for the laboratory")
	}
	hash, err := digest(receivedHash)
	if err != nil {
		return err
	}
	if record.ImageHash != hash {
		return fmt.Errorf("received image hash differs from the registered hash")
	}
	record.CurrentCustodian = actor.Organization
	record.PendingRecipient = ""
	record.Status = accepted
	return saveEvent(ctx, record, actor, "transfer-accepted", hash)
}

func (c *CustodyContract) GetEvidence(ctx contractapi.TransactionContextInterface, id string) (*Evidence, error) {
	if _, err := caller(ctx); err != nil {
		return nil, err
	}
	return load(ctx, id)
}

func (c *CustodyContract) GetHistory(ctx contractapi.TransactionContextInterface, id string) ([]CustodyEvent, error) {
	if _, err := c.GetEvidence(ctx, id); err != nil {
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

func main() {
	packageID := os.Getenv("CHAINCODE_ID")
	if packageID == "" {
		log.Fatal("CHAINCODE_ID is required")
	}
	chaincode, err := contractapi.NewChaincode(&CustodyContract{})
	if err != nil {
		log.Fatal(err)
	}
	server := shim.ChaincodeServer{
		CCID: packageID, Address: "0.0.0.0:9999", CC: chaincode,
		TLSProps: shim.TLSProperties{Disabled: true},
	}
	if err := server.Start(); err != nil {
		log.Fatal(err)
	}
}
