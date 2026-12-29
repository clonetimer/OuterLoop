"""Self-contained, offline visualization of a validated series-trends report."""

from __future__ import annotations

import json
from html import escape
from importlib.resources import files


def render_series_html(report: dict) -> str:
    if report["analysis"] != "sequential_descriptive" or report["independent_replicates"] is not False:
        raise ValueError("expected a sequential series report")
    # Never insert untrusted labels as HTML or executable JavaScript.
    data = json.dumps(report, allow_nan=False, ensure_ascii=True, separators=(",", ":"))
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    rows = "".join(
        f"<tr><td>{escape(g['version'])}</td><td>{g['r0_mean']:.3f}</td>"
        f"<td>{g['r1_mean']:.3f}</td><td>{g['critical_regressions_vs_best']}</td></tr>"
        for g in report["generations"]
    )
    template = files("outerloop").joinpath("series_report.html").read_text(encoding="utf-8")
    return template.replace("<!--ROWS-->", rows).replace("<!--DATA-->", data)
