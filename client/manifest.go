package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
)

func digestOf(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// commitment must match the contract: SHA-256 over "<seal>:<image digest>" in lower-case hex.
func commitment(seal, imageHash string) string {
	return digestOf([]byte(seal + ":" + imageHash))
}

// sealFile travels with the evidence copy. The recipient needs it to verify the copy, and it
// lets the ledger hold a commitment instead of a readable image digest.
type sealFile struct {
	EvidenceID string `json:"evidenceId"`
	Seal       string `json:"seal"`
}

func newSeal(path, id string) (string, error) {
	random := make([]byte, 32)
	if _, err := rand.Read(random); err != nil {
		return "", err
	}
	seal := hex.EncodeToString(random)
	data, err := json.MarshalIndent(sealFile{EvidenceID: id, Seal: seal}, "", "  ")
	if err != nil {
		return "", err
	}
	// The seal is written before submission so an uncertain commit can still be reconciled.
	if err := os.WriteFile(path, append(data, '\n'), 0o600); err != nil {
		return "", err
	}
	return seal, nil
}

func readSeal(path, id string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	var seal sealFile
	if err := json.Unmarshal(data, &seal); err != nil {
		return "", err
	}
	if seal.EvidenceID != id {
		return "", fmt.Errorf("seal file belongs to %s, not %s", seal.EvidenceID, id)
	}
	return seal.Seal, nil
}

// buildManifest assembles the checklist document from the ledger record and the responder's
// procedure notes. The contract re-validates every field, so this is a convenience, not a control.
func buildManifest(state []byte, notesPath string) ([]byte, error) {
	var record struct {
		ID              string            `json:"id"`
		SourceDevice    string            `json:"sourceDevice"`
		ImageCommitment string            `json:"imageCommitment"`
		Steps           []json.RawMessage `json:"steps"`
	}
	if err := json.Unmarshal(state, &record); err != nil {
		return nil, err
	}
	data, err := os.ReadFile(notesPath)
	if err != nil {
		return nil, err
	}
	var notes struct {
		Version        string            `json:"version"`
		ProcedureNotes map[string]string `json:"procedureNotes"`
	}
	if err := json.Unmarshal(data, &notes); err != nil {
		return nil, err
	}
	if notes.Version == "" || len(notes.ProcedureNotes) == 0 {
		return nil, errors.New("procedure notes file needs a version and procedureNotes")
	}
	document := map[string]any{
		"version": notes.Version, "evidenceId": record.ID, "sourceDevice": record.SourceDevice,
		"imageCommitment": record.ImageCommitment, "signedSteps": record.Steps,
		"procedureNotes": notes.ProcedureNotes,
	}
	out, err := json.MarshalIndent(document, "", "  ")
	if err != nil {
		return nil, err
	}
	return append(out, '\n'), nil
}
