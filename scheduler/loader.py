"""
Data loader — reads route config and scenario JSON files.

Converts raw JSON into the typed domain models used by the rest of the system.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .models import Bus, RouteConfig, Scenario, Segment, Station, Weights

# Use a fixed reference date for time calculations (times are within a single evening)
REFERENCE_DATE = "2026-01-01"


def _parse_time(time_str: str) -> datetime:
    """Parse a time string like '19:00' into a datetime object."""
    return datetime.strptime(f"{REFERENCE_DATE} {time_str}", "%Y-%m-%d %H:%M")


def load_route_config(config_path: str | Path) -> RouteConfig:
    """Load route configuration from a JSON file."""
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    stations = [
        Station(id=s["id"], type=s["type"], chargers=s["chargers"])
        for s in data["stations"]
    ]

    segments = [
        Segment(
            from_station=seg["from"],
            to_station=seg["to"],
            distance_km=seg["distance_km"],
        )
        for seg in data["segments"]
    ]

    return RouteConfig(
        stations=stations,
        segments=segments,
        bus_speed_kmh=data["bus_speed_kmh"],
        battery_range_km=data["battery_range_km"],
        charging_time_min=data["charging_time_min"],
    )


def load_scenario(scenario_path: str | Path) -> Scenario:
    """Load a scenario from a JSON file."""
    with open(scenario_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    weights = Weights(
        individual_wait=data["weights"]["individual_wait"],
        operator_fairness=data["weights"]["operator_fairness"],
        overall_efficiency=data["weights"]["overall_efficiency"],
    )

    buses = [
        Bus(
            id=b["id"],
            operator=b["operator"],
            direction=b["direction"],
            departure=_parse_time(b["departure"]),
        )
        for b in data["buses"]
    ]

    return Scenario(
        name=data["name"],
        description=data["description"],
        weights=weights,
        buses=buses,
    )


def list_scenarios(scenarios_dir: str | Path) -> list[str]:
    """List all scenario JSON files in a directory, sorted by name."""
    scenarios_dir = Path(scenarios_dir)
    files = sorted(scenarios_dir.glob("scenario_*.json"))
    return [str(f) for f in files]


def get_project_root() -> Path:
    """Get the project root directory (parent of the scheduler package)."""
    return Path(__file__).resolve().parent.parent
