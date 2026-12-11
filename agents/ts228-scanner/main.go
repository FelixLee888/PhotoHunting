package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

var errLimitReached = errors.New("scan limit reached")

var supportedExtensions = map[string]struct{}{
	".heic": {}, ".jpeg": {}, ".jpg": {}, ".png": {}, ".webp": {},
}

var ignoredDirectories = map[string]struct{}{
	".@__thumb": {}, ".AppleDouble": {}, ".photohunting-scanner": {}, "@Recycle": {}, "@Recently-Snapshot": {}, "@eaDir": {},
}

type config struct {
	root, apiBase, sourceID, tokenFile, stateFile string
	batchSize, limit                              int
	sleep                                         time.Duration
	resetState                                    bool
}

type probeItem struct {
	RelativePath string    `json:"relative_path"`
	Size         int64     `json:"size"`
	ModifiedAt   time.Time `json:"modified_at"`
}

type manifestItem struct {
	RelativePath string    `json:"relative_path"`
	SHA256       string    `json:"sha256"`
	Size         int64     `json:"size"`
	ModifiedAt   time.Time `json:"modified_at"`
}

type probeRequest struct {
	SourceID string      `json:"source_id"`
	Items    []probeItem `json:"items"`
}

type probeResponse struct {
	Needed []string `json:"needed"`
}

type batchRequest struct {
	SourceID string         `json:"source_id"`
	Items    []manifestItem `json:"items"`
}

type batchResponse struct {
	Received   int      `json:"received"`
	Created    int      `json:"created"`
	Updated    int      `json:"updated"`
	Skipped    int      `json:"skipped"`
	Duplicates int      `json:"duplicates"`
	Errors     []string `json:"errors"`
}

type scanState struct {
	Version    int       `json:"version"`
	Root       string    `json:"root"`
	SourceID   string    `json:"source_id"`
	LastPath   string    `json:"last_path"`
	Completed  bool      `json:"completed"`
	Scanned    int64     `json:"scanned"`
	Hashed     int64     `json:"hashed"`
	Created    int64     `json:"created"`
	Updated    int64     `json:"updated"`
	Skipped    int64     `json:"skipped"`
	Duplicates int64     `json:"duplicates"`
	UpdatedAt  time.Time `json:"updated_at"`
}

type scanner struct {
	config  config
	token   string
	client  *http.Client
	state   scanState
	batch   []probeItem
	runSeen int
}

func main() {
	cfg := parseFlags()
	if err := run(cfg); err != nil {
		log.Fatal(err)
	}
}

func parseFlags() config {
	var cfg config
	flag.StringVar(&cfg.root, "root", "/share/CACHEDEV1_DATA/Multimedia/Photo", "local photo root")
	flag.StringVar(&cfg.apiBase, "api-base-url", "http://192.168.50.118:8000/api", "PhotoHunting API base URL")
	flag.StringVar(&cfg.sourceID, "source-id", "ts228", "backend source ID")
	flag.StringVar(&cfg.tokenFile, "token-file", "/share/Multimedia/.photohunting-scanner/token", "scanner token file")
	flag.StringVar(&cfg.stateFile, "state-file", "/share/Multimedia/.photohunting-scanner/state.json", "checkpoint file")
	flag.IntVar(&cfg.batchSize, "batch-size", 25, "files per batch (1-100)")
	flag.DurationVar(&cfg.sleep, "sleep", 100*time.Millisecond, "pause after hashing each needed photo")
	flag.IntVar(&cfg.limit, "limit", 0, "maximum files to inspect; zero means all")
	flag.BoolVar(&cfg.resetState, "reset", false, "discard the saved checkpoint")
	flag.Parse()
	return cfg
}

