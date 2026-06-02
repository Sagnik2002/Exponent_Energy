"""
Core scheduling engine — two-phase greedy scheduler with weighted priority.

Phase 1 (Plan Assignment):
  Process buses in departure order. For each bus, evaluate every feasible
  charging plan against current station queue state and pick the one with
  the lowest weighted cost. This determines WHICH stations each bus visits.

Phase 2 (Contention Resolution):
  At each station, when multiple buses arrive close enough that they must
  queue, resolve the order using the weighted priority scoring rules.
  This determines WHO charges first when there's contention.

The two phases ensure that:
  - Plan selection minimizes individual waits (Phase 1)
  - Priority scoring influences the queue order (Phase 2)
  - Changing weights produces different queue orderings → different schedules
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from itertools import combinations

from .models import (
    Bus,
    BusSchedule,
    ChargingEvent,
    RouteConfig,
    ScheduleResult,
    Scenario,
    StationLog,
)
from .rules import compute_priority_score


# -----------------------------------------------------------------------
# Plan enumeration
# -----------------------------------------------------------------------

def _get_feasible_plans(route: RouteConfig, direction: str) -> list[list[str]]:
    """
    All subsets of charging stations (in route order) that keep every leg
    within battery_range_km. Only plans with ≥ 2 stops are returned (the
    540 km trip requires at least two intermediate charges with 240 km range).
    """
    ordered_all = route.ordered_station_ids(direction)
    charging_ids = [
        sid for sid in ordered_all
        if route.station_by_id(sid).is_charging_station
    ]
    cumulative = route.cumulative_distances(direction)
    max_range = route.battery_range_km

    feasible: list[list[str]] = []
    for size in range(2, len(charging_ids) + 1):
        for combo in combinations(charging_ids, size):
            plan = list(combo)
            stops = [ordered_all[0]] + plan + [ordered_all[-1]]
            ok = all(
                abs(cumulative[stops[i + 1]] - cumulative[stops[i]]) <= max_range
                for i in range(len(stops) - 1)
            )
            if ok:
                feasible.append(plan)
    return feasible


# -----------------------------------------------------------------------
# Phase 1: Greedy plan assignment
# -----------------------------------------------------------------------

def _evaluate_plan(
    bus: Bus,
    plan: list[str],
    route: RouteConfig,
    station_queues: dict[str, list[datetime]],
) -> tuple[float, datetime, list[tuple[str, int, datetime]]]:
    """
    Evaluate a charging plan against current station queue state.
    Returns (total_wait, arrival_time, charger_assignments).
    charger_assignments: list of (station_id, charger_index, charge_end)
    Does NOT mutate queues.
    """
    ordered = route.ordered_station_ids(bus.direction)
    cumulative = route.cumulative_distances(bus.direction)

    current_time = bus.departure
    last_stop = ordered[0]
    total_wait = 0.0
    assignments: list[tuple[str, int, datetime]] = []

    for station_id in plan:
        dist = abs(cumulative[station_id] - cumulative[last_stop])
        travel_min = route.travel_time_min(dist)
        arrival = current_time + timedelta(minutes=travel_min)

        # Find the charger that becomes free earliest
        charger_times = station_queues[station_id]
        earliest_free = min(charger_times)
        charger_idx = charger_times.index(earliest_free)

        charge_start = max(arrival, earliest_free)
        wait = (charge_start - arrival).total_seconds() / 60.0
        charge_end = charge_start + timedelta(minutes=route.charging_time_min)

        total_wait += wait
        assignments.append((station_id, charger_idx, charge_end))
        current_time = charge_end
        last_stop = station_id

    # Final leg
    dest = ordered[-1]
    dist = abs(cumulative[dest] - cumulative[last_stop])
    arrival_time = current_time + timedelta(minutes=route.travel_time_min(dist))

    return total_wait, arrival_time, assignments


def _compute_plan_cost(
    total_wait: float,
    plan: list[str],
    station_usage: dict[str, int],
    operator: str,
    operator_wait_acc: dict[str, float],
    operator_bus_count: dict[str, int],
    weights: dict[str, float],
) -> float:
    """
    Composite cost for plan selection in Phase 1.

    Combines:
    - Raw wait time (always the primary signal)
    - Congestion penalty: prefers plans that use less-loaded stations,
      spreading buses across the network rather than piling onto one station
    - Operator fairness: if this operator's fleet already has high average
      wait, slightly prefer plans with lower wait to help rebalance

    Higher cost = worse plan.
    """
    # Base: raw wait dominates
    cost = total_wait

    # Congestion penalty: for each station in the plan, add a penalty
    # proportional to the queue depth. Each bus at a station takes
    # charging_time_min to process, so deeper queues mean longer potential waits.
    # Quadratic scaling ensures that piling more buses at the same station
    # becomes increasingly costly, encouraging spreading across stations.
    congestion_penalty = 0.0
    for sid in plan:
        count = station_usage.get(sid, 0)
        # Each queued bus represents ~charging_time potential wait;
        # quadratic growth makes 3rd+ bus significantly more expensive
        congestion_penalty += count * count * 2.5
    cost += congestion_penalty

    # Operator fairness adjustment: if this operator's average wait is already
    # above the global average, prefer lower-wait plans more aggressively.
    op_weight = weights.get("operator_fairness", 1.0)
    if op_weight > 0 and operator_bus_count.get(operator, 0) > 0:
        op_avg_wait = operator_wait_acc.get(operator, 0.0) / max(
            operator_bus_count[operator], 1
        )
        # Total average across all operators
        total_buses = sum(operator_bus_count.values())
        total_wait_all = sum(operator_wait_acc.values())
        global_avg = total_wait_all / max(total_buses, 1)

        # If operator is above average, add urgency to pick better plans
        if op_avg_wait > global_avg:
            fairness_penalty = (op_avg_wait - global_avg) * 0.5 * op_weight
            cost += fairness_penalty

    return cost


def _commit_plan(
    assignments: list[tuple[str, int, datetime]],
    station_queues: dict[str, list[datetime]],
) -> None:
    """Commit charger assignments to update queue state."""
    for station_id, charger_idx, charge_end in assignments:
        station_queues[station_id][charger_idx] = charge_end


# -----------------------------------------------------------------------
# Phase 2: Full simulation with contention resolution
# -----------------------------------------------------------------------

def _simulate_full(
    bus_plans: dict[str, list[str]],
    buses: list[Bus],
    route: RouteConfig,
    scenario: Scenario,
) -> tuple[list[BusSchedule], dict[str, StationLog]]:
    """
    Full simulation with priority-based contention resolution.

    For each station, collect all buses that want to charge there. When
    multiple buses arrive and must queue, order them by weighted priority
    score (not just FIFO).
    """
    weights_dict = {
        "individual_wait": scenario.weights.individual_wait,
        "operator_fairness": scenario.weights.operator_fairness,
        "overall_efficiency": scenario.weights.overall_efficiency,
    }

    # Track charger free times per station
    station_charger_free: dict[str, list[datetime]] = {}
    for st in route.stations:
        if st.is_charging_station:
            station_charger_free[st.id] = [datetime.min] * st.chargers

    # Track wait accumulation for scoring
    bus_wait_acc: dict[str, float] = defaultdict(float)
    operator_total_wait: dict[str, float] = defaultdict(float)
    operator_bus_count: dict[str, int] = defaultdict(int)
    for bus in buses:
        operator_bus_count[bus.operator] += 1

    # Build complete charging events
    bus_events: dict[str, list[ChargingEvent]] = {bus.id: [] for bus in buses}
    station_logs: dict[str, StationLog] = {
        st.id: StationLog(station_id=st.id)
        for st in route.stations if st.is_charging_station
    }

    # Track each bus's current time and state
    bus_current_time: dict[str, datetime] = {bus.id: bus.departure for bus in buses}
    bus_current_range: dict[str, float] = {bus.id: route.battery_range_km for bus in buses}
    bus_last_stop: dict[str, str] = {}
    for bus in buses:
        ordered = route.ordered_station_ids(bus.direction)
        bus_last_stop[bus.id] = ordered[0]

    # Process by plan step: for each step index, collect all buses that have
    # a station visit at that step, then process them station by station
    max_plan_len = max(len(bus_plans[bus.id]) for bus in buses) if buses else 0

    for step in range(max_plan_len):
        # Collect all buses that have a visit at this step
        step_visits: list[tuple[Bus, str, datetime, float]] = []

        for bus in buses:
            plan = bus_plans[bus.id]
            if step >= len(plan):
                continue

            station_id = plan[step]
            cumulative = route.cumulative_distances(bus.direction)

            dist = abs(cumulative[station_id] - cumulative[bus_last_stop[bus.id]])
            travel_min = route.travel_time_min(dist)
            arrival = bus_current_time[bus.id] + timedelta(minutes=travel_min)
            remaining_range = bus_current_range[bus.id] - dist

            step_visits.append((bus, station_id, arrival, remaining_range))

        # Group by station
        station_groups: dict[str, list[tuple[Bus, datetime, float]]] = defaultdict(list)
        for bus, station_id, arrival, rng in step_visits:
            station_groups[station_id].append((bus, arrival, rng))

        # Process each station with priority-based contention resolution
        for station_id, group in station_groups.items():
            # Sort by arrival time first (baseline order)
            group.sort(key=lambda x: x[1])

            # Process buses one at a time, re-evaluating priority each round
            remaining = list(group)
            while remaining:
                charger_times = station_charger_free[station_id]
                earliest_free = min(charger_times)
                charger_idx = charger_times.index(earliest_free)

                # Find buses that have arrived by the time the charger is free
                # These are the contending buses that need priority resolution
                contending = [
                    (bus, arr, rng) for bus, arr, rng in remaining
                    if arr <= earliest_free
                ]

                if not contending:
                    # No one has arrived yet — process the earliest arrival
                    contending = [remaining[0]]

                if len(contending) > 1:
                    # Multiple buses contending — score them with weights
                    scored = []
                    for bus, arr, rng in contending:
                        context = {
                            "bus_id": bus.id,
                            "operator": bus.operator,
                            "station_id": station_id,
                            "bus_wait_so_far": bus_wait_acc[bus.id],
                            "bus_remaining_range_km": rng,
                            "operator_total_wait": dict(operator_total_wait),
                            "operator_bus_count": dict(operator_bus_count),
                            "all_buses_total_wait": sum(bus_wait_acc.values()),
                            "num_buses": len(buses),
                            "battery_range_km": route.battery_range_km,
                        }
                        score = compute_priority_score(context, weights_dict)
                        scored.append((score, bus, arr, rng))

                    # Higher score → higher priority → charges first
                    scored.sort(key=lambda x: -x[0])
                    bus, arrival, remaining_range = scored[0][1], scored[0][2], scored[0][3]
                else:
                    bus, arrival, remaining_range = contending[0]

                # Schedule this bus
                charge_start = max(arrival, earliest_free)
                wait_min = (charge_start - arrival).total_seconds() / 60.0
                charge_end = charge_start + timedelta(minutes=route.charging_time_min)

                event = ChargingEvent(
                    station_id=station_id,
                    arrival_time=arrival,
                    charging_start=charge_start,
                    charging_end=charge_end,
                    wait_minutes=wait_min,
                    range_on_arrival_km=remaining_range,
                )
                bus_events[bus.id].append(event)

                # Update state
                charger_times[charger_idx] = charge_end
                bus_current_time[bus.id] = charge_end
                bus_current_range[bus.id] = route.battery_range_km
                bus_last_stop[bus.id] = station_id
                bus_wait_acc[bus.id] += wait_min
                operator_total_wait[bus.operator] += wait_min

                station_logs[station_id].events.append({
                    "bus_id": bus.id,
                    "operator": bus.operator,
                    "direction": bus.direction,
                    "arrival": arrival,
                    "charge_start": charge_start,
                    "charge_end": charge_end,
                    "wait_min": wait_min,
                })

                # Remove this bus from remaining
                remaining = [
                    (b, a, r) for b, a, r in remaining
                    if b.id != bus.id
                ]

    # Build bus schedules
    bus_schedules: list[BusSchedule] = []
    for bus in buses:
        events = bus_events[bus.id]
        ordered = route.ordered_station_ids(bus.direction)
        cumulative = route.cumulative_distances(bus.direction)
        dest = ordered[-1]

        if events:
            last_ev = events[-1]
            last_station = last_ev.station_id
            dist = abs(cumulative[dest] - cumulative[last_station])
            arrival_time = last_ev.charging_end + timedelta(minutes=route.travel_time_min(dist))
        else:
            dist = cumulative[dest]
            arrival_time = bus.departure + timedelta(minutes=route.travel_time_min(dist))

        total_wait = bus_wait_acc[bus.id]
        total_trip = (arrival_time - bus.departure).total_seconds() / 60.0
        total_charging = len(events) * route.charging_time_min
        total_travel = total_trip - total_charging - total_wait

        sched = BusSchedule(
            bus=bus,
            charging_events=events,
            arrival_time=arrival_time,
            total_wait_minutes=total_wait,
            total_trip_minutes=total_trip,
            total_travel_minutes=total_travel,
        )
        bus_schedules.append(sched)

    # Sort logs by charge_start
    for log in station_logs.values():
        log.events.sort(key=lambda e: e["charge_start"])

    return bus_schedules, station_logs


# -----------------------------------------------------------------------
# Main entry point
# -----------------------------------------------------------------------

def run_scheduler(route: RouteConfig, scenario: Scenario) -> ScheduleResult:
    """
    Run the two-phase scheduler:
    Phase 1: Greedily assign best plan to each bus (congestion + weight aware)
    Phase 2: Simulate with contention resolution (priority scoring)
    """

    # Pre-compute feasible plans per direction
    plans_cache: dict[str, list[list[str]]] = {}
    for bus in scenario.buses:
        if bus.direction not in plans_cache:
            plans_cache[bus.direction] = _get_feasible_plans(route, bus.direction)

    # Phase 1: Greedy plan assignment
    # Initialize station charger queues
    station_queues: dict[str, list[datetime]] = {}
    for st in route.stations:
        if st.is_charging_station:
            station_queues[st.id] = [datetime.min] * st.chargers

    # Track station usage counts for congestion-aware plan selection
    station_usage: dict[str, int] = defaultdict(int)

    # Track per-operator wait accumulation for fairness-aware selection
    operator_wait_phase1: dict[str, float] = defaultdict(float)
    operator_bus_count: dict[str, int] = defaultdict(int)
    for bus in scenario.buses:
        operator_bus_count[bus.operator] += 1

    weights_dict = {
        "individual_wait": scenario.weights.individual_wait,
        "operator_fairness": scenario.weights.operator_fairness,
        "overall_efficiency": scenario.weights.overall_efficiency,
    }

    sorted_buses = sorted(scenario.buses, key=lambda b: b.departure)
    bus_plans: dict[str, list[str]] = {}

    for bus in sorted_buses:
        feasible = plans_cache[bus.direction]
        best_plan = None
        best_cost = float("inf")
        best_wait = float("inf")
        best_assignments = None

        for plan in feasible:
            total_wait, arrival_time, assignments = _evaluate_plan(
                bus, plan, route, station_queues
            )

            # Compute composite cost including congestion + fairness
            cost = _compute_plan_cost(
                total_wait, plan, station_usage,
                bus.operator, operator_wait_phase1, operator_bus_count,
                weights_dict,
            )

            # Prefer: lower cost, then fewer stops (simpler plan)
            if cost < best_cost or (
                cost == best_cost and
                best_plan is not None and len(plan) < len(best_plan)
            ):
                best_plan = plan
                best_cost = cost
                best_wait = total_wait
                best_assignments = assignments

        bus_plans[bus.id] = best_plan

        # Commit: update station charger queues for next bus's evaluation
        _commit_plan(best_assignments, station_queues)

        # Update station usage counts
        for sid in best_plan:
            station_usage[sid] += 1

        # Update operator wait tracking
        operator_wait_phase1[bus.operator] += best_wait

    # Phase 2: Full simulation with contention resolution
    bus_schedules, station_logs = _simulate_full(
        bus_plans, sorted_buses, route, scenario
    )

    return ScheduleResult(
        scenario_name=scenario.name,
        bus_schedules=sorted(bus_schedules, key=lambda s: s.bus.departure),
        station_logs=station_logs,
    )
