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
	"strings"
	"time"

	"github.com/hyperledger/fabric-gateway/pkg/client"
	"github.com/hyperledger/fabric-gateway/pkg/identity"
	"github.com/hyperledger/fabric-protos-go-apiv2/peer"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/protobuf/proto"
)

type enrollment struct {
	MSPID, Domain, User, Port string
}

// Post-audit identities are issued by each organization's Fabric CA with a custody.role
// attribute and are kept in a separate key store per person.
var roles = map[string]enrollment{
	"responder":     {"Org1MSP", "org1.example.com", "responder", "7051"},
	"response-lead": {"Org1MSP", "org1.example.com", "lead", "7051"},
	"lab-examiner":  {"Org2MSP", "org2.example.com", "examiner", "9051"},
	// Negative test identities: no custody role, and a responder role issued by the wrong organization.
	"unassigned":   {"Org1MSP", "org1.example.com", "unassigned", "7051"},
	"lab-impostor": {"Org2MSP", "org2.example.com", "impostor", "9051"},
}

// The pre-audit release mapped cryptogen certificates to roles by common name.
var legacyRoles = map[string]enrollment{
	"responder":     {"Org1MSP", "org1.example.com", "User1", "7051"},
	"response-lead": {"Org1MSP", "org1.example.com", "User2", "7051"},
	"lab-examiner":  {"Org2MSP", "org2.example.com", "User1", "9051"},
	// A valid company identity that the pre-audit name table does not list.
	"unassigned": {"Org1MSP", "org1.example.com", "Admin", "7051"},
}

type settings struct {
	network, identities, channel string
	legacy                       bool
}

func (s settings) mspDirectory(actor enrollment) string {
	user := actor.User + "@" + actor.Domain
	if s.legacy {
		return filepath.Join(s.network, "organizations", "peerOrganizations", actor.Domain, "users", user, "msp")
	}
	return filepath.Join(s.identities, user, "msp")
}

