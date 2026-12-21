<!-- policy_version: 0.2.0 | group_id: open-source-models | group_code: GRP-MODELS -->
# Group Guidelines: Open-Source Models, Weights & Benchmarks

> **Applies To:** Model-release groups, dataset hubs, and ML evaluation working channels | **Hierarchy:** Supplemental to `policy/community_guidelines.md` (cannot override Platform Guidelines or Terms of Use).

## Group Purpose

Upholds scientific reproducibility, safe model serialization, and transparent upstream licensing.

## Violates (Supplemental Group Rules)

- Every shared repository, dataset, or fine-tuned checkpoint must declare its upstream license (e.g., Apache 2.0, MIT, CC-BY, or gated model-weight terms).
- Model checkpoints should use safe serialization formats (Safetensors, GGUF, ONNX); raw Python pickle (.pkl/.pt) uploads require security justification and scanning.
- Performance claims and benchmark comparisons must link reproducible evaluation scripts, dataset splits, and hardware specifications.
- Synthetic or model-distilled training datasets must be explicitly labeled.

## Does Not Violate

- Preliminary experimental results clearly labeled as work-in-progress with honest limitations and methodology notes.

## Enforcement & Escalation

Unlicensed or irreproducible benchmark claims are quarantined until documentation is provided; fabricated benchmarks trigger misinformation (MI) strikes.
