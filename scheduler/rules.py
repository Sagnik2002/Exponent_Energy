"""
Pluggable scoring rules for the bus charging scheduler.

Each rule is a function that takes a context dict and returns a score (float).
Higher scores mean higher priority for charging.

Rules are registered in RULE_REGISTRY. To add a new rule:
  1. Write a function with signature: (context: dict) -> float
  2. Add it to RULE_REGISTRY with a key matching the weight name in scenario JSON

The engine calls all registered rules, multiplies each by its weight from the
scenario, and sums them to get a final priority score for each bus.

CONTEXT DICT KEYS:
  - "bus_id": str — the bus being scored
  - "operator": str — the bus's operator
  - "station_id": str — the station where contention is happening
  - "bus_wait_so_far": float — total wait (minutes) this bus has accumulated
  - "bus_remaining_range_km": float — how much range the bus has left
  - "operator_total_wait": dict[str, float] — {operator: total wait across all their buses}
  - "operator_bus_count": dict[str, int] — {operator: number of buses}
  - "all_buses_total_wait": float — sum of all bus waits so far
  - "num_buses": int — total number of buses in scenario
  - "arrival_time_at_station": float — minutes since reference for this bus
"""

from __future__ import annotations

from typing import Callable

# Type alias for a scoring rule function
RuleFunction = Callable[[dict], float]


def individual_wait_rule(context: dict) -> float:
    """
    Individual bus urgency: prioritize buses that have already waited the most.
    
    Rationale: No single bus should be disproportionately delayed. A bus that
    has already waited a lot should get priority to avoid compounding delays.
    
    Score: proportional to the bus's accumulated wait time. The more a bus has
    waited, the higher its urgency to charge next.
    """
    wait = context["bus_wait_so_far"]
    # Normalize: use a simple proportional score
    # Buses with more wait get higher priority
    return wait  # raw minutes of accumulated wait


def operator_fairness_rule(context: dict) -> float:
    """
    Operator fairness: prioritize buses from operators with worse average wait.
    
    Rationale: Each operator's fleet should run smoothly as a group. If one
    operator's buses have disproportionately high average wait, their next bus
    should get priority.
    
    Score: average wait per bus for this operator. Higher = more unfairly treated
    = higher priority.
    """
    operator = context["operator"]
    total_wait = context["operator_total_wait"].get(operator, 0.0)
    bus_count = context["operator_bus_count"].get(operator, 1)
    return total_wait / max(bus_count, 1)


def overall_efficiency_rule(context: dict) -> float:
    """
    Overall network efficiency: prioritize buses whose delay impacts the
    total system time the most.
    
    Rationale: We want to minimize total time across the network. A bus with
    low remaining range is more "urgent" — if it doesn't charge soon, it will
    cause larger cascading delays at later stations.
    
    Score: inverse of remaining range. Lower range = higher urgency = higher score.
    """
    remaining = context["bus_remaining_range_km"]
    battery_range = context.get("battery_range_km", 240.0)
    # Normalize: range urgency on a 0-1 scale
    if battery_range <= 0:
        return 0.0
    return max(0.0, (battery_range - remaining) / battery_range)


# ---------------------------------------------------------------------------
# Rule Registry
# ---------------------------------------------------------------------------
# Maps weight key names (from scenario JSON) to rule functions.
# To add a new rule:
#   1. Write the function above
#   2. Add an entry here with the weight key that will appear in scenario JSON
#   3. Add the corresponding weight to your scenario file
# That's it — no engine changes needed.

RULE_REGISTRY: dict[str, RuleFunction] = {
    "individual_wait": individual_wait_rule,
    "operator_fairness": operator_fairness_rule,
    "overall_efficiency": overall_efficiency_rule,
}


def compute_priority_score(context: dict, weights: dict[str, float]) -> float:
    """
    Compute the total priority score for a bus at a station.
    
    Iterates over all registered rules, evaluates each, multiplies by its
    weight, and returns the sum. Unknown weight keys are silently ignored
    (allows forward-compatible scenario files).
    
    Args:
        context: Dict with all the info rules need to score.
        weights: {rule_key: weight_value} from the scenario.
    
    Returns:
        Total weighted score (higher = higher priority).
    """
    total = 0.0
    for key, weight in weights.items():
        if key in RULE_REGISTRY:
            rule_fn = RULE_REGISTRY[key]
            score = rule_fn(context)
            total += weight * score
    return total
