"""Shared, motion-free readiness gate. No access to scenario labels or release schedules."""

from .diagnosis import BASE, healthy, known


def wait_for_path(store, log, *, clock, sleep, halt, budget_s, poll_s, samples):
    started = clock()
    until = started + budget_s
    consecutive = 0
    result = "wait_budget"
    log.event("path_wait_started", budget_s=budget_s, poll_s=poll_s, required_samples=samples)
    try:
        while clock() < until:
            if halt():
                result = "halted"
                break
            # Path can take time; measure the stop/transport/pose prerequisites afterwards.
            for kind in ("path", "transport", "localization", "motion", "outcome"):
                if halt() or clock() >= until:
                    break
                try:
                    store.acquire(kind)
                except RuntimeError:
                    result = "diagnostic_budget"
                    return result, clock() - started
            if halt() or clock() >= until:
                result = "halted" if halt() else "wait_budget"
                break
            evidence = store.snapshot()
            prerequisites = all(healthy(evidence, k) for k in BASE) and known(evidence, "outcome")
            consecutive = consecutive + 1 if prerequisites and healthy(evidence, "path") else 0
            log.event(
                "path_wait_observed",
                consecutive=consecutive,
                prerequisites_healthy=prerequisites,
                elapsed_s=clock() - started,
                evidence=evidence,
            )
            if consecutive >= samples:
                result = "ready"
                break
            wake = min(until, clock() + poll_s)
            while clock() < wake and not halt():
                sleep(min(0.1, wake - clock()))
        return result, clock() - started
    finally:
        log.event(
            "path_wait_finished",
            result=result,
            elapsed_s=clock() - started,
            diagnostic_calls=store.calls,
        )
