"""
Bus Charging Scheduler — Streamlit UI

A single-page app with:
1. Scenario dropdown at the top
2. Scenario input data view (readable table)
3. Per-bus timetable (full timeline per bus)
4. Per-station view (charging queue at each station)
5. Visual Gantt chart (station timeline visualization)
6. Operator statistics
"""

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from pathlib import Path
from collections import defaultdict

from scheduler.loader import load_route_config, load_scenario, list_scenarios
from scheduler.engine import run_scheduler

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Bus Charging Scheduler",
    page_icon="🔋",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
ROUTE_CONFIG_PATH = PROJECT_ROOT / "config" / "route.json"
SCENARIOS_DIR = PROJECT_ROOT / "scenarios"


@st.cache_data
def get_route():
    return load_route_config(ROUTE_CONFIG_PATH)


@st.cache_data
def get_scenario_paths():
    return list_scenarios(SCENARIOS_DIR)


@st.cache_data
def get_scenario(path):
    return load_scenario(path)


def run_and_cache(route, scenario):
    """Run scheduler (not cached by st.cache_data because models aren't hashable)."""
    return run_scheduler(route, scenario)


def fmt_time(dt):
    """Format a datetime as HH:MM."""
    if dt is None:
        return "—"
    return dt.strftime("%H:%M")


def fmt_duration(minutes):
    """Format minutes as Xh Ym."""
    if minutes is None:
        return "—"
    h = int(minutes) // 60
    m = int(minutes) % 60
    if h > 0:
        return f"{h}h {m}m"
    return f"{m}m"


# Operator colors for consistent visual identity
OPERATOR_COLORS = {
    "kpn": "#FF6B6B",
    "freshbus": "#4ECDC4",
    "flixbus": "#45B7D1",
}

def get_operator_color(operator: str) -> str:
    return OPERATOR_COLORS.get(operator.lower(), "#888888")


# ---------------------------------------------------------------------------
# Sidebar / Scenario Selection
# ---------------------------------------------------------------------------
st.title("🔋 Bus Charging Scheduler")
st.caption("Exponent Energy — SDE Assessment")

route = get_route()
scenario_paths = get_scenario_paths()

# Build display names
scenario_names = []
for p in scenario_paths:
    s = get_scenario(p)
    scenario_names.append(s.name)

selected_idx = st.selectbox(
    "Select a scenario",
    range(len(scenario_names)),
    format_func=lambda i: scenario_names[i],
    key="scenario_selector",
)

scenario = get_scenario(scenario_paths[selected_idx])
result = run_and_cache(route, scenario)

# ---------------------------------------------------------------------------
# Route Info (collapsible)
# ---------------------------------------------------------------------------
with st.expander("🗺️ Route & Constants", expanded=False):
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Battery Range", f"{route.battery_range_km:.0f} km")
    col2.metric("Charging Time", f"{route.charging_time_min:.0f} min")
    col3.metric("Bus Speed", f"{route.bus_speed_kmh:.0f} km/h")
    col4.metric("Total Distance", "540 km")

    st.markdown("**Route segments:**")
    seg_data = []
    for seg in route.segments:
        seg_data.append({
            "From": seg.from_station,
            "To": seg.to_station,
            "Distance (km)": seg.distance_km,
            "Travel Time (min)": route.travel_time_min(seg.distance_km),
        })
    st.dataframe(pd.DataFrame(seg_data), use_container_width=True, hide_index=True)

# ---------------------------------------------------------------------------
# Section 1: Scenario Input Data
# ---------------------------------------------------------------------------
st.header("📋 Scenario Input")
st.markdown(f"**{scenario.name}**")
st.markdown(f"_{scenario.description}_")

col1, col2, col3 = st.columns(3)
col1.metric("Individual Wait Weight", f"{scenario.weights.individual_wait}")
col2.metric("Operator Fairness Weight", f"{scenario.weights.operator_fairness}")
col3.metric("Overall Efficiency Weight", f"{scenario.weights.overall_efficiency}")

