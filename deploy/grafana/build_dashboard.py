"""Generate dashboards/neuron-doctor.json. Run: python deploy/grafana/build_dashboard.py"""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
HK = '{netuid=~"$netuid", label=~"$label"}'
SN = '{netuid=~"$netuid"}'
NO_WATCH = "no watched hotkeys yet (add them under watch: in config.yaml)"
_id = [0]


def nid():
    _id[0] += 1
    return _id[0]


def last(metric, sel, by):
    return f"max by ({by}) (last_over_time({metric}{sel}[30m]))"


def target(expr, legend="", instant=False, fmt=None):
    t = {"refId": "A", "datasource": DS, "expr": expr, "legendFormat": legend}
    if instant:
        t["instant"] = True
        t["range"] = False
    if fmt:
        t["format"] = fmt
    return t


def row(title, y):
    return {"id": nid(), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def stat(title, expr, x, y, w=4, h=4, steps=None, unit="none", no_value=None, legend="",
         decimals=None, mappings=None, color_mode="value"):
    d = {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps or [
        {"color": "text", "value": None}]}}
    if no_value:
        d["noValue"] = no_value
    if decimals is not None:
        d["decimals"] = decimals
    if mappings:
        d["mappings"] = mappings
    return {"id": nid(), "type": "stat", "title": title, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [target(expr, legend)],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": color_mode,
                        "graphMode": "none", "textMode": "auto"}}


def series(title, targets, x, y, w=12, h=8, unit="none", no_value=None, extra=None):
    d = {"unit": unit}
    if no_value:
        d["noValue"] = no_value
    if extra:
        d.update(extra)
    for i, t in enumerate(targets):
        t["refId"] = "ABCDEFGH"[i]
    return {"id": nid(), "type": "timeseries", "title": title, "datasource": DS,
            "gridPos": {"x": x, "y": y, "w": w, "h": h}, "targets": targets,
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"},
                        "tooltip": {"mode": "multi"}}}


def table(title, expr, columns, x, y, w=12, h=9, no_value="nothing to show", sort=None):
    order = {c: i for i, c in enumerate(columns)}
    exclude = {"Time": True, "Value": True, "__name__": True, "job": True, "instance": True}
    p = {"id": nid(), "type": "table", "title": title, "datasource": DS,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": [target(expr, instant=True, fmt="table")],
         "fieldConfig": {"defaults": {"noValue": no_value}, "overrides": []},
         "options": {"showHeader": True, "cellHeight": "sm"},
         "transformations": [{"id": "organize", "options": {
             "excludeByName": exclude, "indexByName": order, "renameByName": columns}}]}
    if sort:
        p["options"]["sortBy"] = [{"displayName": columns.get(sort, sort), "desc": False}]
    return p


health_steps = [{"color": "text", "value": None}, {"color": "red", "value": 0},
                {"color": "orange", "value": 50}, {"color": "green", "value": 85}]
rank_steps = [{"color": "text", "value": None}, {"color": "green", "value": -1},
              {"color": "red", "value": 1}, {"color": "orange", "value": 2},
              {"color": "green", "value": 4}]

