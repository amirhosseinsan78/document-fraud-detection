# Image forensics: research and evaluation plan (2026-12-07)

## Scope and current implementation

The KTP admin Image Forensics tab runs local, preliminary observations on the exact uploaded bytes: SHA-256 integrity relative to the upload snapshot, format, decoder verification, and metadata presence. It does not identify digital manipulation, certify authenticity, or change an admin decision. Results are transient in this first iteration. No personal metadata values are exported, and no image is sent to a third-party service. Missing metadata is not a negative authenticity finding. The signature verifier and learned detectors are explicitly marked Not run.

## Candidate tools

- DiffNet (ECCV 2026): document manipulation localization; evaluate published code/weights and license before installing: https://github.com/Mohamed-Dhouib/DiffNet and https://doi.org/10.1007/978-3-032-37196-6_7 . Retrieved release documentation was inconsistent across snapshots; verify actual release contents.
- TruFor (CVPR 2023): generic manipulation localization and reliability evidence; verify code and weights usage rights: https://github.com/grip-unina/TruFor
- DTD / DocTamper (CVPR 2023): document text manipulation detection: https://github.com/qcf-568/DocTamper
- DCL-Net (2026): another document-specific research candidate: https://github.com/media-sec-lab/DCLNet
- ForensicHub (NeurIPS 2025): evaluation framework: https://github.com/scu-zjz/ForensicHub
- DocForge-Bench (2026): external evaluation and calibration concerns: https://arxiv.org/abs/2603.01433
- FantasyID (2025): synthetic identity document research dataset; verify dataset license and access terms: https://arxiv.org/abs/2507.20808
- AIForge-Doc (2026): supplementary document benchmark: https://arxiv.org/abs/2602.20569

## Acceptance requirements

Evaluate licensed models in isolated local environments on authorized synthetic or explicitly consented datasets, with held-out evaluation by document family and capture source. Measure false positives, false negatives, localization quality, uncertainty, runtime and peak memory; do not infer KTP accuracy from published aggregate metrics. Retain model/version and source hash in the eventual audit record, and keep automated observations separate from manual decision. Model evidence must not trigger automatic approval or rejection. Validate signed provenance with a supported C2PA verifier and trust policy before describing a signature as verified. Checkpoint provenance, license, and integrity must be reviewed before execution. Do not upload identification documents to third-party demos.

Observed connected workstation: GTX 1060 6 GiB; PyTorch and C2PA verifier not installed in main environment. No learned model has been installed or tested in this iteration. Start with isolated evaluation rather than modifying OCR dependencies.
