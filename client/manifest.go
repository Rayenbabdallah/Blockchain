package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"slices"
)

type signer struct {
	Organization string `json:"organization"`
	Identity     string `json:"identity"`
	Role         string `json:"role"`
}

type signedStep struct {
	Step       string `json:"step"`
	Result     string `json:"result"`
	Actor      signer `json:"actor"`
	RecordedAt string `json:"recordedAt"`
}

func verifiedManifest(state, document []byte) (string, string, error) {
	var record struct {
		ID           string       `json:"id"`
		SourceDevice string       `json:"sourceDevice"`
		ImageHash    string       `json:"imageHash"`
		Steps        []signedStep `json:"steps"`
	}
	if err := json.Unmarshal(state, &record); err != nil {
		return "", "", err
	}
	var manifest struct {
		Version      string       `json:"version"`
		EvidenceID   string       `json:"evidenceId"`
		SourceDevice string       `json:"sourceDevice"`
		ImageHash    string       `json:"imageHash"`
		SignedSteps  []signedStep `json:"signedSteps"`
	}
	if err := json.Unmarshal(document, &manifest); err != nil {
		return "", "", err
	}
	if manifest.Version != "1.0" {
		return "", "", errors.New("unsupported acquisition checklist version")
	}
	if manifest.EvidenceID != record.ID || manifest.SourceDevice != record.SourceDevice || manifest.ImageHash != record.ImageHash {
		return "", "", errors.New("checklist references differ from the registered evidence")
	}
	if !slices.Equal(manifest.SignedSteps, record.Steps) {
		return "", "", errors.New("checklist step records differ from the signed ledger entries")
	}
	hash := sha256.Sum256(document)
	return manifest.Version, hex.EncodeToString(hash[:]), nil
}
