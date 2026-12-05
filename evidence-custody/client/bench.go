package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"sync"
	"time"
)

type benchOptions struct {
	cases, concurrency int
	prefix, api        string
	notes, image       string
}

type benchTx struct {
	Case   string `json:"case"`
	Action string `json:"action"`
	receipt
}

type stats struct {
	Median float64 `json:"median"`
	P95    float64 `json:"p95"`
	Max    float64 `json:"max"`
}

func summarize(values []float64) stats {
	if len(values) == 0 {
		return stats{}
	}
	sorted := append([]float64(nil), values...)
	sort.Float64s(sorted)
	median := sorted[len(sorted)/2]
	if len(sorted)%2 == 0 {
		median = (sorted[len(sorted)/2-1] + sorted[len(sorted)/2]) / 2
	}
	rank := int(math.Ceil(0.95*float64(len(sorted)))) - 1
	return stats{Median: median, P95: sorted[rank], Max: sorted[len(sorted)-1]}
}

var benchSteps = [][2]string{
	{"identify-device", "complete"}, {"write-protection", "not-applicable"},
	{"image-media", "complete"}, {"verify-hash", "complete"},
}

// bench runs complete handoffs concurrently, one gateway connection per person, and reports
// latency per Fabric phase, throughput, and ledger storage per case.
func bench(cfg settings, opts benchOptions) error {
	if opts.cases < 1 || opts.concurrency < 1 || opts.image == "" {
		return errors.New("bench needs -cases, -concurrency and -image")
	}
	if opts.api != "pre" && opts.api != "post" {
		return errors.New("-api must be pre or post")
	}
	if opts.api == "post" && opts.notes == "" {
		return errors.New("post-audit bench needs -notes")
	}
	cfg.legacy = opts.api == "pre"
	sessions := map[string]*session{}
	for _, role := range []string{"responder", "response-lead", "lab-examiner"} {
		s, err := connect(cfg, role)
		if err != nil {
			return err
		}
		defer s.Close()
		sessions[role] = s
	}
	imageHash, err := fileDigest(opts.image)
	if err != nil {
		return err
	}
	work, err := os.MkdirTemp("", "custody-bench-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(work)

	var mu sync.Mutex
	var transactions []benchTx
	var failures []string
	handoff := func(id string) error {
		do := func(role, action string, request submission) error {
			result, err := sessions[role].submit(request)
			if err != nil {
				return fmt.Errorf("%s %s: %w", id, action, err)
			}
			mu.Lock()
			transactions = append(transactions, benchTx{Case: id, Action: action, receipt: result})
			mu.Unlock()
			return nil
		}
		acquired := "2026-01-01T09:00:00Z"
		if opts.api == "pre" {
			checklist, err := fileDigest(opts.image)
			if err != nil {
				return err
			}
			if err := do("responder", "register", submission{transaction: "RegisterEvidence",
				args: []string{id, "DEMO-CASE", "DEMO-DEVICE", imageHash, acquired}}); err != nil {
				return err
			}
			for _, step := range benchSteps {
				if err := do("responder", "sign-step", submission{transaction: "SignChecklistStep", args: []string{id, step[0], step[1]}}); err != nil {
					return err
				}
			}
			if err := do("response-lead", "approve", submission{transaction: "ApproveChecklist", args: []string{id, checklist}}); err != nil {
				return err
			}
			if err := do("response-lead", "propose", submission{transaction: "ProposeTransfer", args: []string{id}}); err != nil {
				return err
			}
			return do("lab-examiner", "accept", submission{transaction: "AcceptTransfer", args: []string{id, imageHash}})
		}
		seal, err := newSeal(filepath.Join(work, id+".seal.json"), id)
		if err != nil {
			return err
		}
		if err := do("responder", "register", submission{transaction: "RegisterEvidence",
			args: []string{id, "DEMO-CASE", "DEMO-DEVICE", commitment(seal, imageHash), digestOf([]byte(seal)), acquired}}); err != nil {
			return err
		}
		for _, step := range benchSteps {
			if err := do("responder", "sign-step", submission{transaction: "SignChecklistStep", args: []string{id, step[0], step[1]}}); err != nil {
				return err
			}
		}
		state, err := sessions["responder"].contract.EvaluateTransaction("GetEvidence", id)
		if err != nil {
			return err
		}
		document, err := buildManifest(state, opts.notes)
		if err != nil {
			return err
		}
		manifest := map[string][]byte{"manifest": document}
		if err := do("responder", "finalize", submission{transaction: "FinalizeChecklist", args: []string{id}, transient: manifest}); err != nil {
			return err
		}
		if err := do("response-lead", "approve", submission{transaction: "ApproveChecklist", args: []string{id}, transient: manifest}); err != nil {
			return err
		}
		if err := do("response-lead", "propose", submission{transaction: "ProposeTransfer", args: []string{id}}); err != nil {
			return err
		}
		return do("lab-examiner", "accept", submission{transaction: "AcceptTransfer", args: []string{id, imageHash, seal}})
	}

	queue := make(chan string)
	var wg sync.WaitGroup
	handoffMs := []float64{}
	start := time.Now()
	for range opts.concurrency {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for id := range queue {
				began := time.Now()
				if err := handoff(id); err != nil {
					mu.Lock()
					failures = append(failures, err.Error())
					mu.Unlock()
					continue
				}
				mu.Lock()
				handoffMs = append(handoffMs, millis(time.Since(began)))
				mu.Unlock()
			}
		}()
	}
	run := strconv.FormatInt(time.Now().Unix()%1000000, 10)
	ids := make([]string, opts.cases)
	for i := range ids {
		ids[i] = fmt.Sprintf("%s-%s-%03d", opts.prefix, run, i+1)
		queue <- ids[i]
	}
	close(queue)
	wg.Wait()
	wall := time.Since(start)

	phase := map[string][]float64{}
	blocks := map[uint64]int{}
	for _, tx := range transactions {
		phase["commitMs"] = append(phase["commitMs"], tx.CommitMs)
		phase["endorseMs"] = append(phase["endorseMs"], tx.EndorseMs)
		phase["orderMs"] = append(phase["orderMs"], tx.OrderMs)
		phase["commitWaitMs"] = append(phase["commitWaitMs"], tx.CommitWaitMs)
		blocks[tx.Block]++
	}
	latency := map[string]stats{}
	for name, values := range phase {
		latency[name] = summarize(values)
	}
	storage, err := measureStorage(cfg, sessions["responder"], ids[0], blocks)
	if err != nil {
		storage = map[string]any{"error": err.Error()}
	}
	seconds := wall.Seconds()
	return printJSON(map[string]any{
		"api": opts.api, "channel": cfg.channel, "cases": opts.cases, "concurrency": opts.concurrency,
		"completedHandoffs": len(handoffMs), "failures": failures,
		"committedTransactions": len(transactions), "wallSeconds": math.Round(seconds*1000) / 1000,
		"throughputTps":     math.Round(float64(len(transactions))/seconds*100) / 100,
		"handoffsPerMinute": math.Round(float64(len(handoffMs))/seconds*60*100) / 100,
		"blocks":            len(blocks), "transactionsPerBlock": math.Round(float64(len(transactions))/float64(max(len(blocks), 1))*100) / 100,
		"latencyMs": latency, "handoffMs": summarize(handoffMs), "storage": storage,
	})
}