func run(cfg config) error {
	if cfg.batchSize < 1 || cfg.batchSize > 100 {
		return errors.New("batch-size must be between 1 and 100")
	}
	root, err := filepath.EvalSymlinks(cfg.root)
	if err != nil {
		return fmt.Errorf("resolve root: %w", err)
	}
	root, err = filepath.Abs(root)
	if err != nil {
		return fmt.Errorf("absolute root: %w", err)
	}
	info, err := os.Stat(root)
	if err != nil || !info.IsDir() {
		return fmt.Errorf("root is not an accessible directory: %s", root)
	}
	cfg.root = root
	tokenBytes, err := os.ReadFile(cfg.tokenFile)
	if err != nil {
		return fmt.Errorf("read token file: %w", err)
	}
	token := strings.TrimSpace(string(tokenBytes))
	if token == "" {
		return errors.New("scanner token file is empty")
	}
	if cfg.resetState {
		if err := os.Remove(cfg.stateFile); err != nil && !errors.Is(err, os.ErrNotExist) {
			return fmt.Errorf("reset state: %w", err)
		}
	}
	state, err := loadState(cfg.stateFile)
	if err != nil {
		return err
	}
	if state.Version == 0 {
		state = scanState{Version: 1, Root: root, SourceID: cfg.sourceID}
	}
	if state.Root != root || state.SourceID != cfg.sourceID {
		return fmt.Errorf("checkpoint belongs to source %q at %q; use --reset", state.SourceID, state.Root)
	}
	if state.Completed {
		state = scanState{Version: 1, Root: root, SourceID: cfg.sourceID}
	}
	s := &scanner{
		config: cfg, token: token, client: &http.Client{Timeout: 5 * time.Minute},
		state: state, batch: make([]probeItem, 0, cfg.batchSize),
	}
	emit("start", map[string]any{"root": root, "source_id": cfg.sourceID, "resume_after": state.LastPath})
	walkErr := filepath.WalkDir(root, s.visit)
	if walkErr != nil && !errors.Is(walkErr, errLimitReached) {
		return fmt.Errorf("walk photo root: %w", walkErr)
	}
	if err := s.flush(); err != nil {
		return err
	}
	if !errors.Is(walkErr, errLimitReached) {
		s.state.Completed = true
		s.state.LastPath = ""
	}
	if err := s.saveState(); err != nil {
		return err
	}
	emit("complete", map[string]any{
		"completed": s.state.Completed, "scanned": s.state.Scanned, "hashed": s.state.Hashed,
		"created": s.state.Created, "updated": s.state.Updated, "skipped": s.state.Skipped,
		"duplicates": s.state.Duplicates,
	})
	return nil
}

func (s *scanner) visit(path string, entry fs.DirEntry, walkErr error) error {
	if walkErr != nil {
		emit("walk_error", map[string]any{"path": path, "error": walkErr.Error()})
		return nil
	}
	if entry.IsDir() {
		if path != s.config.root {
			if _, ignored := ignoredDirectories[entry.Name()]; ignored {
				return filepath.SkipDir
			}
		}
		return nil
	}
	if entry.Type()&os.ModeSymlink != 0 || !entry.Type().IsRegular() {
		return nil
	}
	if _, supported := supportedExtensions[strings.ToLower(filepath.Ext(entry.Name()))]; !supported {
		return nil
	}
	relativePath, err := filepath.Rel(s.config.root, path)
	if err != nil {
		return err
	}
	relativePath = filepath.ToSlash(relativePath)
	if s.state.LastPath != "" && relativePath <= s.state.LastPath {
		return nil
	}
	info, err := entry.Info()
	if err != nil {
		emit("stat_error", map[string]any{"path": relativePath, "error": err.Error()})
		return nil
	}
	s.batch = append(s.batch, probeItem{RelativePath: relativePath, Size: info.Size(), ModifiedAt: info.ModTime().UTC()})
	s.runSeen++
	if len(s.batch) >= s.config.batchSize {
		if err := s.flush(); err != nil {
			return err
		}
	}
	if s.config.limit > 0 && s.runSeen >= s.config.limit {
		return errLimitReached
	}
	return nil
}