# Input bus table
input_data = []
for bus in scenario.buses:
    input_data.append({
        "Bus ID": bus.id,
        "Operator": bus.operator.upper(),
        "Direction": bus.direction,
        "Departure": fmt_time(bus.departure),
    })
input_df = pd.DataFrame(input_data)

# Split by direction
bk_buses = input_df[input_df["Direction"].str.contains("Bengaluru")]
kb_buses = input_df[input_df["Direction"].str.contains("Kochi→")]

col1, col2 = st.columns(2)
with col1:
    st.subheader(f"Bengaluru → Kochi ({len(bk_buses)} buses)")
    st.dataframe(bk_buses, use_container_width=True, hide_index=True)
with col2:
    st.subheader(f"Kochi → Bengaluru ({len(kb_buses)} buses)")
    st.dataframe(kb_buses, use_container_width=True, hide_index=True)

# ---------------------------------------------------------------------------
# Section 2: Per-Bus Timetable
# ---------------------------------------------------------------------------
st.header("🚌 Per-Bus Timetable")
st.markdown("Complete timeline for each bus — departure, charging stops, waits, and arrival.")

# Summary stats
total_wait = sum(s.total_wait_minutes for s in result.bus_schedules)
max_wait = max(s.total_wait_minutes for s in result.bus_schedules)
avg_wait = total_wait / len(result.bus_schedules) if result.bus_schedules else 0
max_trip = max(s.total_trip_minutes for s in result.bus_schedules)

col1, col2, col3, col4 = st.columns(4)
col1.metric("Total Wait (all buses)", fmt_duration(total_wait))
col2.metric("Avg Wait per Bus", fmt_duration(avg_wait))
col3.metric("Max Individual Wait", fmt_duration(max_wait))
col4.metric("Longest Trip", fmt_duration(max_trip))

# Per-bus detail
for sched in result.bus_schedules:
    bus = sched.bus
    with st.expander(
        f"{'🟢' if sched.total_wait_minutes == 0 else '🟡' if sched.total_wait_minutes <= 30 else '🔴'} "
        f"{bus.id}  |  {bus.operator.upper()}  |  {bus.direction}  |  "
        f"Depart {fmt_time(bus.departure)} → Arrive {fmt_time(sched.arrival_time)}  |  "
        f"Wait: {fmt_duration(sched.total_wait_minutes)}  |  "
        f"Trip: {fmt_duration(sched.total_trip_minutes)}"
    ):
        # Build timeline table
        timeline = []

        # Departure row
        timeline.append({
            "Event": "🚏 Depart",
            "Location": bus.origin,
            "Time": fmt_time(bus.departure),
            "Duration": "—",
            "Wait": "—",
            "Range After": f"{route.battery_range_km:.0f} km",
        })

        for ev in sched.charging_events:
            # Arrival at station
            timeline.append({
                "Event": "📍 Arrive at station",
                "Location": f"Station {ev.station_id}",
                "Time": fmt_time(ev.arrival_time),
                "Duration": "—",
                "Wait": fmt_duration(ev.wait_minutes) if ev.wait_minutes > 0 else "—",
                "Range After": f"{ev.range_on_arrival_km:.0f} km",
            })

            # Charging
            timeline.append({
                "Event": "⚡ Charging",
                "Location": f"Station {ev.station_id}",
                "Time": f"{fmt_time(ev.charging_start)} → {fmt_time(ev.charging_end)}",
                "Duration": f"{route.charging_time_min:.0f}m",
                "Wait": "—",
                "Range After": f"{route.battery_range_km:.0f} km",
            })

        # Arrival row
        timeline.append({
            "Event": "🏁 Arrive",
            "Location": bus.destination,
            "Time": fmt_time(sched.arrival_time),
            "Duration": "—",
            "Wait": "—",
            "Range After": "—",
        })

        st.dataframe(
            pd.DataFrame(timeline),
            use_container_width=True,
            hide_index=True,
        )

        # Summary bar
        st.markdown(
            f"**Summary:** Travel {fmt_duration(sched.total_travel_minutes)} + "
            f"Charging {fmt_duration(len(sched.charging_events) * route.charging_time_min)} + "
            f"Wait {fmt_duration(sched.total_wait_minutes)} = "
            f"**{fmt_duration(sched.total_trip_minutes)} total**"
        )

