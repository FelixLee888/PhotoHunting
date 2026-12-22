# Local Qwen image editing

This is a separate, one-shot trial runtime, not an always-running PhotoHunting web service. It uses MFlux/MLX on Apple Silicon. It does not replace the Florence captioning worker or modify its Python environment.

## Installation

```sh
uv venv --python backend/.venv/bin/python .venv-image-edit
uv pip install --python .venv-image-edit/bin/python -r scripts/requirements-image-edit.txt
```

Model: `mflux-community/qwen-image-edit-2511-mflux-q4`, pinned to revision `3c74aab7dd79e6a8148c329cbca78c00c049ec3b`. This is a community MLX conversion of Qwen's Apache-2.0 Qwen-Image-Edit-2511 model. Approximate download29GB. Download into `data/image-edit/models/qwen-image-edit-2511-q4` with huggingface_hub.snapshot_download. The text encoder remains bfloat16 in this checkpoint; the main transformer is quantized.

Runtime: MFlux0.25.0, MLX0.32.5, Python3.12. The model's tokenizer is included. The trial runner sets Hugging Face offline mode after installation/download, and disables telemetry. No input photos are uploaded.

## Trial

```sh
.venv-image-edit/bin/python scripts/qwen_image_edit.py \
  --input data/image-edit/trials/20261221-sunset/input.png \
  --output data/image-edit/trials/20261221-sunset/my-edit.png \
  --prompt 'Enhance the sunset naturally while preserving the airplane wing and composition.' \
  --steps 20 --width 512 --height 288 --memory-gb 32
```

The default model path is fixed in the script. Dimensions must be multiples of16 and outputs must be new paths. The runner does not overwrite input or existing output files. Output is an AI-generated derivative, not an edit to the indexed original. A `.run.json` records duration, seed, versions, model revision, prompt, and peak MLX memory.

The first trial uses `scripts/run_image_edit_trial.py`, which launches the edit child at reduced CPU priority, records swap usage every5seconds, and stops only this child if system swap grows by more than2GiB. The child has a32GiB MLX allocation limit,512MiB cache limit, low-RAM mode, and tiled VAE. These controls reduce memory risk; separate GPU workloads can still compete for throughput. The Florence service is not stopped by these scripts.

Generative edits can change details even when prompted to preserve them. Review each result before keeping it. Standard colour adjustments in the browser remain deterministic and separate from this model. The FLUX Cinematic model is available in the web editor; Qwen models remain CLI trials.

Private trial inputs, outputs, downloaded weights, and the isolated environment are ignored by Git. They remain on this Mac.

## First measured trial — 21 December 2026

Installed and downloaded successfully. On the64GiB M5 Max, running this checkpoint while Florence's Qwen vision model was loaded caused heavy swap growth; the edit child was stopped. With the user's permission, Florence was then paused at a boundary with zero active claims, one edit was run, and the same LaunchAgent configuration was restored automatically. Florence resumed claiming and analysing photos.

The isolated trial completed512x288 at20steps/seed42/guidance2.5 in37.61seconds, with27.51GiB peak MLX allocation. This is a single small-image measurement, not a1024px latency or a benchmark of other models. Saved model weights total about29GB; installation download took about12minutes.

Artifacts: `data/image-edit/trials/20261221-sunset/` contains input.png, enhanced.png, comparison.jpg, enhanced.run.json, resource-monitor.json and florence-pause-receipt.json. The original source was not changed.

The output was technically successful but failed the preservation requirement: sun/wing positions and framing changed materially. It must not be treated as a faithful photo enhancement. Further work needs controlled edit-fidelity tests and masked/composited workflows. It is not integrated into the PhotoHunting editor.

Comparison notes: FLUX.2 klein9B is a four-step distilled generation/editing model with an8B text encoder and non-commercial licence. Qwen-Image-Edit-2511 uses Apache2.0 and is the installed editing baseline. Newer Qwen-Image2.1 has a7B visual component and supports mask/annotation-directed edits, multiple references and RGBA, but uses the Qwen Research licence rather than Apache2.0. Subsequent local tests compared all three models. In the 576×768 portrait trial, FLUX took 8.1 seconds total / 6.38 GiB peak MLX, Qwen2.1 took 24.2 seconds / 6.04 GiB, and Qwen2511 took 100 seconds / 28.07 GiB. FLUX gave the stronger cinematic look preferred by the user; Qwen2.1 was subtler; Qwen2511 added unwanted background text. These are single-image observations with different step counts, not general benchmark rankings.

Sources: https://huggingface.co/black-forest-labs/FLUX.2-klein-9B , https://huggingface.co/Qwen/Qwen-Image-Edit-2511 , https://huggingface.co/Qwen/Qwen-Image-2.1


## FLUX Cinematic in the photo editor

Open a photo → Edit → AI effects → Create cinematic effect. The local FLUX.2 klein 9B q4 model generates a 4-step creative derivative with a long edge up to 768 pixels. Intensity blends that result with the original; 0% is the original before other editor adjustments, 100% is the full generated result. Compare original toggles the untouched preview. Crop, tone and markup apply after the blend. Download edited copy saves a separate JPEG; no source file, EXIF, library record or Florence analysis is replaced. Generative processing can change faces and details.

Routes `/api/effects/cinematic` (capability GET, media-ID POST), `/{job_id}` (status), and `/{job_id}/image` use the application's existing private-library authentication. No user-supplied paths, prompts, commands or uploads are accepted. Only indexed, non-trashed photos can start an effect. Installation uses the existing `.venv-image-edit`, pinned FLUX weights and offline runner; FLUX's non-commercial licence continues to apply.

A detached `scripts/flux_cinematic_job.py` supervisor holds an inherited cross-process file lock. The same gate blocks new claims by the local Florence worker while existing claims drain. It unloads Florence only at zero claims, generates one result, then restores the same existing LaunchAgent plist in `finally`. Other analysis workers are unaffected. Generation is serialized, limited to 180 seconds and 16 GiB MLX allocation; swap growth above 2 GiB stops the edit child. Failures are reported in the editor and recorded in each job's logs/receipt. Closing the editor leaves the job running; reopening the same photo in the same tab reconnects through session storage.

Private job inputs/outputs/logs are under `data/image-edit/jobs/`. Successful and failed job directories are pruned on subsequent generation requests after seven days, with at most 50 directories retained. Download copies you want to keep. A hard system shutdown or SIGKILL cannot execute a Python `finally`; if Florence fails to restore, check its existing `com.photohunting.florence.studio` LaunchAgent and the job's `florence-receipt.json` before retrying.
