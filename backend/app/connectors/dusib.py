"""DUSIB shelter occupancy report (Delhi Urban Shelter Improvement Board).

Verified format (18 Dec 2026): one HTML page with a table of night shelters. Per shelter: serial,
NS code, location, capacity, then day and night occupancy for the last 7 dates; each count carries
its own report time in a ``title`` attribute. Section rows give the building type. Each location
cell also holds a hidden pop-up with operator names and personal phone numbers.

Privacy: the pop-up block is removed before any cell is read, and the result is checked for
phone-like digit runs. Only shelter code, location text, building type, capacity and counts are
kept. No names, no phone numbers.

Reuse: the site publishes no robots.txt and no website terms (the only "terms" PDF is an old
internship notice), so reuse permission is unconfirmed. The connector is off unless
``WG_DUSIB_ENABLED=true``, which the operator sets only once reuse is approved.

Occupancy is people who slept in a shelter. It is never turned into blanket stock or a street
headcount.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.connectors.base import Collected, Connector, ConnectorSpec, SourceFormatError, SourceState

URL = "https://www.delhishelterboard.in/occupancy-report/"
IST = timezone(timedelta(hours=5, minutes=30))

_UPDATED = re.compile(r"Report Last Updated on\s+([A-Za-z]{3}, \d{1,2} [A-Za-z]{3}, \d{4} at \d{1,2}:\d{2}:\d{2} [ap]m)")
_DATE_HDR = re.compile(r'<td colspan="2">(\d{2}/\d{2}/\d{4})</td>')
_POPUP = re.compile(r'<div id="sp\d+".*?View more details</a>.*?</div>\s*</div>', re.S)
_SECTION = re.compile(r'<td colspan="\d+">\s*([A-Z][A-Z /&().-]{2,60})\s*</td>')
_ROW = re.compile(r'<tr style="background:#(?:EEFFFF|FFFFEE)">(.*?)</tr>', re.S | re.I)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_REPORTED = re.compile(r'title="Reported by [^"]*?On\s+(\d{2}/\d{2}/\d{4})\s+At\s+(\d{1,2}:\d{2}:\d{2})\s*([ap]m)"', re.I)
_PHONEISH = re.compile(r"\d{10,}")


def _text(cell: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", cell))).replace("\xa0", " ").strip()


def _count(cell: str) -> tuple[int | None, str | None]:
    t = _text(cell)
    if t in ("NA", ""):
        return None, None
    if not t.isdigit():
        raise SourceFormatError(f"occupancy cell is not a number: {t[:20]!r}")
    m = _REPORTED.search(cell)
    at = None
    if m:
        at = datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3).upper()}", "%d/%m/%Y %I:%M:%S %p").replace(tzinfo=IST)
    return int(t), at.isoformat() if at else None


def parse(page: str) -> dict[str, Any]:
    m = _UPDATED.search(page)
    if not m:
        raise SourceFormatError("'Report Last Updated on' line not found")
    updated = datetime.strptime(m.group(1).replace(" at ", " ").upper(), "%a, %d %b, %Y %I:%M:%S %p").replace(tzinfo=IST)
    dates = [datetime.strptime(d, "%d/%m/%Y").date().isoformat() for d in _DATE_HDR.findall(page)]
    if len(dates) != 7:
        raise SourceFormatError(f"expected 7 report dates in the header, found {len(dates)}")
    body = _POPUP.sub("", page)  # drop operator names and phone numbers before reading anything
    shelters, section = [], None
    # walk the table in order so each shelter row picks up the section heading above it
    for tok in re.finditer(r'<tr style="[^"]*text-transform:uppercase[^"]*">(.*?)</tr>|' + _ROW.pattern, body, re.S | re.I):
        if tok.group(1) is not None:
            s = _SECTION.search(tok.group(1))
            section = s.group(1).strip() if s else section
            continue
        cells = _CELL.findall(tok.group(2))
        if len(cells) < 4 + 2 * len(dates):
            raise SourceFormatError(f"shelter row has {len(cells)} cells, expected at least {4 + 2 * len(dates)}")
        ns_code, location, capacity = _text(cells[1]), _text(cells[2]), _text(cells[3])
        if not re.fullmatch(r"\d{1,5}", ns_code) or not capacity.isdigit():
            raise SourceFormatError(f"unexpected NS code {ns_code[:10]!r} or capacity {capacity[:10]!r}")
        occ = []
        for i, d in enumerate(dates):
            day, day_at = _count(cells[4 + 2 * i])
            night, night_at = _count(cells[5 + 2 * i])
            occ.append({"date": d, "day": day, "night": night, "day_reported_at": day_at, "night_reported_at": night_at})
        shelters.append({"ns_code": ns_code, "location": location[:200], "building_type": section,
                         "capacity": int(capacity), "occupancy": occ})
    if not shelters:
        raise SourceFormatError("no shelter rows in the expected layout")
    for s in shelters:  # privacy guard: nothing phone-like may survive
        if _PHONEISH.search(s["location"]):
            raise SourceFormatError(f"phone-like number in location text for NS {s['ns_code']}; refusing to store")
    return {"report_updated_at": updated.isoformat(), "dates": dates, "shelters": shelters}


def latest_night(shelter: dict[str, Any]) -> dict[str, Any] | None:
    """Most recent date with a reported night count, or None."""
    for o in reversed(shelter["occupancy"]):
        if o["night"] is not None:
            return o
    return None


class DusibConnector(Connector):
    spec = ConnectorSpec(
        id="dusib", name="DUSIB shelter occupancy", publisher="Delhi Urban Shelter Improvement Board, Govt. of NCT of Delhi",
        url=URL, schedule_s=6 * 3600, max_age_s=36 * 3600, schema_version="dusib-occupancy-html/1",
        terms=("Public Govt. of NCT of Delhi report. No robots.txt and no published website terms (checked 18 Dec 2026); "
               "reuse approved by the WarmthGrid team on 18 Dec 2026. Read every 6 h. Names and phone numbers on the page "
               "are never stored."),
        kind="occupancy", timeout_s=30.0)

    def enabled(self):
        if not self.settings.dusib_enabled:
            return False, "turned off (WG_DUSIB_ENABLED=false)"
        return True, None

    def collect(self, prev: SourceState | None) -> Collected:
        res = self.http_get(URL)
        data = parse(res.text)
        # "Report Last Updated" is when the page was generated (it matches the request time), not when
        # counts were reported, so the source time is the newest headcount report on the page.
        reported = [o[k] for sh in data["shelters"] for o in sh["occupancy"]
                    for k in ("day_reported_at", "night_reported_at") if o[k]]
        if not reported:
            raise SourceFormatError("no report times found on the occupancy page")
        return Collected(payload=data, items=len(data["shelters"]),
                         source_time=max(datetime.fromisoformat(t) for t in reported),
                         http_status=res.status, attempts=res.attempts)
