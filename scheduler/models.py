"""
Data models for the bus charging scheduler.

All core domain objects are defined here as dataclasses. These form the
shared vocabulary between the loader, engine, rules, and UI layers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


# ---------------------------------------------------------------------------
# Route / Infrastructure models
# ---------------------------------------------------------------------------

@dataclass
class Station:
    """A point on the route — either an endpoint or a charging station."""
    id: str
    type: str  # "endpoint" or "charging"
    chargers: int  # number of chargers (0 for endpoints)

    @property
    def is_charging_station(self) -> bool:
        return self.type == "charging" and self.chargers > 0


@dataclass
class Segment:
    """A road segment connecting two adjacent stations."""
    from_station: str
    to_station: str
    distance_km: float

    @property
    def reverse(self) -> "Segment":
        return Segment(
            from_station=self.to_station,
            to_station=self.from_station,
            distance_km=self.distance_km,
        )


@dataclass
class RouteConfig:
    """Complete route configuration — stations, segments, physical constants."""
    stations: list[Station]
    segments: list[Segment]
    bus_speed_kmh: float
    battery_range_km: float
    charging_time_min: float

    def station_by_id(self, station_id: str) -> Station:
        for s in self.stations:
            if s.id == station_id:
                return s
        raise ValueError(f"Unknown station: {station_id}")

    def ordered_station_ids(self, direction: str) -> list[str]:
        """Return station IDs in travel order for a given direction."""
        ids = [s.id for s in self.stations]
        if "Kochi" in direction.split("→")[0]:
            # Kochi → Bengaluru: reverse the order
            ids = list(reversed(ids))
        return ids

    def segment_distance(self, from_id: str, to_id: str) -> float:
        """Get the distance of a single segment between adjacent stations."""
        for seg in self.segments:
            if (seg.from_station == from_id and seg.to_station == to_id) or \
               (seg.from_station == to_id and seg.to_station == from_id):
                return seg.distance_km
        raise ValueError(f"No segment between {from_id} and {to_id}")

    def cumulative_distances(self, direction: str) -> dict[str, float]:
        """
        Return cumulative distance from origin for each station in travel order.
        E.g., for Bengaluru→Kochi: {"Bengaluru": 0, "A": 100, "B": 220, ...}
        """
        ordered = self.ordered_station_ids(direction)
        result = {ordered[0]: 0.0}
        cumulative = 0.0
        for i in range(1, len(ordered)):
            dist = self.segment_distance(ordered[i - 1], ordered[i])
            cumulative += dist
            result[ordered[i]] = cumulative
        return result

    def travel_time_min(self, distance_km: float) -> float:
        """Convert distance to travel time in minutes."""
        return (distance_km / self.bus_speed_kmh) * 60


# ---------------------------------------------------------------------------
# Bus / Scenario models
# ---------------------------------------------------------------------------

@dataclass
class Bus:
    """A bus with its departure info."""
    id: str
    operator: str
    direction: str  # e.g., "Bengaluru→Kochi"
    departure: datetime

    @property
    def origin(self) -> str:
        return self.direction.split("→")[0]

    @property
    def destination(self) -> str:
        return self.direction.split("→")[1]


@dataclass
class Weights:
    """Tunable weights for the scheduler's soft rules."""
    individual_wait: float = 1.0
    operator_fairness: float = 1.0
    overall_efficiency: float = 1.0


@dataclass
class Scenario:
    """A complete scenario: buses + weights + metadata."""
    name: str
    description: str
    weights: Weights
    buses: list[Bus]


# ---------------------------------------------------------------------------
# Scheduler output models
# ---------------------------------------------------------------------------

@dataclass
class ChargingEvent:
    """One charging stop in a bus's journey."""
    station_id: str
    arrival_time: datetime        # when the bus arrives at the station
    charging_start: datetime      # when charging actually begins (after wait)
    charging_end: datetime        # when charging finishes
    wait_minutes: float           # time spent waiting for the charger
    range_on_arrival_km: float    # remaining range when bus reaches station


@dataclass
class BusSchedule:
    """Complete timeline for one bus."""
    bus: Bus
    charging_events: list[ChargingEvent] = field(default_factory=list)
    arrival_time: Optional[datetime] = None
    total_wait_minutes: float = 0.0
    total_travel_minutes: float = 0.0
    total_trip_minutes: float = 0.0


@dataclass
class StationLog:
    """Log of all charging events at one station, in chronological order."""
    station_id: str
    events: list[dict] = field(default_factory=list)
    # Each event: {"bus_id", "operator", "direction", "arrival", "charge_start", "charge_end", "wait_min"}


@dataclass
class ScheduleResult:
    """Complete output of the scheduler for one scenario."""
    scenario_name: str
    bus_schedules: list[BusSchedule]
    station_logs: dict[str, StationLog]  # station_id -> StationLog