func identityFor(directory string, actor enrollment) (*identity.X509Identity, identity.Sign, error) {
	certs, err := filepath.Glob(filepath.Join(directory, "signcerts", "*.pem"))
	if err != nil || len(certs) != 1 {
		return nil, nil, fmt.Errorf("expected one enrolled certificate under %s", directory)
	}
	keys, err := os.ReadDir(filepath.Join(directory, "keystore"))
	if err != nil || len(keys) != 1 || keys[0].IsDir() {
		return nil, nil, fmt.Errorf("expected one enrolled private key under %s", directory)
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
	keyPEM, err := os.ReadFile(filepath.Join(directory, "keystore", keys[0].Name()))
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

// session is one person's gateway connection to their organization's peer.
type session struct {
	gateway    *client.Gateway
	connection *grpc.ClientConn
	network    *client.Network
	contract   *client.Contract
}

func (s *session) Close() {
	s.gateway.Close()
	s.connection.Close()
}

func connect(cfg settings, role string) (*session, error) {
	table := roles
	if cfg.legacy {
		table = legacyRoles
	}
	actor, recognized := table[role]
	if !recognized {
		return nil, fmt.Errorf("unknown role %q", role)
	}
	person, sign, err := identityFor(cfg.mspDirectory(actor), actor)
	if err != nil {
		return nil, err
	}
	host := "peer0." + actor.Domain
	orgPath := filepath.Join(cfg.network, "organizations", "peerOrganizations", actor.Domain)
	rootPEM, err := os.ReadFile(filepath.Join(orgPath, "peers", host, "tls", "ca.crt"))
	if err != nil {
		return nil, err
	}
	trust := x509.NewCertPool()
	if !trust.AppendCertsFromPEM(rootPEM) {
		return nil, errors.New("peer TLS trust root is invalid")
	}
	connection, err := grpc.NewClient("localhost:"+actor.Port, grpc.WithTransportCredentials(credentials.NewClientTLSFromCert(trust, host)))
	if err != nil {
		return nil, err
	}
	gateway, err := client.Connect(person, client.WithSign(sign), client.WithClientConnection(connection),
		client.WithEvaluateTimeout(10*time.Second), client.WithEndorseTimeout(20*time.Second),
		client.WithSubmitTimeout(10*time.Second), client.WithCommitStatusTimeout(60*time.Second))
	if err != nil {
		connection.Close()
		return nil, err
	}
	network := gateway.GetNetwork(cfg.channel)
	return &session{gateway: gateway, connection: connection, network: network, contract: network.GetContract("evidence")}, nil
}

// receipt reports a committed transaction with the time spent in each phase of
// Fabric's execute-order-validate flow.
type receipt struct {
	TransactionID string  `json:"transactionId"`
	Block         uint64  `json:"block"`
	Status        string  `json:"status"`
	EndorseMs     float64 `json:"endorseMs"`
	OrderMs       float64 `json:"orderMs"`
	CommitWaitMs  float64 `json:"commitWaitMs"`
	CommitMs      float64 `json:"commitMs"`
}

func millis(d time.Duration) float64 { return float64(d.Microseconds()) / 1000 }

type submission struct {
	transaction string
	args        []string
	transient   map[string][]byte
	endorsers   []string
}

func (s *session) submit(request submission) (receipt, error) {
	options := []client.ProposalOption{client.WithArguments(request.args...)}
	if len(request.transient) > 0 {
		options = append(options, client.WithTransient(request.transient))
	}
	if len(request.endorsers) > 0 {
		options = append(options, client.WithEndorsingOrganizations(request.endorsers...))
	}
	start := time.Now()
	proposal, err := s.contract.NewProposal(request.transaction, options...)
	if err != nil {
		return receipt{}, err
	}
	transaction, err := proposal.Endorse()
	if err != nil {
		return receipt{}, fmt.Errorf("transaction %s was not endorsed: %w", proposal.TransactionID(), err)
	}
	endorsed := time.Now()
	commit, err := transaction.Submit()
	if err != nil {
		return receipt{}, fmt.Errorf("submission outcome for transaction %s is unknown; check status before retrying: %w", transaction.TransactionID(), err)
	}
	ordered := time.Now()
	status, err := commit.Status()
	if err != nil {
		return receipt{}, fmt.Errorf("commit outcome for transaction %s is unknown; check status before retrying: %w", commit.TransactionID(), err)
	}
	done := time.Now()
	result := receipt{
		TransactionID: status.TransactionID, Block: status.BlockNumber, Status: status.Code.String(),
		EndorseMs: millis(endorsed.Sub(start)), OrderMs: millis(ordered.Sub(endorsed)),
		CommitWaitMs: millis(done.Sub(ordered)), CommitMs: millis(done.Sub(start)),
	}
	if !status.Successful {
		return result, fmt.Errorf("transaction %s committed with validation code %s", status.TransactionID, status.Code)
	}
	return result, nil
}

func (s *session) commitStatus(channel, id string) (map[string]string, error) {
	if _, err := hex.DecodeString(id); len(id) != sha256.Size*2 || err != nil {
		return nil, errors.New("expected a Fabric transaction ID")
	}
	value, err := s.network.GetContract("qscc").EvaluateTransaction("GetTransactionByID", channel, id)
	if err != nil {
		return nil, fmt.Errorf("could not confirm transaction %s on this peer: %w", id, err)
	}
	var processed peer.ProcessedTransaction
	if err := proto.Unmarshal(value, &processed); err != nil {
		return nil, err
	}
	return map[string]string{"transactionId": id, "status": peer.TxValidationCode(processed.ValidationCode).String()}, nil
}

type command struct {
	usage string
	args  int
}

var commands = map[string]command{
	"register":  {"ID CASE_REF DEVICE_REF IMAGE_FILE ACQUIRED_AT_UTC SEAL_FILE_OUT", 6},
	"sign-step": {"ID STEP RESULT", 3},
	"manifest":  {"ID PROCEDURE_NOTES_FILE MANIFEST_FILE_OUT", 3},
	"finalize":  {"ID MANIFEST_FILE", 2},
	"approve":   {"ID MANIFEST_FILE", 2},
	"propose":   {"ID", 1},
	"accept":    {"ID RECEIVED_IMAGE_FILE SEAL_FILE", 3},
	"reject":    {"ID RECEIVED_IMAGE_FILE SEAL_FILE hash-mismatch|media-damaged|wrong-item", 4},
	"cancel":    {"ID", 1},
	"read":      {"ID", 1},
	"history":   {"ID", 1},
	"status":    {"TX_ID", 1},
}

type listFlag []string

func (l *listFlag) String() string     { return strings.Join(*l, ",") }
func (l *listFlag) Set(v string) error { *l = append(*l, v); return nil }

func printJSON(value any) error { return json.NewEncoder(os.Stdout).Encode(value) }

func run() error {
	defaultNetwork := os.Getenv("FABRIC_NETWORK")
	network := flag.String("network", defaultNetwork, "Fabric test-network directory")
	identities := flag.String("identities", os.Getenv("CUSTODY_IDENTITIES"), "directory of CA-enrolled key stores (default: <network>/../../identities)")
	role := flag.String("role", "", "responder, response-lead, lab-examiner, unassigned or lab-impostor")
	channel := flag.String("channel", "custody", "Fabric channel name")
	legacy := flag.Bool("legacy", false, "use the pre-audit cryptogen identities")
	var transient, endorsers listFlag
	flag.Var(&transient, "transient", "raw only: NAME=FILE transient entry (repeatable)")
	flag.Var(&endorsers, "endorsers", "raw only: restrict endorsement to this MSP ID (repeatable)")
	cases := flag.Int("cases", 10, "bench only: number of complete handoffs")
	concurrency := flag.Int("concurrency", 1, "bench only: handoffs in flight at once")
	prefix := flag.String("prefix", "BENCH", "bench only: evidence ID prefix")
	api := flag.String("api", "post", "bench only: pre or post contract interface")
	notes := flag.String("notes", "", "bench only: procedure notes file for post-audit manifests")
	image := flag.String("image", "", "bench only: synthetic image file")
	flag.Parse()
	if *network == "" {
		return errors.New("use -network with the Fabric test-network directory")
	}
	if *identities == "" {
		*identities = filepath.Join(*network, "..", "..", "identities")
	}
	cfg := settings{network: *network, identities: *identities, channel: *channel, legacy: *legacy}
	if flag.NArg() == 0 {
		return errors.New("specify register, sign-step, manifest, finalize, approve, propose, accept, reject, cancel, read, history, status, raw or bench")
	}
	name, params := flag.Arg(0), flag.Args()[1:]
	if name == "bench" {
		return bench(cfg, benchOptions{cases: *cases, concurrency: *concurrency, prefix: *prefix,
			api: *api, notes: *notes, image: *image})
	}
	if *role == "" {
		return errors.New("use -role with an enrolled demonstration identity")
	}
	s, err := connect(cfg, *role)
	if err != nil {
		return err
	}
	defer s.Close()
	if name == "raw" {
		return raw(s, params, transient, endorsers)
	}
	spec, known := commands[name]
	if !known {
		return fmt.Errorf("unknown command %s", name)
	}
	if len(params) != spec.args {
		return fmt.Errorf("usage: %s %s", name, spec.usage)
	}
	request, output, err := prepare(s, cfg, name, params)
	if err != nil {
		return err
	}
	if output != nil {
		return printJSON(output)
	}
	result, err := s.submit(request)
	if err != nil {
		return err
	}
	return printJSON(result)
}

// prepare turns a command into a contract submission, or answers it directly for queries.
func prepare(s *session, cfg settings, name string, params []string) (submission, any, error) {
	id := params[0]
	switch name {
	case "register":
		imageHash, err := fileDigest(params[3])
		if err != nil {
			return submission{}, nil, err
		}
		seal, err := newSeal(params[5], id)
		if err != nil {
			return submission{}, nil, err
		}
		return submission{transaction: "RegisterEvidence", args: []string{id, params[1], params[2],
			commitment(seal, imageHash), digestOf([]byte(seal)), params[4]}}, nil, nil
	case "sign-step":
		return submission{transaction: "SignChecklistStep", args: params}, nil, nil
	case "manifest":
		state, err := s.contract.EvaluateTransaction("GetEvidence", id)
		if err != nil {
			return submission{}, nil, err
		}
		document, err := buildManifest(state, params[1])
		if err != nil {
			return submission{}, nil, err
		}
		if err := os.WriteFile(params[2], document, 0o600); err != nil {
			return submission{}, nil, err
		}
		return submission{}, map[string]string{"manifest": params[2], "sha256": digestOf(document)}, nil
	case "finalize", "approve":
		document, err := os.ReadFile(params[1])
		if err != nil {
			return submission{}, nil, err
		}
		transaction := map[string]string{"finalize": "FinalizeChecklist", "approve": "ApproveChecklist"}[name]
		return submission{transaction: transaction, args: []string{id}, transient: map[string][]byte{"manifest": document}}, nil, nil
	case "propose":
		return submission{transaction: "ProposeTransfer", args: []string{id}}, nil, nil
	case "cancel":
		return submission{transaction: "CancelTransfer", args: []string{id}}, nil, nil
	case "accept", "reject":
		received, err := fileDigest(params[1])
		if err != nil {
			return submission{}, nil, err
		}
		seal, err := readSeal(params[2], id)
		if err != nil {
			return submission{}, nil, err
		}
		if name == "accept" {
			return submission{transaction: "AcceptTransfer", args: []string{id, received, seal}}, nil, nil
		}
		return submission{transaction: "RejectTransfer", args: []string{id, received, seal, params[3]}}, nil, nil
	case "read", "history":
		value, err := s.contract.EvaluateTransaction(map[string]string{"read": "GetEvidence", "history": "GetHistory"}[name], id)
		if err != nil {
			return submission{}, nil, err
		}
		return submission{}, json.RawMessage(value), nil
	case "status":
		result, err := s.commitStatus(cfg.channel, id)
		return submission{}, result, err
	}
	return submission{}, nil, fmt.Errorf("unknown command %s", name)
}

// raw submits a transaction exactly as given. It stands in for a modified or hostile client in
// the security evaluation, so no client-side validation applies.
func raw(s *session, params []string, transient, endorsers []string) error {
	if len(params) == 0 {
		return errors.New("usage: raw TRANSACTION [ARG...]")
	}
	request := submission{transaction: params[0], args: params[1:], endorsers: endorsers}
	if len(transient) > 0 {
		request.transient = map[string][]byte{}
		for _, entry := range transient {
			key, path, found := strings.Cut(entry, "=")
			if !found {
				return fmt.Errorf("transient entry %q must be NAME=FILE", entry)
			}
			value, err := os.ReadFile(path)
			if err != nil {
				return err
			}
			request.transient[key] = value
		}
	}
	result, err := s.submit(request)
	if err != nil {
		if result.TransactionID != "" {
			printJSON(result)
		}
		return err
	}
	return printJSON(result)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