# ---------------------------------------------------------------------------
# Section 3: Per-Station View
# ---------------------------------------------------------------------------
st.header("🏗️ Per-Station Charging Queue")
st.markdown("Order in which buses charged at each station.")

station_tabs = st.tabs([f"Station {sid}" for sid in ["A", "B", "C", "D"]])

for tab, station_id in zip(station_tabs, ["A", "B", "C", "D"]):
    with tab:
        log = result.station_logs.get(station_id)
        if not log or not log.events:
            st.info(f"No buses charged at Station {station_id}")
            continue

        queue_data = []
        for i, ev in enumerate(log.events, 1):
            queue_data.append({
                "#": i,
                "Bus ID": ev["bus_id"],
                "Operator": ev["operator"].upper(),
                "Direction": ev["direction"],
                "Arrival": fmt_time(ev["arrival"]),
                "Charge Start": fmt_time(ev["charge_start"]),
                "Charge End": fmt_time(ev["charge_end"]),
                "Wait (min)": f"{ev['wait_min']:.0f}",
            })

        st.dataframe(
            pd.DataFrame(queue_data),
            use_container_width=True,
            hide_index=True,
        )

        # Station summary
        total_buses = len(log.events)
        total_station_wait = sum(ev["wait_min"] for ev in log.events)
        max_station_wait = max(ev["wait_min"] for ev in log.events)
        first_charge = fmt_time(log.events[0]["charge_start"])
        last_charge = fmt_time(log.events[-1]["charge_end"])

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Buses Charged", total_buses)
        col2.metric("Total Wait", fmt_duration(total_station_wait))
        col3.metric("Max Wait", fmt_duration(max_station_wait))
        col4.metric("Active Period", f"{first_charge} – {last_charge}")


# ---------------------------------------------------------------------------
# Section 4: Visual Timeline (Gantt Chart)
# ---------------------------------------------------------------------------
st.header("📊 Visual Timeline")
st.markdown("Gantt chart showing each bus's journey with travel, charging, and wait segments.")

fig = go.Figure()

# Reference time: earliest departure across all buses (robust against sort order)
ref_time = min(s.bus.departure for s in result.bus_schedules)

# Build Gantt bars for each bus
for idx, sched in enumerate(reversed(result.bus_schedules)):
    bus = sched.bus
    ordered = route.ordered_station_ids(bus.direction)
    cumulative = route.cumulative_distances(bus.direction)
    color = get_operator_color(bus.operator)
    bus_label = f"{bus.id} ({bus.operator.upper()})"

    # Departure → first event or arrival
    prev_time = bus.departure
    prev_station = ordered[0]

    events = sched.charging_events
    for ev in events:
        # Travel segment (departure/prev station → station)
        fig.add_trace(go.Bar(
            y=[bus_label],
            x=[(ev.arrival_time - prev_time).total_seconds() / 60],
            base=[(prev_time - ref_time).total_seconds() / 60],
            orientation='h',
            marker_color=color,
            opacity=0.6,
            name="Travel",
            showlegend=False,
            hovertemplate=(
                f"<b>{bus.id}</b><br>"
                f"Travel: {fmt_time(prev_time)} → {fmt_time(ev.arrival_time)}<br>"
                f"To: Station {ev.station_id}<extra></extra>"
            ),
        ))

        # Wait segment (if any)
        if ev.wait_minutes > 0:
            fig.add_trace(go.Bar(
                y=[bus_label],
                x=[ev.wait_minutes],
                base=[(ev.arrival_time - ref_time).total_seconds() / 60],
                orientation='h',
                marker_color="#FFD93D",
                opacity=0.8,
                name="Wait",
                showlegend=False,
                hovertemplate=(
                    f"<b>{bus.id}</b><br>"
                    f"Wait at {ev.station_id}: {ev.wait_minutes:.0f} min<br>"
                    f"{fmt_time(ev.arrival_time)} → {fmt_time(ev.charging_start)}<extra></extra>"
                ),
            ))

        # Charging segment
        fig.add_trace(go.Bar(
            y=[bus_label],
            x=[route.charging_time_min],
            base=[(ev.charging_start - ref_time).total_seconds() / 60],
            orientation='h',
            marker_color="#2ECC71",
            opacity=0.9,
            name="Charging",
            showlegend=False,
            hovertemplate=(
                f"<b>{bus.id}</b><br>"
                f"Charge at {ev.station_id}: {fmt_time(ev.charging_start)} → {fmt_time(ev.charging_end)}<extra></extra>"
            ),
        ))

        prev_time = ev.charging_end

    # Final leg to destination
    if sched.arrival_time:
        fig.add_trace(go.Bar(
            y=[bus_label],
            x=[(sched.arrival_time - prev_time).total_seconds() / 60],
            base=[(prev_time - ref_time).total_seconds() / 60],
            orientation='h',
            marker_color=color,
            opacity=0.6,
            name="Travel",
            showlegend=False,
            hovertemplate=(
                f"<b>{bus.id}</b><br>"
                f"Travel: {fmt_time(prev_time)} → {fmt_time(sched.arrival_time)}<br>"
                f"To: {bus.destination}<extra></extra>"
            ),
        ))

