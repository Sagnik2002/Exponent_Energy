# 🔋 Bus Charging Scheduler

A scheduling system for electric bus charging across a fixed route with shared charging stations. Built with Python + Streamlit.

## Quick Start

### Prerequisites
- Python 3.10+

### Install & Run

```bash
# Clone the repo
git clone <repo-url>
cd bus-charging-scheduler

# Install dependencies
pip install -r requirements.txt

# Run the app
streamlit run app.py
```

The app opens at `http://localhost:8501`. Select a scenario from the dropdown to see the scheduler in action.

### Validate All Scenarios

```bash
python validate_all.py
```

This runs 5 checks on all 5 scenarios:
1. **Range constraints**: no leg > 240 km between charges
2. **Charger conflicts**: no overlapping charges at the same station
3. **Timeline consistency**: all times are chronologically ordered
4. **Minimum stops**: every bus has at least 2 charging stops
5. **Travel time accuracy**: travel times match distances at 60 km/h

---

## Project Structure

```
├── app.py                    # Streamlit UI (5 views)
├── requirements.txt          # Python dependencies
├── config/
│   └── route.json            # Route, stations, physical constants
├── scenarios/
│   ├── scenario_1.json       # Even spacing (baseline)
│   ├── scenario_2.json       # Bunched start
│   ├── scenario_3.json       # Asymmetric load
│   ├── scenario_4.json       # Operator-heavy (operator weight = 2.0)
│   └── scenario_5.json       # Worst case convergence
├── scheduler/
│   ├── __init__.py
│   ├── models.py             # Data classes (Bus, RouteConfig, etc.)
│   ├── loader.py             # JSON → typed models
│   ├── rules.py              # Pluggable scoring rules + RULE_REGISTRY
│   └── engine.py             # Two-phase greedy scheduler
├── test_engine.py            # Quick smoke test
├── validate_all.py           # Comprehensive validation (5 checks × 5 scenarios)
├── README.md
└── ARCHITECTURE.md
```

---

## How to Change a Weight

Weights are stored in each scenario's JSON file. To change a weight:

1. Open the scenario file (e.g., `scenarios/scenario_1.json`)
2. Modify the `weights` section:

```json
{
  "weights": {
    "individual_wait": 1.0,
    "operator_fairness": 2.0,
    "overall_efficiency": 1.0
  }
}
```

3. Reload the app — the scheduler re-runs with the new weights.

**That's it. One value in one obvious place.**

---

## How to Add a New Rule

Rules live in `scheduler/rules.py`. To add a new rule:

### Step 1: Write the rule function

```python
# In scheduler/rules.py

def priority_bus_rule(context: dict) -> float:
    """
    Priority buses get higher scores.
    Requires 'is_priority' field in bus data.
    """
    is_priority = context.get("is_priority", False)
    return 10.0 if is_priority else 0.0
```

### Step 2: Register it

```python
# In scheduler/rules.py, add to RULE_REGISTRY:

RULE_REGISTRY = {
    "individual_wait": individual_wait_rule,
    "operator_fairness": operator_fairness_rule,
    "overall_efficiency": overall_efficiency_rule,
    "priority_bus": priority_bus_rule,           # ← new
}
```

### Step 3: Add the weight to your scenario

```json
{
  "weights": {
    "individual_wait": 1.0,
    "operator_fairness": 1.0,
    "overall_efficiency": 1.0,
    "priority_bus": 3.0
  }
}
```

**No engine changes needed.** The engine automatically picks up any rule registered in `RULE_REGISTRY` and multiplies it by the corresponding weight from the scenario.

---

## How to Add a New Scenario

1. Create a new file in `scenarios/` (e.g., `scenario_6.json`)
2. Follow the same format — buses, weights, name, description
3. The app automatically discovers all `scenario_*.json` files

---

## How to Modify the Route

Edit `config/route.json`:

- **Add a station**: Add to `stations` array + add segments connecting it
- **Change distances**: Modify `distance_km` in the relevant segment
- **Add chargers**: Change `chargers` count for any station
- **Change speed/range/charging time**: Modify the top-level constants

No code changes needed for any of these.

---

## Scenarios

| # | Name | Description | Weights |
|---|------|-------------|---------|
| 1 | Even spacing | 15-min spacing, baseline | All 1.0 |
| 2 | Bunched start | 8-min clusters, heavy early contention | All 1.0 |
| 3 | Asymmetric load | 10 BK + 4 KB buses | All 1.0 |
| 4 | Operator-heavy | KPN dominates BK fleet | operator=2.0 |
| 5 | Worst case | All 20 in 72-min window | All 1.0 |

---

## UI Views

The app provides 5 views:

1. **Scenario Input** — displays the raw bus data being fed to the scheduler
2. **Per-Bus Timetable** — expandable timeline for each bus showing every event
3. **Per-Station Queue** — tabbed view showing charge order at each station A/B/C/D
4. **Visual Timeline** — Plotly Gantt chart showing all buses' journeys visually
5. **Operator Statistics** — wait/trip metrics aggregated by operator
