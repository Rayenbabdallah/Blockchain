package main

import (
	"crypto/sha256"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"time"

	"github.com/hyperledger/fabric-gateway/pkg/client"
	"github.com/hyperledger/fabric-gateway/pkg/identity"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
)

type enrollment struct {
	MSPID, Domain, User, Port string
}

var roles = map[string]enrollment{
	"responder":     {"Org1MSP", "org1.example.com", "User1", "7051"},
	"response-lead": {"Org1MSP", "org1.example.com", "User2", "7051"},
	"lab-examiner":  {"Org2MSP", "org2.example.com", "User1", "9051"},
}

func identityFor(orgPath string, actor enrollment) (*identity.X509Identity, identity.Sign, error) {
	msp := filepath.Join(orgPath, "users", actor.User+"@"+actor.Domain, "msp")
	certs, err := filepath.Glob(filepath.Join(msp, "signcerts", "*.pem"))
	if err != nil || len(certs) != 1 {
		return nil, nil, fmt.Errorf("expected one enrolled certificate under %s", msp)
	}
	keys, err := os.ReadDir(filepath.Join(msp, "keystore"))
	if err != nil || len(keys) != 1 || keys[0].IsDir() {
		return nil, nil, fmt.Errorf("expected one enrolled private key under %s", msp)
	}
	certificatePEM, err := os.ReadFile(certs[0])
	if err != nil {
		return nil, nil, err
	}
	cert, err := identity.CertificateFromPEM(certificatePEM)
	if err != nil {
		return nil, nil, err
	}
	person, err := identity.NewX509Identity(actor.MSPID, cert)
	if err != nil {
		return nil, nil, err
	}
	keyPEM, err := os.ReadFile(filepath.Join(msp, "keystore", keys[0].Name()))
	if err != nil {
		return nil, nil, err
	}
	key, err := identity.PrivateKeyFromPEM(keyPEM)
	if err != nil {
		return nil, nil, err
	}
	sign, err := identity.NewPrivateKeySign(key)
	return person, sign, err
}

func fileDigest(path string) (string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	hash := sha256.New()
	if _, err := io.Copy(hash, file); err != nil {
		return "", err
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}

type action struct {
	transaction, usage string
	argCount, fileArg  int
	query              bool
}

var actions = map[string]action{
	"register":  {"RegisterEvidence", "ID CASE_REF DEVICE_REF IMAGE_FILE ACQUIRED_AT_UTC", 5, 3, false},
	"sign-step": {"SignChecklistStep", "ID STEP RESULT", 3, -1, false},
	"approve":   {"ApproveChecklist", "ID CHECKLIST_FILE", 2, 1, false},
	"propose":   {"ProposeTransfer", "ID", 1, -1, false},
	"accept":    {"AcceptTransfer", "ID RECEIVED_IMAGE_FILE", 2, 1, false},
	"read":      {"GetEvidence", "ID", 1, -1, true},
	"history":   {"GetHistory", "ID", 1, -1, true},
}

func run() error {
	network := flag.String("network", os.Getenv("FABRIC_NETWORK"), "Fabric test-network directory")
	role := flag.String("role", "", "responder, response-lead, or lab-examiner")
	channel := flag.String("channel", "custody", "Fabric channel name")
	flag.Parse()
	actor, recognized := roles[*role]
	if !recognized || *network == "" {
		return errors.New("use -network and -role with an enrolled demonstration identity")
	}
	if flag.NArg() == 0 {
		return errors.New("specify register, sign-step, approve, propose, accept, read, or history")
	}
	task, recognized := actions[flag.Arg(0)]
	if !recognized {
		return fmt.Errorf("unknown command %s", flag.Arg(0))
	}
	params := flag.Args()[1:]
	if len(params) != task.argCount {
		return fmt.Errorf("usage: %s %s", flag.Arg(0), task.usage)
	}
	if task.fileArg >= 0 {
		hash, err := fileDigest(params[task.fileArg])
		if err != nil {
			return err
		}
		params[task.fileArg] = hash
	}
	orgPath := filepath.Join(*network, "organizations", "peerOrganizations", actor.Domain)
	person, sign, err := identityFor(orgPath, actor)
	if err != nil {
		return err
	}
	host := "peer0." + actor.Domain
	rootPEM, err := os.ReadFile(filepath.Join(orgPath, "peers", host, "tls", "ca.crt"))
	if err != nil {
		return err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(rootPEM) {
		return errors.New("peer TLS trust root is invalid")
	}
	connection, err := grpc.NewClient("localhost:"+actor.Port, grpc.WithTransportCredentials(credentials.NewClientTLSFromCert(roots, host)))
	if err != nil {
		return err
	}
	defer connection.Close()
	gateway, err := client.Connect(person, client.WithSign(sign), client.WithClientConnection(connection),
		client.WithEvaluateTimeout(10*time.Second), client.WithEndorseTimeout(20*time.Second),
		client.WithSubmitTimeout(10*time.Second), client.WithCommitStatusTimeout(25*time.Second))
	if err != nil {
		return err
	}
	defer gateway.Close()
	contract := gateway.GetNetwork(*channel).GetContract("evidence")
	if task.query {
		value, err := contract.EvaluateTransaction(task.transaction, params...)
		if err != nil {
			return err
		}
		_, err = fmt.Fprintln(os.Stdout, string(value))
		return err
	}
	start := time.Now()
	_, commit, err := contract.SubmitAsync(task.transaction, client.WithArguments(params...))
	if err != nil {
		return err
	}
	status, err := commit.Status()
	if err != nil {
		return err
	}
	if !status.Successful {
		return fmt.Errorf("transaction %s committed with validation code %s", status.TransactionID, status.Code)
	}
	return json.NewEncoder(os.Stdout).Encode(map[string]any{
		"transactionId": status.TransactionID,
		"block":         status.BlockNumber,
		"status":        status.Code.String(),
		"commitMs":      float64(time.Since(start).Microseconds()) / 1000,
	})
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
