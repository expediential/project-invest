# Repository access and licensing audit

Date: 2026-11-17. Repository: `expediential/project-invest`. Working branch: `main`.

## Verified GitHub access

The authenticated GitHub account was `expediential`. GitHub confirmed the exact repository identity and `permissions.admin=true` before its visibility was changed through the repository API. A fresh authenticated read confirmed `visibility=private` after the change. No other repository was modified.

| Area | Observed result |
| --- | --- |
| Visibility | Public before; private after |
| Collaborators | Only `expediential`, role `admin`, before and after |
| Actions | Enabled; repository default workflow permission `read`; workflow explicitly declares `contents: read`; Actions cannot approve PR reviews |
| Action policy | All actions currently allowed; SHA pinning not required. Unchanged |
| Branch protection | Public-repository query returned 404 (no main protection found); private-repository query returned 403, so current availability cannot be verified |
| Rulesets | Empty list before conversion; 403 after conversion |
| Actions / Dependabot repository secrets | Both inventories returned zero entries before and after; values were neither requested nor printed |
| Dependabot | Monthly pip and GitHub Actions updates configured; configuration preserved |
| Releases / Actions artifacts | No releases or uploaded Actions artifacts found before or after |
| GitHub secret scanning | No open alerts before conversion; endpoint returned 404 afterward, so private-repository coverage is not confirmed |

No collaborators were removed, releases deleted, credentials rotated, or organization-wide settings changed. No branch restrictions were introduced that would obstruct the authorized direct-to-main workflow. Public forks and copies already obtained by others are outside this access change.

## Ownership and licensing

The existing LICENSE already named `Expediential`; the requester confirmed that exact holder name for this transition. The new notice retains that name without inventing a personal name, entity type, address, or exclusive ownership claim. Git authorship is not proof of copyright ownership or assignment.

Local reachable history showed `jamesChlorosis` and `dependabot[bot]` as authors. The four Dependabot commits update dependency constraints or Actions versions; no additional human author or co-author was identified in the examined history. The relationship between the author's identity and Expediential, any employment/assignment agreements, and rights to material incorporated before this repository are not independently verified. The holder must retain evidence of its authority before redistributing code as proprietary; the notice only covers rights it owns or is authorized to license.

The former MIT notice is preserved in `licenses/MIT-legacy.txt`, checked against pre-transition commit `1622912`. Earlier MIT permissions remain intact. The first proprietary-licensing commit is identifiable by `chore(legal): transition future Project Invest releases to proprietary licensing`; no published commits or tags are rewritten. Newly proprietary additions do not receive a blanket MIT grant from the preserved historical notice.

README and contribution requirements now describe the private, proprietary project. Package metadata uses `LicenseRef-Proprietary`, with setuptools >=77.0.3 for license-expression support, and explicitly includes LICENSE, the historical MIT notice, and THIRD_PARTY_NOTICES.md. Docker now copies those required notices before package installation; `.git` and temporary artifacts are excluded from its build context. SECURITY.md and CODE_OF_CONDUCT.md remain intact. Third-party licenses, including psycopg's LGPL terms and Contributor Covenant attribution, are preserved; the dependency inventory describes the reviewed versions and its limits.

## Secret handling and scan scope

A local pattern scan examined 403 unique blobs reachable through local Git refs after the cleanup commit. It checked private-key headers, GitHub/AWS/provider token formats, credential-bearing URLs and long secret assignments. Matches were documented connection placeholders and synthetic test fixtures; no actual exposed credential was identified by these checks. The example operational token is blank. `.env`, runtime data and temporary artifacts are ignored, and no tracked `.env` history was found. Credential values were never printed in the audit.

This is a bounded pattern scan, not proof that no secret ever existed. It does not inspect inaccessible refs, deleted remote artifacts, external copies, private deployment environments, or all token formats. Repository-level secret inventories do not cover every environment or external service. Do not reuse example database credentials in a deployment. If any real credential is later found in history, revoke or rotate it at its issuer; making the repository private does not invalidate it.

## Cleanup and validation

Removed only confirmed unused code: the unreferenced live execution engine and broker protocol, unused ExecutionBackend protocol, and unused NullJsonCache class. No supported live path existed: settings and container construction continue to reject live execution. The explicit unavailable-Cosmos behavior and its test remain. Active algorithms, research, providers, accounting, schemas, monitoring, queues and dashboard behavior were not changed. Architecture notes were corrected; the old dependency map is clearly marked as historical audit evidence.

- Full Windows regression suite: 180 passed, with the existing Starlette/httpx deprecation warning.
- Ruff, source compilation and `git diff --check`: passed.
- Isolated wheel build: succeeded. Its METADATA reports `LicenseRef-Proprietary`; all three declared notice files match the source files. The removed live stub and private runtime files are absent.
- Docker's required source/license COPY inputs were inspected; Docker is not installed in this environment, so no container-image build was run.
- GitHub CI is checked after pushing; the final task report records the resulting commit and workflow outcome.

## Remaining owner actions

1. Retain copyright/assignment records connecting the confirmed Expediential holder to contributed code; obtain written IP arrangements before accepting outside contributions.
2. Review the account's private-repository plan and security settings. Protection/ruleset checks now return 403 and secret-scanning status returns 404; do not assume those features are enabled. Decide whether to enable supported protections while retaining the desired main-branch workflow.
3. Before distributing packaged environments or binaries, review resolved transitive/native dependency licenses and satisfy their notice/source obligations. The direct-dependency inventory is not a complete SBOM.
4. Treat old MIT copies and public forks as still usable under their existing permissions. Privacy limits future access; it does not prevent all copying.

References: [GitHub visibility consequences](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility), [GitHub licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository), [Python package licensing metadata](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/#license-and-license-files).
