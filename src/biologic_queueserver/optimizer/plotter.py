"""Offline HTML reports and plots of saved experiments."""

import json
from html import escape
from importlib.resources import files
from pathlib import Path
from string import Template

import numpy as np
import plotly.graph_objects as go
from ax import Client
from plotly.subplots import make_subplots
from scipy.signal import find_peaks

from .settings import PARAMETERS


def observed_peaks(summary, voltage: list[float]) -> list[dict]:
    """Group local maxima in saved measured curves, without simulator knowledge."""
    traces = []
    for row in summary.to_dict("records"):
        current = np.array(
            [row.get(f"current_{i:03d}") for i in range(len(voltage))], dtype=float
        )
        valid = np.isfinite(current)
        # A peak at the edge of a measured window is not a resolved maximum.
        boundaries = np.flatnonzero(np.diff(np.r_[False, valid, False]))
        for start, stop in zip(boundaries[::2], boundaries[1::2], strict=True):
            segment = current[start:stop]
            if len(segment) < 3:
                continue
            peaks, properties = find_peaks(segment, prominence=0.02)
            for peak, prominence in zip(peaks, properties["prominences"], strict=True):
                traces.append(
                    {
                        "index": int(start + peak),
                        "trial": int(row["trial_index"]),
                        "prominence": float(prominence),
                    }
                )
    clusters: list[list[dict]] = []
    for peak in sorted(traces, key=lambda item: item["index"]):
        if clusters and peak["index"] - clusters[-1][0]["index"] <= 1:
            clusters[-1].append(peak)
        else:
            clusters.append([peak])
    return [
        {
            "index": max(cluster, key=lambda item: item["prominence"])["index"],
            "best": max(cluster, key=lambda item: item["prominence"]),
            "trials": {item["trial"] for item in cluster},
        }
        for cluster in clusters
    ]