# Add legend entries
fig.add_trace(go.Bar(y=[None], x=[0], marker_color="#FF6B6B", name="KPN", showlegend=True))
fig.add_trace(go.Bar(y=[None], x=[0], marker_color="#4ECDC4", name="Freshbus", showlegend=True))
fig.add_trace(go.Bar(y=[None], x=[0], marker_color="#45B7D1", name="Flixbus", showlegend=True))
fig.add_trace(go.Bar(y=[None], x=[0], marker_color="#FFD93D", name="Wait", showlegend=True))
fig.add_trace(go.Bar(y=[None], x=[0], marker_color="#2ECC71", name="Charging", showlegend=True))

fig.update_layout(
    title="Bus Journey Timeline",
    xaxis_title="Minutes from first departure",
    barmode="stack",
    height=max(400, len(result.bus_schedules) * 28 + 100),
    showlegend=True,
    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    margin=dict(l=150),
)

st.plotly_chart(fig, use_container_width=True)


# ---------------------------------------------------------------------------
# Section 5: Operator Statistics
# ---------------------------------------------------------------------------
st.header("📈 Operator Statistics")
st.markdown("Comparison of scheduling metrics across bus operators.")

# Compute operator stats
operator_stats: dict[str, dict] = defaultdict(lambda: {
    "buses": 0, "total_wait": 0.0, "max_wait": 0.0, "total_trip": 0.0
})

for sched in result.bus_schedules:
    op = sched.bus.operator
    stats = operator_stats[op]
    stats["buses"] += 1
    stats["total_wait"] += sched.total_wait_minutes
    stats["max_wait"] = max(stats["max_wait"], sched.total_wait_minutes)
    stats["total_trip"] += sched.total_trip_minutes

op_table = []
for op in sorted(operator_stats.keys()):
    stats = operator_stats[op]
    avg_wait = stats["total_wait"] / max(stats["buses"], 1)
    avg_trip = stats["total_trip"] / max(stats["buses"], 1)
    op_table.append({
        "Operator": op.upper(),
        "Buses": stats["buses"],
        "Total Wait": fmt_duration(stats["total_wait"]),
        "Avg Wait": fmt_duration(avg_wait),
        "Max Wait": fmt_duration(stats["max_wait"]),
        "Avg Trip": fmt_duration(avg_trip),
    })

st.dataframe(
    pd.DataFrame(op_table),
    use_container_width=True,
    hide_index=True,
)


# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------
st.divider()
st.caption(
    "Bus Charging Scheduler • Built with Python + Streamlit • "
    "Exponent Energy SDE Assessment"
)
