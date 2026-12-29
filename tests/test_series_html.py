import json
import sys

import pytest
import test_experience_review

from outerloop.cli import main
from outerloop.series_html import render_series_html
from outerloop.series_trends import analyze_series_trends

campaign = test_experience_review.campaign


def _embedded(html):
    raw = html.split('<script type="application/json" id="report">', 1)[1].split("</script>", 1)[0]
    return json.loads(raw)


def test_cli_emits_standalone_report_from_exact_json(campaign, tmp_path, monkeypatch):
    roots = [campaign("v1"), campaign("v2", "v1", score=0.5)]
    dest, page = tmp_path / "trends.json", tmp_path / "trends.html"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "outerloop",
            "series-trends",
            "--campaigns",
            *map(str, roots),
            "--output",
            str(dest),
            "--html",
            str(page),
        ],
    )
    assert main() == 0
    body = page.read_text(encoding="utf-8")
    assert _embedded(body) == json.loads(dest.read_bytes()) == analyze_series_trends(roots)
    assert "<td>v2</td>" in body and "多代演化对比" in body
    assert "default-src 'none'" in body
    assert "<script src=" not in body and ".innerHTML" not in body
    dest.unlink()
    assert main() == 3
    assert not dest.exists() and page.read_text(encoding="utf-8") == body


def test_untrusted_identifiers_remain_text(campaign):
    report = analyze_series_trends([campaign("v1"), campaign("v2", "v1")])
    label = '</script><script>alert("危&险")</script>'
    report["generations"][0]["items"][0]["item_id"] = label
    report["generations"][0]["version"] = label
    html = render_series_html(report)
    assert label not in html and "&lt;/script&gt;" in html
    assert _embedded(html) == report
    report["independent_replicates"] = True
    with pytest.raises(ValueError, match="sequential"):
        render_series_html(report)