def write_report(snapshot: Path) -> Path:
    """Make an offline HTML report from a saved Ax client, without running scans."""
    # Read the native client for actual parameters/status/measurements. The
    # companion manifest supplies phase labels, run UIDs, and acquisition scores,
    # which are external-policy diagnostics rather than Ax objective values.
    client = Client.load_from_json_file(str(snapshot))
    summary = client.summarize().sort_values("trial_index")
    saved = json.loads(snapshot.read_text())["experiment"]
    config = json.loads(saved["description"])
    stem = snapshot.name.removesuffix(".completed.json").removesuffix(".partial.json")
    manifest_path = snapshot.with_name(f"{stem}.runs.json")
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    diagnostics = {record["trial"]: record for record in manifest["records"]} if manifest else {}
    run_uids = (
        dict(zip([r["trial"] for r in manifest["records"]], manifest["run_uids"], strict=True))
        if manifest
        else {}
    )
    phases = [
        diagnostics.get(index, {}).get("phase", "not recorded") for index in summary["trial_index"]
    ]
    colors = {"space-filling": "#2563eb", "adaptive": "#ea580c", "not recorded": "#64748b"}
    scans = (summary["trial_index"] + 1).tolist()
    voltage = config["voltage_grid"]
    figure = make_subplots(
        rows=1,
        cols=3,
        subplot_titles=(
            "Voltage windows and initial potentials",
            "Simulated physical acquisition time",
            "Predicted uncertainty reduction / simulated second",
        ),
        horizontal_spacing=0.1,
    )
    # Each horizontal segment is the measured voltage window; its dot is the
    # initial potential. Color identifies initialization versus adaptive sampling.
    for phase in dict.fromkeys(phases):
        x, y = [], []
        starts, numbers = [], []
        for row, label in zip(summary.to_dict("records"), phases, strict=True):
            if label == phase:
                number = row["trial_index"] + 1
                x.extend([row["lower_vertex_potential"], row["upper_vertex_potential"], None])
                y.extend([number, number, None])
                starts.append(row["initial_potential"])
                numbers.append(number)
        figure.add_trace(
            go.Scatter(
                x=x,
                y=y,
                mode="lines",
                line={"color": colors[phase]},
                showlegend=False,
                hoverinfo="skip",
            ),
            row=1,
            col=1,
        )
        figure.add_trace(
            go.Scatter(
                x=starts,
                y=numbers,
                mode="markers",
                name=phase,
                marker={"color": colors[phase], "size": 9},
                hovertemplate="Scan %{y}<br>Initial: %{x:.4f} V<extra>%{fullData.name}</extra>",
            ),
            row=1,
            col=1,
        )

    durations = summary["scan_seconds"].tolist()
    figure.add_trace(
        go.Bar(
            x=scans,
            y=durations,
            marker_color=[colors[p] for p in phases],
            showlegend=False,
            hovertemplate="Scan %{x}<br>%{y:.3f} s<extra></extra>",
        ),
        row=1,
        col=2,
    )
    scores = [
        diagnostics.get(index, {}).get("expected_reduction_per_second")
        for index in summary["trial_index"]
    ]
    figure.add_trace(
        go.Scatter(
            x=scans,
            y=scores,
            mode="lines+markers",
            connectgaps=False,
            line={"color": colors["adaptive"]},
            showlegend=False,
            hovertemplate="Scan %{x}<br>Expected rate: %{y:.5g}<extra></extra>",
        ),
        row=1,
        col=3,
    )
    figure.update_xaxes(title_text="Potential (V)", row=1, col=1)
    figure.update_yaxes(title_text="Scan number", autorange="reversed", dtick=1, row=1, col=1)
    for column in (2, 3):
        figure.update_xaxes(title_text="Scan number", dtick=1, row=1, col=column)
    figure.update_yaxes(title_text="Seconds", row=1, col=2)
    figure.update_yaxes(title_text="Expected variance reduction / s", row=1, col=3)
    figure.update_layout(
        template="plotly_white",
        height=480,
        margin={"t": 70, "b": 70},
        legend={"orientation": "h", "y": 1.12},
    )

    peaks = observed_peaks(summary, voltage)
    peak_plot = ""
    if peaks:
        columns = min(2, len(peaks))
        peak_figure = make_subplots(
            rows=int(np.ceil(len(peaks) / columns)),
            cols=columns,
            subplot_titles=[f"Observed peak near {voltage[peak['index']]:.3f} V" for peak in peaks],
            vertical_spacing=min(0.18, 0.4 / int(np.ceil(len(peaks) / columns))),
        )
        rows_by_trial = {int(row["trial_index"]): row for row in summary.to_dict("records")}
        for position, peak in enumerate(peaks):
            plot_row, plot_col = divmod(position, columns)
            center = peak["index"]
            local = slice(max(0, center - 2), min(len(voltage), center + 3))
            best_trial = peak["best"]["trial"]
            for trial in sorted(peak["trials"] - {best_trial}):
                row = rows_by_trial[trial]
                peak_figure.add_trace(
                    go.Scatter(
                        x=voltage[local],
                        y=[
                            row.get(f"current_{i:03d}")
                            for i in range(*local.indices(len(voltage)))
                        ],
                        mode="lines+markers",
                        line={"color": "#94a3b8", "width": 1},
                        marker={"size": 4},
                        name=f"Scan {trial + 1}",
                        showlegend=False,
                        connectgaps=False,
                    ),
                    row=plot_row + 1,
                    col=plot_col + 1,
                )
            row = rows_by_trial[best_trial]
            peak_figure.add_trace(
                go.Scatter(
                    x=voltage[local],
                    y=[row.get(f"current_{i:03d}") for i in range(*local.indices(len(voltage)))],
                    mode="lines+markers",
                    line={"color": "#dc2626", "width": 3},
                    marker={"size": 6},
                    name=f"Clearest peak: scan {best_trial + 1}",
                    showlegend=False,
                    connectgaps=False,
                ),
                row=plot_row + 1,
                col=plot_col + 1,
            )
            peak_figure.update_xaxes(title_text="Potential (V)", row=plot_row + 1, col=plot_col + 1)
            peak_figure.update_yaxes(
                title_text="Current (microampere)", row=plot_row + 1, col=plot_col + 1
            )
        peak_figure.update_layout(
            template="plotly_white",
            height=330 * int(np.ceil(len(peaks) / columns)),
            margin={"t": 70, "b": 50},
        )
        peak_plot = peak_figure.to_html(
            full_html=False, include_plotlyjs=False, config={"responsive": True}
        )

    # Include the exact per-trial settings alongside the plots. mean_current is
    # recorded for inspection, not a discovery score or the policy's objective.
    table = summary[
        ["trial_index", "trial_status", *PARAMETERS, "scan_seconds", "mean_current"]
    ].copy()
    table.insert(1, "phase", phases)
    table["expected_reduction_per_second"] = scores
    table["Tiled run UID"] = [
        run_uids.get(index, "not recorded") for index in summary["trial_index"]
    ]
    table = table.rename(columns={"trial_index": "Ax trial (zero-based)"})
    completed = int((summary["trial_status"] == "COMPLETED").sum())
    title = escape(saved["name"])
    # Embed Plotly itself: these reports work offline and do not send data to a CDN.
    plot = figure.to_html(full_html=False, include_plotlyjs=True, config={"responsive": True})
    template = Template(files(__package__).joinpath("report.html").read_text(encoding="utf-8"))
    report = template.substitute(
        title=title,
        completed=completed,
        trials=len(summary),
        space_filling=phases.count("space-filling"),
        adaptive=phases.count("adaptive"),
        duration=f"{sum(durations):.2f}",
        source=escape(snapshot.name),
        plot=plot,
        peak_count=len(peaks),
        peak_plot=peak_plot,
        no_peaks_message=(
            "No resolved peaks were detected in the saved measurements." if not peaks else ""
        ),
        provenance_note=(
            "Phase/score/run provenance was not saved alongside this client."
            if manifest is None else ""
        ),
        table=table.to_html(
            index=False, float_format=lambda value: f"{value:.6g}", na_rep="not recorded"
        ),
        config=escape(json.dumps(config, indent=2)),
    )
    destination = snapshot.with_name(f"{stem}.html")
    temporary = destination.with_suffix(".html.tmp")
    temporary.write_text(report)
    temporary.replace(destination)
    return destination
