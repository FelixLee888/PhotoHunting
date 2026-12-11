package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestHashFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "photo.jpg")
	content := []byte("photo bytes")
	if err := os.WriteFile(path, content, 0o600); err != nil {
		t.Fatal(err)
	}
	wantBytes := sha256.Sum256(content)
	want := hex.EncodeToString(wantBytes[:])
	got, err := hashFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Fatalf("hashFile() = %q, want %q", got, want)
	}
}

func TestSaveAndLoadState(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state", "scanner.json")
	want := scanState{Version: 1, Root: "/photos", SourceID: "ts228", LastPath: "2026/photo.jpg", Scanned: 42}
	if err := saveState(path, want); err != nil {
		t.Fatal(err)
	}
	got, err := loadState(path)
	if err != nil {
		t.Fatal(err)
	}
	if got.LastPath != want.LastPath || got.Scanned != want.Scanned || got.SourceID != want.SourceID {
		t.Fatalf("loadState() = %#v, want %#v", got, want)
	}
}

func TestRunProbesThenHashesNeededPhoto(t *testing.T) {
	root := t.TempDir()
	photoPath := filepath.Join(root, "2026", "photo.jpg")
	if err := os.MkdirAll(filepath.Dir(photoPath), 0o700); err != nil {
		t.Fatal(err)
	}
	content := []byte("remote photo bytes")
	if err := os.WriteFile(photoPath, content, 0o600); err != nil {
		t.Fatal(err)
	}
	thumbnailPath := filepath.Join(root, ".@__thumb", "generated.jpg")
	if err := os.MkdirAll(filepath.Dir(thumbnailPath), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(thumbnailPath, []byte("generated thumbnail"), 0o600); err != nil {
		t.Fatal(err)
	}

	batchCalls := 0
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if request.Header.Get("X-PhotoHunting-Scanner-Token") != "secret" {
			http.Error(writer, "bad token", http.StatusUnauthorized)
			return
		}
		switch request.URL.Path {
		case "/api/ingest/agent/probe":
			var requestBody probeRequest
			if err := json.NewDecoder(request.Body).Decode(&requestBody); err != nil {
				t.Error(err)
			}
			if len(requestBody.Items) != 1 || requestBody.Items[0].RelativePath != "2026/photo.jpg" {
				t.Errorf("unexpected probe: %#v", requestBody.Items)
			}
			_ = json.NewEncoder(writer).Encode(probeResponse{Needed: []string{"2026/photo.jpg"}})
		case "/api/ingest/agent/batch":
			batchCalls++
			var requestBody batchRequest
			if err := json.NewDecoder(request.Body).Decode(&requestBody); err != nil {
				t.Error(err)
			}
			if len(requestBody.Items) != 1 || requestBody.Items[0].RelativePath != "2026/photo.jpg" {
				t.Errorf("unexpected manifest: %#v", requestBody.Items)
			}
			_ = json.NewEncoder(writer).Encode(batchResponse{Received: 1, Created: 1})
		default:
			http.NotFound(writer, request)
		}
	}))
	defer server.Close()

	tokenFile := filepath.Join(root, "token")
	if err := os.WriteFile(tokenFile, []byte("secret\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	stateFile := filepath.Join(root, "state", "state.json")
	err := run(config{
		root: root, apiBase: server.URL + "/api", sourceID: "ts228",
		tokenFile: tokenFile, stateFile: stateFile, batchSize: 10, sleep: 0,
	})
	if err != nil {
		t.Fatal(err)
	}
	if batchCalls != 1 {
		t.Fatalf("batch calls = %d, want 1", batchCalls)
	}
	state, err := loadState(stateFile)
	if err != nil {
		t.Fatal(err)
	}
	if !state.Completed || state.Created != 1 || state.Hashed != 1 {
		t.Fatalf("unexpected completed state: %#v", state)
	}
	if time.Since(state.UpdatedAt) > time.Minute {
		t.Fatalf("state timestamp is stale: %s", state.UpdatedAt)
	}
}
