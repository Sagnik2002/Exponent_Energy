"""
Comprehensive validation of all 5 scenarios.
Checks:
1. Range constraints: no leg > 240 km between charges
2. Charger conflicts: no overlapping charges at same station
3. Timeline consistency: all times are chronologically ordered
4. Minimum stops: every bus has at least 2 charging stops
5. Physical correctness: travel times match distances at 60 km/h
"""
import sys
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, ".")

from scheduler.loader import load_route_config, load_scenario, list_scenarios
from scheduler.engine import run_scheduler
from datetime import timedelta

route = load_route_config("config/route.json")
scenario_paths = list_scenarios("scenarios")

all_passed = True

for path in scenario_paths:
    scenario = load_scenario(path)
    result = run_scheduler(route, scenario)
    errors = []

    print(f"\n{'='*70}")
    print(f"  {scenario.name}")
    print(f"  {len(result.bus_schedules)} buses | Weights: ind={scenario.weights.individual_wait}, "
          f"op={scenario.weights.operator_fairness}, ov={scenario.weights.overall_efficiency}")
    print(f"{'='*70}")

    for sched in result.bus_schedules:
        bus = sched.bus
        ordered = route.ordered_station_ids(bus.direction)
        cumulative = route.cumulative_distances(bus.direction)

        # Check 1: Range constraints
        stops = [ordered[0]] + [ev.station_id for ev in sched.charging_events] + [ordered[-1]]
        for i in range(len(stops) - 1):
            leg_dist = abs(cumulative[stops[i+1]] - cumulative[stops[i]])
            if leg_dist > route.battery_range_km:
                errors.append(f"  RANGE: {bus.id} leg {stops[i]}→{stops[i+1]} = {leg_dist} km > {route.battery_range_km} km")

        # Check 4: Minimum stops
        if len(sched.charging_events) < 2:
            errors.append(f"  MIN_STOPS: {bus.id} has only {len(sched.charging_events)} charging stops (need ≥2)")

        # Check 5: Travel time consistency
        prev_time = bus.departure
        prev_station = ordered[0]
        for ev in sched.charging_events:
            dist = abs(cumulative[ev.station_id] - cumulative[prev_station])
            expected_travel = route.travel_time_min(dist)
            actual_travel = (ev.arrival_time - prev_time).total_seconds() / 60
            if abs(actual_travel - expected_travel) > 0.1:
                errors.append(f"  TRAVEL_TIME: {bus.id} {prev_station}→{ev.station_id}: "
                            f"expected {expected_travel:.1f} min, got {actual_travel:.1f} min")
            prev_time = ev.charging_end
            prev_station = ev.station_id

        # Check 3: Timeline consistency
        for i in range(len(sched.charging_events)):
            ev = sched.charging_events[i]
            if ev.charging_start < ev.arrival_time:
                errors.append(f"  TIMELINE: {bus.id} at {ev.station_id}: charge_start ({ev.charging_start}) < arrival ({ev.arrival_time})")
            if ev.charging_end != ev.charging_start + timedelta(minutes=route.charging_time_min):
                errors.append(f"  CHARGE_DURATION: {bus.id} at {ev.station_id}: charging not exactly {route.charging_time_min} min")

    # Check 2: Charger conflicts
    for station_id, log in result.station_logs.items():
        for i in range(len(log.events) - 1):
            end_i = log.events[i]["charge_end"]
            start_next = log.events[i + 1]["charge_start"]
            if start_next < end_i:
                errors.append(f"  CONFLICT: Station {station_id}: {log.events[i]['bus_id']} ends at "
                            f"{end_i.strftime('%H:%M')} but {log.events[i+1]['bus_id']} starts at "
                            f"{start_next.strftime('%H:%M')}")

    # Summary stats
    waits = [s.total_wait_minutes for s in result.bus_schedules]
    trips = [s.total_trip_minutes for s in result.bus_schedules]

    print(f"  Total wait: {sum(waits):.0f} min | Avg: {sum(waits)/len(waits):.1f} min | Max: {max(waits):.0f} min")
    print(f"  Avg trip: {sum(trips)/len(trips):.1f} min | Max: {max(trips):.0f} min")

    # Station usage
    for sid in ["A", "B", "C", "D"]:
        log = result.station_logs.get(sid)
        if log:
            print(f"  Station {sid}: {len(log.events)} charges, total wait {sum(e['wait_min'] for e in log.events):.0f} min")

    if errors:
        print(f"\n  ❌ {len(errors)} ERRORS:")
        for e in errors:
            print(f"    {e}")
        all_passed = False
    else:
        print(f"\n  ✅ All checks passed")

print(f"\n{'='*70}")
if all_passed:
    print("✅ ALL 5 SCENARIOS PASSED ALL VALIDATIONS")
else:
    print("❌ SOME SCENARIOS HAVE ERRORS")
print(f"{'='*70}")
