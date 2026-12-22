# TS-228 photo scanner

This scanner keeps file walking and SHA-256 reads beside the photos on the low-memory TS-228. It sends small, authenticated metadata batches to the Mac Studio PhotoHunting API, which is the only database writer.

## Data flow

1. Probe the Studio with relative path, size, and modification time.
2. Hash only files that the Studio reports as new or changed.
3. Submit pre-hashed files in bounded batches.
4. Save a checkpoint only after the Studio accepts the batch.
5. Resume after the last accepted path following interruption or reboot.

The scanner never writes the PhotoHunting database and never sends image bytes to the API. The Studio reads EXIF metadata from its mounted TS-228 share after receiving a manifest entry.

## Backend configuration

Configure the same token on TS-228 and the Studio backend, and map the source ID to the Studio mount path:

```dotenv
INGEST_AGENT_TOKEN=<random-64-character-token>
INGEST_AGENT_SOURCES={"ts228":"/Volumes/Multimedia/Photo"}
```

The Studio must have `/Volumes/Multimedia/Photo` mounted before ingestion. Do not remount TS-228 on TS-230.

## Build for TS-228

The scanner uses only the Go standard library and cross-compiles to a static ARMv7 binary:

```bash
cd agents/ts228-scanner
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 go build \
  -trimpath -ldflags="-s -w" -o photohunting-scanner .
```

## Run on TS-228

Store the token in `/share/Multimedia/.photohunting-scanner/token` with mode `600`, then run one low-impact scanner process:

```bash
nice -n 10 /share/Multimedia/.photohunting-scanner/photohunting-scanner \
  --root /share/CACHEDEV1_DATA/Multimedia/Photo \
  --api-base-url http://192.168.50.115:8000/api \
  --source-id ts228 \
  --batch-size 25 \
  --sleep 100ms
```

Use `--limit 5` for a deployment pilot without `--reset`, so the existing checkpoint is preserved. The state file is updated atomically after every accepted batch. A completed scanner starts a fresh incremental pass on its next run; unchanged files are probed but not re-hashed.

Operational files stay on the data volume, not `/tmp`:

```text
/share/Multimedia/.photohunting-scanner/
├── photohunting-scanner
├── scanner.log
├── state.json
└── token
```

## Recovery

- Restart without `--reset` to resume an interrupted pass.
- Use `--reset` only when intentionally restarting from the beginning.
- A `503` response is retried with bounded backoff.
- If the Studio mount is unavailable, the Studio rejects ingestion rather than creating broken records.
