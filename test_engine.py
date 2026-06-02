"""Quick smoke test for the scheduler engine."""
import sys
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, ".")

from scheduler.loader import load_route_config, load_scenario
from scheduler.engine import run_scheduler

route = load_route_config("config/route.json")
scenario = load_scenario("scenarios/scenario_1.json")

print(f"Route: {len(route.stations)} stations, {len(route.segments)} segments")
print(f"Scenario: {scenario.name} — {len(scenario.buses)} buses")
print(f"Weights: individual={scenario.weights.individual_wait}, operator={scenario.weights.operator_fairness}, overall={scenario.weights.overall_efficiency}")
print()

result = run_scheduler(route, scenario)

print("=" * 80)
print("PER-BUS SCHEDULES")
print("=" * 80)
for bs in result.bus_schedules:
    bus = bs.bus
    print(f"\n{bus.id} ({bus.operator}) — {bus.direction}")
    print(f"  Departure: {bus.departure.strftime('%H:%M')}")
    for ev in bs.charging_events:
        print(f"  Charge at {ev.station_id}: arrive {ev.arrival_time.strftime('%H:%M')}, "
              f"start {ev.charging_start.strftime('%H:%M')}, "
              f"end {ev.charging_end.strftime('%H:%M')}, "
              f"wait {ev.wait_minutes:.0f} min, "
              f"range on arrival {ev.range_on_arrival_km:.0f} km")
    print(f"  Arrival: {bs.arrival_time.strftime('%H:%M') if bs.arrival_time else 'N/A'}")
    print(f"  Total wait: {bs.total_wait_minutes:.0f} min, Total trip: {bs.total_trip_minutes:.0f} min")

print()
print("=" * 80)
print("PER-STATION LOGS")
print("=" * 80)
for station_id, log in result.station_logs.items():
    print(f"\nStation {station_id}:")
    for ev in log.events:
        print(f"  {ev['bus_id']} ({ev['operator']}, {ev['direction']}) — "
              f"arrive {ev['arrival'].strftime('%H:%M')}, "
              f"charge {ev['charge_start'].strftime('%H:%M')}-{ev['charge_end'].strftime('%H:%M')}, "
              f"wait {ev['wait_min']:.0f} min")

# Validation
print()
print("=" * 80)
print("VALIDATION")
print("=" * 80)
errors = []
for bs in result.bus_schedules:
    bus = bs.bus
    ordered = route.ordered_station_ids(bus.direction)
    cumulative = route.cumulative_distances(bus.direction)
    
    # Check range constraints
    stops = [ordered[0]] + [ev.station_id for ev in bs.charging_events] + [ordered[-1]]
    for i in range(len(stops) - 1):
        leg_dist = abs(cumulative[stops[i+1]] - cumulative[stops[i]])
        if leg_dist > route.battery_range_km:
            errors.append(f"{bus.id}: leg {stops[i]}→{stops[i+1]} = {leg_dist} km > {route.battery_range_km} km!")

# Check no overlapping charges at same station
for station_id, log in result.station_logs.items():
    for i in range(len(log.events) - 1):
        end_i = log.events[i]["charge_end"]
        start_next = log.events[i + 1]["charge_start"]
        if start_next < end_i:
            errors.append(f"Station {station_id}: overlap between {log.events[i]['bus_id']} and {log.events[i+1]['bus_id']}")

if errors:
    print("ERRORS FOUND:")
    for e in errors:
        print(f"  ❌ {e}")
else:
    print("✅ All validations passed!")
