# Third-party and historical notices

The proprietary Project Invest notice covers only rights owned by Expediential or rights it is authorized to license. It does not relicense dependencies or third-party contributions.

## Earlier Project Invest versions

The original `Copyright (c) 2026 Expediential` MIT notice is preserved verbatim in [licenses/MIT-legacy.txt](licenses/MIT-legacy.txt). Previously granted permissions remain effective for material received under MIT. The proprietary transition does not revoke those rights or impose new restrictions on copies distributed under that license. This preserved text does not license new proprietary additions under MIT.

## Dependency inventory

These are licenses reported by the installed distributions reviewed on 2026-11-17, not a blanket licensing declaration for every version allowed by the dependency ranges. Dependencies are installed separately; their original license files and notices must be retained. Review the exact resolved versions and all transitive/native components before redistributing an environment, executable, container, or CUDA bundle.

| Dependency | Reviewed version | Reported license |
| --- | --- | --- |
| FastAPI | 0.159.1 | MIT |
| cryptography (reviewed 2026-12-03) | 49.0.0 | Apache-2.0 OR BSD-3-Clause |
| HTTPX | 0.28.1 | BSD-3-Clause |
| Pydantic | 2.14.1 | MIT |
| pydantic-settings | 2.16.1 | MIT |
| psutil | 7.2.2 | BSD-3-Clause |
| psycopg / psycopg-binary | 3.3.6 | LGPL-3.0-only |
| redis (Python client) | 5.3.1 | MIT |
| Rich (reviewed 2026-12-05) | 15.0.0 | MIT |
| Uvicorn | 0.54.0 | BSD-3-Clause |
| PyTorch (optional GPU dependency) | 2.11.0+cu128 | BSD-3-Clause; bundled components have additional notices |
| pytest (development) | 8.4.2 | MIT |
| Ruff (development) | 0.17.5 | MIT |

In particular, proprietary licensing does not remove LGPL obligations for psycopg or its binary distribution. Preserve the upstream notices and satisfy the applicable source, modification, replacement and redistribution requirements for the way those libraries are supplied. PostgreSQL, Redis server, Cloudflare tooling, CUDA libraries and other deployment software are separate products with their own terms.

## Other material

- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) retains its attribution to Contributor Covenant 2.1. Its upstream license and attribution requirements remain applicable.
- GitHub Actions are separately sourced actions; their upstream terms remain applicable. CI configuration does not claim ownership of their implementations.
- Market datasets and provider access are governed by their providers' terms. Project Invest's license does not confer rights to redistribute that data.
- No vendored third-party source directory was identified in the tracked checkout. This inventory is not a complete software bill of materials or proof of ownership for every line.
