"""Handoff criterion for 纸纤维近红外解混.

The fitted-scan error is still reported for context, but release is judged on the
worst instrument-blind round. If any blind round cannot be computed the run is
not eligible: the caller must stop release rather than trust the fitted error.
"""


FIT_RULE = {"metric": "relative_error", "operator": "<=", "threshold": 0.08}
BLIND_RULE = {"metric": "worst_blind_error", "operator": "<=", "threshold": 0.08}

# A run handed off here has an approved blind validation. A run that fails or
# cannot be computed must not be published; the fallback is to rescan the
# bales the blind rounds flagged.
RULE = {
    **BLIND_RULE,
    "success_action": "publish_fiber_basis",
    "fallback_action": "rescan_mixed_bales",
    "hold_action": "hold_release",
}


def handoff(result, validation):
    fitted = result["metrics"][FIT_RULE["metric"]]
    worst = validation["worst_error"]
    computed = validation["status"] == "computed"
    eligible = computed and worst is not None and worst <= BLIND_RULE["threshold"]
    if not computed:
        action = RULE["hold_action"]
    elif eligible:
        action = RULE["success_action"]
    else:
        action = RULE["fallback_action"]
    return {
        **RULE,
        "observed": worst,
        "fitted_error": fitted,
        "computation": validation["status"],
        "eligible": eligible,
        "release_blocked": not computed,
        "action": action,
        "rounds": validation["rounds"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
