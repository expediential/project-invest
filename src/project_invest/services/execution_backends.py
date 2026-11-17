from __future__ import annotations

from project_invest.domain.models import ResearchJob


class UnconfiguredCosmosBackend:
    name = "cosmos"

    def submit(self, job: ResearchJob) -> ResearchJob:
        raise RuntimeError("Cosmos is not configured; no remote job was submitted.")

    def status(self, job_id: str) -> dict[str, object]:
        return {"state": "unavailable", "job_id": job_id, "reason": "Cosmos access has not been configured."}

    def results(self, job_id: str) -> dict[str, object]:
        return {"state": "unavailable", "job_id": job_id, "reason": "Cosmos access has not been configured."}
