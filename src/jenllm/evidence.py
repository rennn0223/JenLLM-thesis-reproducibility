"""Measured evidence acquisition with explicit freshness and unknown values."""

import time

KINDS = ("transport", "localization", "motion", "outcome", "path")


class EvidenceStore:
    def __init__(self, backend, log, ttl_s, budget, clock=time.monotonic):
        self.backend, self.log, self.ttl_s = backend, log, ttl_s
        self.budget, self.clock = budget, clock
        self.calls, self.cache = 0, {}

    def snapshot(self):
        now = self.clock()
        return {
            key: {
                **value,
                "status": value["status"] if now - value["observed_at"] <= self.ttl_s else "stale",
            }
            for key, value in self.cache.items()
        }

    def acquire(self, kind):
        if kind not in KINDS:
            raise ValueError("Unknown evidence kind")
        if self.calls >= self.budget:
            raise RuntimeError("Diagnostic budget exhausted")
        self.calls += 1
        started = self.clock()
        try:
            value = self.backend.diagnose(kind)
            if not isinstance(value, dict) or type(value.get("healthy")) not in (bool, type(None)):
                raise ValueError("Malformed diagnostic evidence")
            evidence = {
                "kind": kind,
                "status": "known" if value.get("healthy") is not None else "unknown",
                "value": value,
            }
        except Exception as error:
            evidence = {
                "kind": kind,
                "status": "unknown",
                "value": {"healthy": None},
                "error_type": type(error).__name__,
            }
        evidence.update(
            observed_at=self.clock(),
            elapsed_s=self.clock() - started,
            source=type(self.backend).__name__,
        )
        self.cache[kind] = evidence
        self.log.event("evidence_acquired", evidence=evidence, diagnostic_call=self.calls)
        return evidence

    def clear(self):
        self.cache.clear()
