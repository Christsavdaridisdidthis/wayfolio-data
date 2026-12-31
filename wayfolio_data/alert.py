"""Opens, updates or closes the GitHub issue about failed sources and camera moves to check.

GitHub emails new issues and comments to anyone watching the repository.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

LABEL = "data-update"
PAGE = "https://wayfolio-additionaldata.chrisdidthis.net"
NAMES = {
    "cameras.json": "cameras", "traffic_lights.json": "traffic lights",
    "speed_bumps.json": "speed bumps", "unsealed_roads.bin": "dirt roads",
    "osm_traffic_lights.json": "traffic lights from OpenStreetMap",
}


def label(name: str) -> str:
    if name == "au/junctions.json":
        return "Road junctions"
    if name == "au/tunnels.json":
        return "Road tunnels"
    _, state, file = name.split("/")
    return f"{state.upper()} {NAMES[file]}"


def message(report: dict | None, published: bool, run: str) -> tuple[str, str] | None:
    """The issue's title and text, or None if all is well."""
    link = f"\n\n[See the full log]({run})"
    if report is None:
        return "Data update: the job stopped early", "The job stopped before it could check the sources." + link
    if report["stopped"]:
        return "Data update: the job stopped early", report["stopped"] + link

    lines = []
    for problem in report["problems"]:
        kept = problem["kept"]
        if kept:
            day = datetime.fromisoformat(kept)
            fallback = f"Still using the copy from {day.day} {day:%B %Y}."
        else:
            fallback = "There is no earlier copy to use."
        lines.append(f"- **{label(problem['file'])}:** {problem['problem']}. {fallback}")
    failed = len(lines)
    moves = report.get("moves", [])
    checks = f"{len(moves)} camera {'move needs' if len(moves) == 1 else 'moves need'} checking"
    title = f"Data update: {failed} of {report['total']} files failed" if failed else f"Data update: {checks}"
    if failed and moves:
        title += f", and {checks}"
    lines += [f"- {move['problem']}. [Check it]({PAGE}/#{move['id']})" for move in moves]
    if not published:
        title = "Data update: couldn't publish to Cloudflare"
        lines.insert(0, "- **Publishing failed.** The files already online haven't changed. "
                        "Check that the Cloudflare token hasn't expired.")
    return (title, "\n".join(lines) + link) if lines else None


def gh(*arguments: str) -> str:
    return subprocess.run(["gh", *arguments], check=True, capture_output=True, text=True).stdout


def main() -> None:
    path = Path("report.json")
    report = json.loads(path.read_text()) if path.exists() else None
    alert = message(report, os.environ.get("PUBLISHED") == "success", os.environ["RUN_URL"])

    gh("label", "create", LABEL, "--force", "--description", "A data source needs attention", "--color", "D93F0B")
    open_issues = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--json", "number"))
    number = str(open_issues[0]["number"]) if open_issues else None

    if alert and number:
        gh("issue", "edit", number, "--title", alert[0])
        gh("issue", "comment", number, "--body", alert[1])
    elif alert:
        gh("issue", "create", "--label", LABEL, "--title", alert[0], "--body", alert[1])
    elif number:
        gh("issue", "close", number, "--comment", "Nothing needs attention any more.")


if __name__ == "__main__":
    main()
