# Private natural-language search

The Photos search bar accepts requests such as “show me cat photos in Cuba” and “show me diving photos in Asia”. After a request, follow up with “only 2024”, “what about dogs”, or “now in Japan”. A complete new request starts a fresh context. The interpretation appears above the results; explicit filter-panel choices take precedence. Results default to newest capture date first, with Oldest first and Relevance available. Undated items appear last in chronological modes. Sorting happens before pagination across all matches.

## Model and matching

`mlx-community/Qwen3-1.7B-4bit` runs locally through MLX on Apple Silicon. Its approximately 1 GB weights, short non-thinking output, and separate process suit structured query interpretation without occupying the large photo-analysis model. It translates text into a validated subject, location, media type and date range. It cannot execute SQL or modify media. Search text and photo files are not sent to a cloud model.

Country and continent constraints are ANDed with subject matching. Country aliases come from public-domain Natural Earth 5.1.2; continental membership follows that dataset, including its treatment of transcontinental countries. Missing or incorrect photo tags/captions/geolocation still limit results. The model does not inspect images during a search or infer missing GPS. Common subject synonyms expand locally; multiple subject terms must all match, with whole-word boundaries. Raw keyword search retains existing broad matching.

The loopback-only service rejects browser-origin requests. It listens on `127.0.0.1:8001`, is not exposed through PhotoHunting, and does not log queries. A bounded five-minute interpretation cache reduces repeat work. If the model is busy, unavailable, or returns invalid JSON, common English requests use deterministic local rules. Complex wording can be misinterpreted: check the displayed interpretation and rephrase or use explicit filters. Recent queries are stored in this browser's local storage, as before.

## Operations

- Environment: `.venv-search-mlx` (separate from `.venv-qwen-mlx` and the Florence worker).
- Dependencies: `scripts/requirements-search-mlx.txt`.
- Service: `scripts/search_intent_server.py`.
- LaunchAgent: `scripts/com.photohunting.search-intent.studio.plist`; installed in `~/Library/LaunchAgents/` on this Mac.
- Readiness: `curl http://127.0.0.1:8001/health`.
- Log: `logs/search-intent-studio.log`.
- Backend settings: `NATURAL_SEARCH_ENABLED=true`, `SEARCH_INTENT_ENDPOINT=http://127.0.0.1:8001/interpret`, `SEARCH_INTENT_TIMEOUT_SECONDS=6`.

The model was downloaded with Hugging Face `snapshot_download`. Runtime uses `HF_HUB_OFFLINE=1`. On another host, create the separate Python environment, install requirements, download the model once, and adjust LaunchAgent absolute paths. Restart this service independently of image analysis. No database migration or image-worker restart is needed.

Model references: https://huggingface.co/mlx-community/Qwen3-1.7B-4bit and https://huggingface.co/Qwen/Qwen3-1.7B .

Animal-color requests now require an explicit relation in captions or detailed descriptions (for example, “white cat”, “cat is white”, or “cat with white fur”). Scene-wide tag cooccurrence, clothing/background colors, body-part colors (“the nose of the cat is black”), signs, figurines, clothing graphics, and explicit mixed-color coats do not establish a single requested animal color. This favors precision: photos whose descriptions omit the animal's color may be excluded. It does not re-inspect the image during search.
