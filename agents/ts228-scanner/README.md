# TS-228 photo scanner

This scanner keeps file walking and SHA-256 reads beside the photos on the low-memory TS-228. It sends small, authenticated metadata batches to the TS-230 PhotoHunting API, which remains the only database writer.

## Data flow

1. Probe TS-230 with relative path, size, and modification time.
2. Hash only files that TS-230 reports as new or changed.
3. Submit pre-hashed files in bounded batches.
4. Save a checkpoint only after TS-230 accepts the batch.
5. Resume after the last accepted path following interruption or reboot.

The scanner never writes the PhotoHunting database and never sends image bytes to the API. TS-230 reads EXIF metadata from its read-only NFS mount after receiving a manifest entry.

## Backend configuration

Configure a long random token and map the source ID to the TS-230 mount path:

```dotenv
INGEST_AGENT_TOKEN=<random-64-character-token>
INGEST_AGENT_SOURCES={"ts228":"/share/TS228_Multimedia/Photo"}
```

The NFS mount must be available before starting the backend or scanner:

```bash
mount -t nfs -o ro,nfsvers=3,nolock \
  192.168.50.228:/share/CACHEDEV1_DATA/Multimedia \
  /share/TS228_Multimedia
```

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
  --api-base-url http://192.168.50.118:8000/api \
  --source-id ts228 \
  --batch-size 25 \
  --sleep 100ms
```

Use `--limit 5 --reset` for a deployment pilot. The state file is updated atomically after every accepted batch. A completed scanner starts a fresh incremental pass on its next run; unchanged files are probed but not re-hashed.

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
- If the NFS mount is unavailable, TS-230 rejects ingestion rather than creating broken records.