// measureStorage reports world-state bytes for one case and the mean serialized block size.
func measureStorage(cfg settings, s *session, id string, blocks map[uint64]int) (map[string]any, error) {
	record, err := s.contract.EvaluateTransaction("GetEvidence", id)
	if err != nil {
		return nil, err
	}
	history, err := s.contract.EvaluateTransaction("GetHistory", id)
	if err != nil {
		return nil, err
	}
	var events []json.RawMessage
	if err := json.Unmarshal(history, &events); err != nil {
		return nil, err
	}
	eventBytes := 0
	for _, event := range events {
		eventBytes += len(event)
	}
	numbers := make([]uint64, 0, len(blocks))
	for number := range blocks {
		numbers = append(numbers, number)
	}
	sort.Slice(numbers, func(i, j int) bool { return numbers[i] < numbers[j] })
	if len(numbers) > 20 {
		numbers = numbers[:20]
	}
	totalBytes, totalTx := 0, 0
	qscc := s.network.GetContract("qscc")
	for _, number := range numbers {
		block, err := qscc.EvaluateTransaction("GetBlockByNumber", cfg.channel, strconv.FormatUint(number, 10))
		if err != nil {
			return nil, err
		}
		totalBytes += len(block)
		totalTx += blocks[number]
	}
	return map[string]any{
		"recordBytes": len(record), "eventBytes": eventBytes, "events": len(events),
		"worldStateBytesPerCase": len(record) + eventBytes,
		"sampledBlocks":          len(numbers), "meanBlockBytes": totalBytes / max(len(numbers), 1),
		"blockBytesPerTransaction": totalBytes / max(totalTx, 1),
	}, nil
}
