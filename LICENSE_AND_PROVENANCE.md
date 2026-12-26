# Provenance, Data Desensitization & Licensing (`ad-rtb-capacity-bench`)

## 1. Originality & Provenance Statement

- **Author / Origin**: 100% original engineering work created specifically for ClawHunt Order `#17052` (*B4 性能与容量工程·广告投放·困难·#08039*), inspired by real-world industrial Ad-Tech Real-Time Bidding (RTB), budget pacing, and frequency-capping architectures.
- **No "Strip-and-Re-Spec" Shortcuts**: The task environment, coupled bottlenecks, synthetic catalog generator, reference patch, grading suite, and 14-mutant verification harness were engineered from first principles — never produced by stripping an existing open-source repository.
- **Zero Production Data / PII / Credentials**:
  - All 50,000 ad campaigns and Zipfian auction requests are deterministically synthesized from explicit PRNG seeds (`workspace/dataset_generator.py`).
  - No real advertiser names, real user IDs, personal identifiable information (PII), live API keys, or proprietary production traces are included anywhere in this repository.

## 2. AI Training, Evaluation & Derivative Rights Grant

The repository is released under the **MIT License** (see `LICENSE`), and explicitly grants ClawHunt and the commissioning client worldwide, perpetual, royalty-free, transferable rights to:
1. Use all code, documentation, task specifications, milestone DAGs, trial traces, and synthetic data for **AI model training, reinforcement learning, fine-tuning, and benchmarking/evaluation**;
2. **Modify, adapt, reformat, translate, and create derivative works** (including converting to internal benchmark schemas or difficulty variants);
3. Redistribute and execute the containerized Harbor environment in automated evaluation pipelines without restriction.

## 3. Third-Party Open-Source Dependency & SPDX Inventory

All runtime and evaluation dependencies are standard, publicly available open-source packages locked in `environment/requirements.lock`:

| Package | Locked Version | SPDX License | Purpose |
|---|---|---|---|
| Python Runtime (`python:3.11.11-slim-bookworm`) | 3.11.11 | `PSF-2.0` | Base container runtime |
| SQLite3 | System (Debian Bookworm) | `blessing` (Public Domain) | Embedded WAL persistence |
| `fastapi` | 0.115.8 | `MIT` | HTTP service interface |
| `starlette` | 0.45.3 | `BSD-3-Clause` | ASGI web framework |
| `uvicorn` | 0.34.0 | `BSD-3-Clause` | ASGI server |
| `pydantic` | 2.10.6 | `MIT` | Request/response schema validation |
| `pydantic_core` | 2.27.2 | `MIT` | Rust validation core |
| `anyio` | 4.8.0 | `MIT` | Async concurrency primitives |
| `certifi` | 2026.11.20 | `MPL-2.0` | Mozilla root CA bundle (weak-copyleft, unmodified dependency) |
| `click` | 8.5.1 | `BSD-3-Clause` | CLI utility required by uvicorn |
| `httpcore` | 1.0.8 | `BSD-3-Clause` | Low-level HTTP transport required by httpx |
| `httpx` | 0.28.1 | `BSD-3-Clause` | FastAPI `TestClient` transport |
| `pytest` | 8.3.4 | `MIT` | Automated Harbor evaluation & mutation runner |
| `annotated-types` | 0.7.0 | `MIT` | Type annotations |
| `h11` | 0.14.0 | `MIT` | HTTP/1.1 protocol library |
| `idna` | 3.10 | `BSD-3-Clause` | Internationalized domain names |
| `iniconfig` | 2.0.0 | `MIT` | pytest config parser |
| `packaging` | 24.2 | `Apache-2.0 OR BSD-2-Clause` | Version parsing |
| `pluggy` | 1.5.0 | `MIT` | pytest plugin hook engine |
| `sniffio` | 1.3.1 | `MIT OR Apache-2.0` | Async library detection |
| `typing_extensions` | 4.12.2 | `PSF-2.0` | Typing backports |
