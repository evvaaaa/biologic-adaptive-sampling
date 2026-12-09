"""Figure builders shared by web views and self-contained reports."""

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .analytics import observed_peaks, trial_rows


def surface_figure(experiment: dict, rows: list[dict], peaks: list[dict]) -> go.Figure | None:
    surface = experiment.get("response_surface")
    if surface is None:
        return None
    figure = make_subplots(
        rows=2,
        cols=1,
        subplot_titles=("Predicted current (µA)", "Uncertainty · standard deviation (µA)"),
        vertical_spacing=0.18,
    )
    for number, (key, scale) in enumerate((("mean", "Viridis"), ("std", "Magma")), 1):
        figure.add_trace(
            go.Heatmap(
                x=surface["measurement_potential"],
                y=surface["initial_potential"],
                z=surface[key],
                colorscale=scale,
                zmin=0 if key == "std" else None,
                colorbar={
                    "title": {"text": "µA"},
                    "len": 0.41,
                    "y": 0.795 if number == 1 else 0.205,
                },
                hovertemplate=(
                    "Measurement: %{x:.4f} V<br>Initial: %{y:.4f} V<br>"
                    + ("Predicted current" if key == "mean" else "Standard deviation")
                    + ": %{z:.4g} µA<extra></extra>"
                ),
                name=key,
                uid=f"surface-{key}",
            ),
            row=number,
            col=1,
        )
        for phase, color in (
            ("space-filling", "#2563eb"),
            ("adaptive", "#ea580c"),
            ("not recorded", "#64748b"),
        ):
            points = [
                (potential, row["initial_potential"], row["trial_index"] + 1, value)
                for row in rows
                if row["phase"] == phase
                for index, potential in enumerate(experiment["config"]["voltage_grid"])
                if (value := row.get(f"current_{index:03d}")) is not None
            ]
            if not points:
                continue
            figure.add_trace(
                go.Scatter(
                    x=[p[0] for p in points],
                    y=[p[1] for p in points],
                    mode="markers",
                    customdata=[[p[2], p[3]] for p in points],
                    name=phase,
                    uid=f"surface-{number}-{phase}",
                    legendgroup=phase,
                    showlegend=number == 1,
                    marker={"size": 5, "color": color, "line": {"color": "white", "width": 0.8}},
                    hovertemplate=(
                        "Scan %{customdata[0]}<br>Measurement: %{x:.4f} V"
                        "<br>Initial: %{y:.4f} V"
                        "<br>Measured current: %{customdata[1]:.4g} µA"
                        "<extra>%{fullData.name}</extra>"
                    ),
                ),
                row=number,
                col=1,
            )
    voltage = surface["measurement_potential"]
    regions = [("Full potential range", [voltage[0], voltage[-1]])]
    for peak in peaks:
        center = peak["index"]
        regions.append(
            (
                f"Peak region near {voltage[center]:.3f} V",
                [voltage[max(0, center - 3)], voltage[min(len(voltage) - 1, center + 3)]],
            )
        )
    figure.update_xaxes(title_text="Measurement potential (V)", range=regions[0][1])
    figure.update_yaxes(
        title_text="Initial potential (V)",
        range=[surface["initial_potential"][0], surface["initial_potential"][-1]],
    )
    figure.update_layout(
        template="plotly_white",
        height=850,
        margin={"t": 125, "b": 60},
        legend={"orientation": "h", "y": 1.12},
        updatemenus=[
            {
                "type": "dropdown",
                "x": 0,
                "y": 1.22,
                "xanchor": "left",
                "yanchor": "top",
                "buttons": [
                    {
                        "label": label,
                        "method": "relayout",
                        "args": [
                            {
                                "xaxis.range": bounds,
                                "xaxis2.range": bounds,
                                "xaxis.autorange": False,
                                "xaxis2.autorange": False,
                            }
                        ],
                    }
                    for label, bounds in regions
                ],
            }
        ],
    )
    return figure


def build_figures(experiment: dict) -> dict:
    rows = trial_rows(experiment)
    indices = [row["trial_index"] for row in rows]
    phases = [row["phase"] for row in rows]
    colors = {"space-filling": "#2563eb", "adaptive": "#ea580c", "not recorded": "#64748b"}
    scans = [index + 1 for index in indices]
    voltage = experiment["config"]["voltage_grid"]
    figure = make_subplots(
        rows=1,
        cols=3,
        subplot_titles=(
            "Voltage windows and starts",
            "Acquisition time",
            "Expected variance reduction<br>per acquisition second",
        ),
        horizontal_spacing=0.1,
    )
    # Each horizontal segment is the measured voltage window; its dot is the
    # initial potential. Color identifies initialization versus adaptive sampling.
    for phase in dict.fromkeys(phases):
        x, y = [], []
        starts, numbers = [], []
        for row, label in zip(rows, phases, strict=True):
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

    durations = [row.get("scan_seconds") for row in rows]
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
    scores = [row.get("expected_reduction_per_second") for row in rows]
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

    peaks = observed_peaks(rows, voltage)
    peak_figure = None
    if peaks:
        columns = min(2, len(peaks))
        peak_figure = make_subplots(
            rows=int(np.ceil(len(peaks) / columns)),
            cols=columns,
            subplot_titles=[f"Observed peak near {voltage[peak['index']]:.3f} V" for peak in peaks],
            vertical_spacing=min(0.18, 0.4 / int(np.ceil(len(peaks) / columns))),
        )
        rows_by_trial = {int(row["trial_index"]): row for row in rows}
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
                            row.get(f"current_{i:03d}") for i in range(*local.indices(len(voltage)))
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

    curves = go.Figure()
    for row in rows:
        curves.add_trace(
            go.Scatter(
                x=voltage,
                y=[row.get(f"current_{i:03d}") for i in range(len(voltage))],
                name=f"Scan {row['trial_index'] + 1} ({row['phase']})",
                uid=str(row["trial_index"]),
                mode="lines+markers",
                connectgaps=False,
            )
        )
    curves.update_layout(
        template="plotly_white", height=440, xaxis_title="Potential (V)", yaxis_title="Current (µA)"
    )
    figures = {
        "curves": curves,
        "overview": figure,
        "peaks": peak_figure,
        "surface": surface_figure(experiment, rows, peaks),
    }
    for item in figures.values():
        if item is not None:
            item.update_layout(uirevision=experiment["experiment_id"])
    return {"figures": figures, "peak_count": len(peaks), "rows": rows}
