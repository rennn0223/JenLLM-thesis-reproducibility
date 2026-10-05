"""Versioned recovery contract. Symptoms are not claims about obstacle ground truth."""

METHOD_VERSION = "evidence-contract-v1.4"
BASE = ("transport", "localization", "motion")
REQUIREMENTS = {"retry": (*BASE, "outcome", "path"), "reorder": (*BASE, "outcome", "path")}


def classify(trigger, task):
    if task.get("state") == "UNKNOWN":
        return "execution_uncertain"
    if trigger == "no_progress":
        return "progress_stalled"
    if trigger == "task_deadline" or task.get("timed_out"):
        return "navigation_deadline"
    return {
        "FAILED": "navigation_failed",
        "REJECTED": "goal_rejected",
        "CANCELED": "navigation_canceled",
    }.get(task.get("state"), "unclassified")


def known(evidence, name):
    return evidence.get(name, {}).get("status") == "known"


def healthy(evidence, name):
    return known(evidence, name) and evidence[name]["value"].get("healthy") is True


def eligible_actions(context, evidence):
    actions = ["help"]
    if context["wait_available"]:
        actions.append("wait")
    if (
        context["stopped"]
        and all(healthy(evidence, k) for k in BASE)
        and known(evidence, "outcome")
    ):
        if context["retry_available"] and healthy(evidence, "path"):
            actions.append("retry")
        # A failed current-goal path query can motivate reordering, but cannot prove an
        # alternative is reachable. Its actual navigation must still pass the same checks.
        if context["reorder_available"] and known(evidence, "path"):
            actions.append("reorder")
    return actions


def next_required(context, evidence):
    if not context["stopped"]:
        return None
    candidates = [action for action in ("retry", "reorder") if context[action + "_available"]]

    def possible(action):
        for kind in REQUIREMENTS[action]:
            if kind not in evidence:
                continue
            if not known(evidence, kind):
                return False
            if (kind in BASE or (kind == "path" and action == "retry")) and not healthy(
                evidence, kind
            ):
                return False
        return True

    candidates = [action for action in candidates if possible(action)]
    needed = {kind for action in candidates for kind in REQUIREMENTS[action]}
    # Transparent symptom-conditioned ordering, not a learned cost-optimal policy.
    orders = {
        "navigation_failed": ("outcome", "transport", "localization", "path", "motion"),
        "navigation_deadline": ("outcome", "transport", "path", "localization", "motion"),
        "goal_rejected": ("transport", "outcome", "localization", "motion", "path"),
        "progress_stalled": ("transport", "motion", "localization", "path", "outcome"),
    }
    order = orders.get(context.get("symptom"), (*BASE, "outcome", "path"))
    return next((kind for kind in order if kind in needed and kind not in evidence), None)
