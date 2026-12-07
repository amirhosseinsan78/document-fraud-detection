# Experimental forensic model deployment

The application now exposes optional subprocess adapters for the official upstream DiffNet and TruFor inference scripts. They are separate from the main Python 3.12 OCR environment. This is a connector implementation, not a deployed or evaluated model.

## Reviewed upstream interfaces (2026-12-07)

- DiffNet: https://github.com/Mohamed-Dhouib/DiffNet/tree/8a10a09a12d414ae6272d8c280cff33e84e8cc2a ; source LICENSE at this revision is MIT. Separately verify the pretrained weights' usage terms. The upstream README recommends the general-purpose 1536_mix.safetensors checkpoint. Its documented environment is Linux Python 3.11, CUDA 12.8, PyTorch 2.7.0, torchvision 0.22.0 and MMCV 2.1.0 built with CUDA ops. Follow the pinned upstream installation instructions on a compatible server. Do not substitute a different input resolution for the checkpoint without evaluation.
- TruFor: https://github.com/grip-unina/TruFor/tree/ae54475df6f41a491d7615100feb19263dec13f7 ; upstream README and test.py restrict use to informational/nonprofit purposes. Obtain applicable permission before any commercial deployment. Follow its upstream environment file and official checkpoint instructions only after authorization. Legacy PyTorch checkpoint formats can execute code during deserialization; use only independently reviewed official artifacts in an isolated restricted runtime.

## Configuration

Set these in the environment of the application process (trusted administrator configuration only):

| Variable | Meaning |
|---|---|
| EUROID_DIFFNET_PYTHON | Absolute path to isolated DiffNet Python interpreter |
| EUROID_DIFFNET_ROOT | Absolute path to reviewed DiffNet repository |
| EUROID_DIFFNET_WEIGHTS | Absolute path to reviewed safetensors checkpoint |
| EUROID_DIFFNET_SHA256 | Independently verified checkpoint SHA-256 |
| EUROID_DIFFNET_AUTHORIZED | Set to 1 only after code and weights usage rights are confirmed |
| EUROID_DIFFNET_DEVICE | CUDA device (default cuda) or cpu for compatible evaluation |
| EUROID_DIFFNET_INPUT_SIZE | Checkpoint input size, default 1536 |
| EUROID_TRUFOR_PYTHON | Absolute path to isolated TruFor Python interpreter |
| EUROID_TRUFOR_ROOT | Absolute path to reviewed TruFor repository |
| EUROID_TRUFOR_WEIGHTS | Absolute path to reviewed authorized checkpoint |
| EUROID_TRUFOR_SHA256 | Independently verified checkpoint SHA-256 |
| EUROID_TRUFOR_AUTHORIZED | Set to 1 only after usage rights are confirmed |
| EUROID_TRUFOR_GPU | GPU index, default 0; -1 for compatible CPU evaluation |

The authorization flag is not a license grant. The SHA-256 check only compares the file against the configured digest; it does not itself establish trust. Pin and verify source code independently; do not run untrusted scripts or checkpoint files. Use separate least-privilege accounts or containers with no network egress for inference and restricted temporary storage. The current adapters do not enforce OS sandboxing or remote service authentication.

## Execution and current limitations

In the admin **AI model results** tab, **Run AI models** invokes each configured model independently. An unconfigured or failed model is explicitly reported, never treated as a clean result. The adapters check the upload hash, preserve original JPEG/PNG bytes for upstream inference, validate output shape and range, and remove temporary files on normal completion or handled failure. Abrupt process termination can leave temporary files; configure appropriate secure cleanup. Nonstandard EXIF orientation is not yet supported. Upstream invocations have a bounded timeout.

The admin UI displays original, fixed-scale localization map and overlay with adjustable opacity, and the separate TruFor reliability map. The latest file-check report and model summary (timestamp, model status, raw score, and source/checkpoint digests when available) are saved in SQLite per case revision and input hash. Raw float maps remain transient; local compressed 8-bit visualization maps are retained with the source and checkpoint digests and restored after reopening. Older summary-only reports require one rerun. There is no production fraud score, threshold, automatic decision or assertion that an image is genuine. The local workstation successfully ran both official model checkpoints on a synthetic image using CPU. Unit tests use synthetic inputs and simulated upstream outputs; neither these tests nor smoke tests validate detection accuracy.

The local GTX 1060 workstation is for integration testing only. Deploy and evaluate on an authorized compatible server; server endpoint, service orchestration, authentication, model artifacts, performance testing and representative independent evaluation are still required. No identification images should be sent to public model demos or unapproved services.


## Windows research workstation via WSL2

For a Windows host and a Linux DiffNet runtime, set `EUROID_DIFFNET_PYTHON` to the trusted local `wsl.exe` path, `EUROID_DIFFNET_WSL_DISTRO` to the installed distribution name and `EUROID_DIFFNET_WSL_PYTHON` to the absolute Linux interpreter path. The source, checkpoint and temporary input/output locations must be absolute local drive paths under the default WSL automount layout (`/mnt/<drive>`). The adapter translates those paths and invokes the upstream script without a shell. This optional bridge is tested at the path/contract level. The environment must first pass a real synthetic-image smoke test; a successful dependency install or CLI help is not a successful model inference. A local SHA-256 recorded after an official download is a reproducibility/integrity pin, not an independently published checksum. Use only authorized research inputs. No production deployment permission is inferred from a local evaluation.


## Per-user desktop runtime profile

The existing application reads `%LOCALAPPDATA%/EuroID Forensics/model-runtime.json` on Windows (or `~/.config/euroid-forensics/model-runtime.json` when LOCALAPPDATA is unavailable). The JSON object has optional `TruFor` and `DiffNet` objects; each accepts the corresponding suffixes of the environment variables above as string values, e.g. `PYTHON`, `ROOT`, `WEIGHTS`, `SHA256`, `AUTHORIZED`, `GPU`. The file is administrator-controlled local configuration outside the repository, not an uploaded document. Explicit environment settings take precedence as a complete per-model group. Invalid profiles fail closed. The subprocess enforces weights-only PyTorch loading and defaults to four CPU threads. The local TruFor runtime was configured with the independently downloaded official archive matching the published MD5, a tensor-only derivative produced through restricted weights-only loading, and a recorded SHA-256 for the derived checkpoint. The user confirmed authorization; synthetic research testing only was performed. The DiffNet runtime is also configured after successful CPU inference in WSL2 with the official 1536 checkpoint. No separate desktop application or launch script is required for the local profile.

Visualization cache: the latest maps are saved atomically with each model summary, bound to case revision, source hash, checkpoint hash and dimensions. Cache decompression is bounded and checked by a payload digest. Cached maps use the fixed 0–1 display scale at 8-bit precision, not raw numerical evidence; they are not exported or uploaded. The model selector lists both engines even when no maps are available. Opacity is only enabled in overlay mode.


## Desktop AI pause and cancellation

The admin AI-run path launches the model through a standalone supervisor in the configured runtime. Native Windows model interpreters require `psutil>=6,<8` for process suspension and cancellation; Linux/WSL uses the child process group and SIGSTOP/SIGCONT/SIGKILL. Install psutil inside the Windows model environment, not merely in the desktop environment. The supervisor uses a private temporary control channel and a renewable lease; paused time is excluded from the five-minute active-inference timeout. Cancel aborts the in-progress batch before saving a new report when received during inference; the previous report remains available. Final report storage is not a pausable operation. The source checkout is tested; standalone packaged builds and server deployments need separate validation. Opacity changes now replace pixels in the existing graphics item without re-fitting the scene.