func (s *scanner) flush() error {
	if len(s.batch) == 0 {
		return nil
	}
	probe := probeResponse{}
	if err := s.postJSON("/ingest/agent/probe", probeRequest{SourceID: s.config.sourceID, Items: s.batch}, &probe); err != nil {
		return fmt.Errorf("probe batch: %w", err)
	}
	needed := make(map[string]struct{}, len(probe.Needed))
	for _, path := range probe.Needed {
		needed[path] = struct{}{}
	}
	manifest := make([]manifestItem, 0, len(needed))
	for _, item := range s.batch {
		if _, required := needed[item.RelativePath]; !required {
			continue
		}
		checksum, err := hashFile(filepath.Join(s.config.root, filepath.FromSlash(item.RelativePath)))
		if err != nil {
			return fmt.Errorf("hash %s: %w", item.RelativePath, err)
		}
		manifest = append(manifest, manifestItem{item.RelativePath, checksum, item.Size, item.ModifiedAt})
		s.state.Hashed++
		if s.config.sleep > 0 {
			time.Sleep(s.config.sleep)
		}
	}
	if len(manifest) > 0 {
		response := batchResponse{}
		if err := s.postJSON("/ingest/agent/batch", batchRequest{SourceID: s.config.sourceID, Items: manifest}, &response); err != nil {
			return fmt.Errorf("ingest batch: %w", err)
		}
		if len(response.Errors) > 0 {
			return fmt.Errorf("ingest errors: %s", strings.Join(response.Errors, "; "))
		}
		s.state.Created += int64(response.Created)
		s.state.Updated += int64(response.Updated)
		s.state.Skipped += int64(response.Skipped)
		s.state.Duplicates += int64(response.Duplicates)
	}
	s.state.Scanned += int64(len(s.batch))
	s.state.Skipped += int64(len(s.batch) - len(needed))
	s.state.LastPath = s.batch[len(s.batch)-1].RelativePath
	if err := s.saveState(); err != nil {
		return err
	}
	emit("batch", map[string]any{
		"last_path": s.state.LastPath, "scanned": len(s.batch), "hashed": len(manifest),
		"total_scanned": s.state.Scanned, "total_created": s.state.Created,
		"total_duplicates": s.state.Duplicates,
	})
	s.batch = s.batch[:0]
	return nil
}

func (s *scanner) postJSON(endpoint string, requestBody, responseBody any) error {
	payload, err := json.Marshal(requestBody)
	if err != nil {
		return err
	}
	url := strings.TrimRight(s.config.apiBase, "/") + endpoint
	var lastErr error
	for attempt := 1; attempt <= 6; attempt++ {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
		request, requestErr := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(payload))
		if requestErr != nil {
			cancel()
			return requestErr
		}
		request.Header.Set("Content-Type", "application/json")
		request.Header.Set("X-PhotoHunting-Scanner-Token", s.token)
		response, requestErr := s.client.Do(request)
		if requestErr == nil {
			body, readErr := io.ReadAll(io.LimitReader(response.Body, 1<<20))
			response.Body.Close()
			cancel()
			if readErr != nil {
				lastErr = readErr
			} else if response.StatusCode >= 200 && response.StatusCode < 300 {
				if len(body) == 0 || responseBody == nil {
					return nil
				}
				return json.Unmarshal(body, responseBody)
			} else {
				lastErr = fmt.Errorf("HTTP %d: %s", response.StatusCode, strings.TrimSpace(string(body)))
				if response.StatusCode < 500 && response.StatusCode != http.StatusTooManyRequests {
					return lastErr
				}
			}
		} else {
			cancel()
			lastErr = requestErr
		}
		if attempt < 6 {
			time.Sleep(time.Duration(attempt*attempt) * time.Second)
		}
	}
	return lastErr
}

func (s *scanner) saveState() error {
	s.state.UpdatedAt = time.Now().UTC()
	return saveState(s.config.stateFile, s.state)
}

func loadState(path string) (scanState, error) {
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return scanState{}, nil
	}
	if err != nil {
		return scanState{}, fmt.Errorf("read state: %w", err)
	}
	var state scanState
	if err := json.Unmarshal(data, &state); err != nil {
		return scanState{}, fmt.Errorf("decode state: %w", err)
	}
	return state, nil
}

func saveState(path string, state scanState) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return fmt.Errorf("create state directory: %w", err)
	}
	data, err := json.MarshalIndent(state, "", "  ")
	if err != nil {
		return err
	}
	temporary := path + ".tmp"
	if err := os.WriteFile(temporary, data, 0o600); err != nil {
		return fmt.Errorf("write state: %w", err)
	}
	if err := os.Rename(temporary, path); err != nil {
		return fmt.Errorf("replace state: %w", err)
	}
	return nil
}

func hashFile(path string) (string, error) {
	handle, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer handle.Close()
	digest := sha256.New()
	if _, err := io.CopyBuffer(digest, handle, make([]byte, 1024*1024)); err != nil {
		return "", err
	}
	return hex.EncodeToString(digest.Sum(nil)), nil
}

func emit(event string, fields map[string]any) {
	fields["event"] = event
	payload, _ := json.Marshal(fields)
	log.Print(string(payload))
}