panels = [
    {"id": nid(), "type": "text", "title": "", "gridPos": {"x": 0, "y": 0, "w": 24, "h": 3},
     "options": {"mode": "markdown", "content":
                 "## 🩺 Neuron Doctor\n"
                 "Why is a Bittensor miner or validator not earning, and how close is it to "
                 "deregistration? Every finding cites the on-chain evidence it rests on. "
                 "Read-only: public chain data, no keys."}},
    row("Overview", 3),
    stat("Monitored subnets", f"count({last('neuron_doctor_subnet_uids', SN, 'netuid')})", 0, 4),
    stat("Registered neurons", f"sum({last('neuron_doctor_subnet_uids', SN, 'netuid')})", 4, 4),
    stat("Watched hotkeys",
         f"count({last('neuron_doctor_health_score', SN, 'label')}) or vector(0)", 8, 4),
    stat("Critical findings now",
         'sum(neuron_doctor_finding{netuid=~"$netuid", severity="critical"}) or vector(0)',
         12, 4, steps=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
    stat("Registrations per day (all shown subnets)",
         f"sum({last('neuron_doctor_subnet_registrations_per_day', SN, 'netuid')})", 16, 4,
         decimals=0),
    stat("Minutes since last snapshot",
         f"(time() - max(neuron_doctor_last_snapshot_timestamp{SN})) / 60", 20, 4,
         steps=[{"color": "green", "value": None}, {"color": "orange", "value": 30},
                {"color": "red", "value": 60}], decimals=0),
    row("Risk on the subnet", 8),
    table("Next to be evicted (lowest emission, not immune)",
          f"neuron_doctor_eviction_line{SN}",
          {"netuid": "Subnet", "place": "Place", "uid": "UID", "hotkey": "Hotkey",
           "emission_alpha": "Emission (α/epoch)", "registered_days_ago": "Registered (days ago)"},
          0, 9, sort="place"),
    table("Immunity ends within a day",
          f"neuron_doctor_immunity_ending{SN}",
          {"netuid": "Subnet", "uid": "UID", "hotkey": "Hotkey", "hours_left": "Hours left"},
          12, 9, sort="hours_left"),
    series("Registrations per day (eviction pressure)",
           [target(last("neuron_doctor_subnet_registrations_per_day", SN, "netuid"),
                   "subnet {{netuid}}")], 0, 18),
    series("Median miner incentive",
           [target(last("neuron_doctor_subnet_miner_median_incentive", SN, "netuid"),
                   "subnet {{netuid}}")], 12, 18),
    row("Neuron inspector (pick hotkeys with the Hotkey menu)", 26),
    stat("Health score", last("neuron_doctor_health_score", HK, "label"), 0, 27, w=6,
         steps=health_steps, no_value="no watched hotkeys yet", legend="{{label}}"),
    stat("Eviction rank (1 = next out)", last("neuron_doctor_eviction_rank", HK, "label"), 6, 27,
         w=6, steps=rank_steps, no_value="no watched hotkeys yet", legend="{{label}}",
         mappings=[{"type": "value", "options": {"-1": {"text": "immune", "color": "green"}}}]),
    stat("Immunity left (hours)",
         f"{last('neuron_doctor_immunity_blocks_left', HK, 'label')} * 12 / 3600", 12, 27, w=6,
         no_value="no watched hotkeys yet", legend="{{label}}", decimals=1),
    stat("Validators weighting (miners)", last("neuron_doctor_validators_weighting", HK, "label"),
         18, 27, w=6, no_value="no watched hotkeys yet", legend="{{label}}"),
    table("Findings with evidence", f"neuron_doctor_finding{HK}",
          {"label": "Hotkey", "severity": "Severity", "code": "Code", "title": "Finding",
           "netuid": "Subnet"}, 0, 31, no_value="no findings"),
    table("Likely causes and what to do", f"neuron_doctor_cause{HK}",
          {"label": "Hotkey", "cause": "Likely cause", "confidence": "Confidence",
           "fix": "What to do", "netuid": "Subnet"}, 12, 31, no_value="no causes to report"),
    row("Incident timeline", 40),
    {"id": nid(), "type": "state-timeline", "title": "Health over time", "datasource": DS,
     "gridPos": {"x": 0, "y": 41, "w": 24, "h": 7},
     "targets": [target(last("neuron_doctor_health_score", HK, "label"), "{{label}}")],
     "fieldConfig": {"defaults": {"noValue": NO_WATCH, "min": 0, "max": 100, "color": {
         "mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": health_steps}},
         "overrides": []},
     "options": {"showValue": "never", "mergeValues": True, "rowHeight": 0.8}},
    series("Eviction rank over time (lower = closer to eviction)",
           [target(f"{last('neuron_doctor_eviction_rank', HK, 'netuid, hotkey, label')} > 0",
                   "{{label}}")], 0, 48, no_value=NO_WATCH),
    series("Incentive vs subnet median",
           [target(last("neuron_doctor_incentive", HK, "netuid, hotkey, label"), "{{label}}"),
            target(last("neuron_doctor_subnet_miner_median_incentive", SN, "netuid"),
                   "median subnet {{netuid}}")], 12, 48),
    series("Validators weighting the miner",
           [target(last("neuron_doctor_validators_weighting", HK, "netuid, hotkey, label"),
                   "{{label}}")], 0, 56, no_value=NO_WATCH),
    series("Emission (alpha per epoch)",
           [target(last("neuron_doctor_emission_alpha", HK, "netuid, hotkey, label"),
                   "{{label}}")], 12, 56, no_value=NO_WATCH),
    series("Validator: blocks since last weights",
           [target(last("neuron_doctor_blocks_since_weights", HK, "netuid, hotkey, label"),
                   "{{label}}")], 0, 64, no_value=NO_WATCH),
    series("Validator trust (VTrust)",
           [target(last("neuron_doctor_vtrust", HK, "netuid, hotkey, label"), "{{label}}")],
           12, 64, no_value=NO_WATCH, extra={"min": 0, "max": 1}),
]

dashboard = {
    "uid": "neuron-doctor", "title": "Neuron Doctor", "schemaVersion": 39, "version": 2,
    "editable": True, "tags": ["bittensor"], "refresh": "5m",
    "time": {"from": "now-24h", "to": "now"},
    "description": "Evidence-based diagnostics for Bittensor miners and validators.",
    "templating": {"list": [
        {"name": "netuid", "label": "Subnet", "type": "query", "datasource": DS,
         "query": {"query": "label_values(neuron_doctor_last_snapshot_block, netuid)",
                   "refId": "q1"},
         "definition": "label_values(neuron_doctor_last_snapshot_block, netuid)",
         "includeAll": True, "multi": True, "current": {"text": "All", "value": "$__all"},
         "refresh": 2, "sort": 3},
        {"name": "label", "label": "Hotkey", "type": "query", "datasource": DS,
         "query": {"query": 'label_values(neuron_doctor_health_score{netuid=~"$netuid"}, label)',
                   "refId": "q2"},
         "definition": 'label_values(neuron_doctor_health_score{netuid=~"$netuid"}, label)',
         "includeAll": True, "multi": True, "current": {"text": "All", "value": "$__all"},
         "refresh": 2, "sort": 1, "allValue": ".*"},
    ]},
    "panels": panels,
}

out = Path(__file__).parent / "dashboards" / "neuron-doctor.json"
out.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {out} with {len(panels)} panels")
