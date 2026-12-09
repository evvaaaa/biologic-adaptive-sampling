"""Self-contained reports using the dashboard's shared figures and analytics."""

import json
from html import escape
from pathlib import Path

from .analytics import PARAMETERS
from .figures import build_figures

COLUMNS = (
    "trial_index",
    "trial_status",
    "phase",
    *PARAMETERS,
    "scan_seconds",
    "mean_current",
    "expected_reduction_per_second",
    "run_uid",
)
NOTES = (
    "Blue = space-filling; orange = adaptive. Curves show saved grid descriptors, "
    "not full-resolution trajectories. Missing measurements are not zero current. "
    "Peak panels compare nearby resolved local maxima and highlight the largest measured "
    "prominence; they do not count confirmed underlying chemical features. "
    "The policy selects expected GP variance reduction per acquisition second. "
    "Mean current is recorded for inspection and is not the selection criterion."
    " Heatmaps show GP predicted current and latent standard deviation in µA. "
    "Dots mark measured grid points; the region menu zooms to observed peak neighborhoods. "
    "The two model inputs are initial and measurement potential; scan vertices control coverage."
)


def render_report(experiment: dict) -> str:
    result = build_figures(experiment)
    figures = result["figures"]
    plots = []
    for key in ("curves", "overview", "surface", "peaks"):
        figure = figures[key]
        if figure is not None:
            plots.append(
                figure.to_html(
                    full_html=False, include_plotlyjs=not plots, config={"responsive": True}
                )
            )
        elif key == "surface":
            plots.append("<p>No model heatmap saved for these measurements.</p>")
    head = "".join(f"<th>{escape(key)}</th>" for key in COLUMNS)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{escape(str(row[key]) if row.get(key) is not None else 'not recorded')}</td>"
            for key in COLUMNS
        )
        + "</tr>"
        for row in result["rows"]
    )
    title = escape(experiment["name"])
    duration = sum(row.get("scan_seconds") or 0 for row in result["rows"])
    config = escape(json.dumps(experiment["config"], indent=2))
    error = escape(experiment.get("error") or "")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>
<style>body{{font:15px system-ui;margin:2rem auto;max-width:1500px;padding:0 1rem}}
.table{{overflow:auto}}td,th{{border:1px solid #ddd;padding:.5rem;text-align:left}}
table{{border-collapse:collapse;font-size:13px}}pre{{white-space:pre-wrap}}</style></head>
<body><h1>Adaptive CV experiment</h1><p>{title}</p>
<p>Status: {escape(experiment["status"])} | {len(result["rows"])} recorded trials |
{duration:.2f} acquisition seconds | {result["peak_count"]} observed peaks</p>
<p>{error}</p><p>{NOTES}</p>{"".join(plots)}
<h2>Trial settings and observations</h2><div class="table"><table><thead><tr>{head}</tr>
</thead><tbody>{body}</tbody></table></div>
<details><summary>Saved configuration</summary><pre>{config}</pre></details></body></html>"""


def write_report(experiment: dict, directory: Path) -> Path:
    destination = directory / f"{experiment['experiment_id']}.html"
    temporary = destination.with_suffix(".html.tmp")
    temporary.write_text(render_report(experiment))
    temporary.replace(destination)
    return destination
