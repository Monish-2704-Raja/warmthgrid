"""NDMA SACHET: official disaster alerts (Common Alerting Protocol 1.2), filtered to Delhi.

Verified format (18 Dec 2026): the published "RSS" address returns an HTML page listing the
latest 100 alerts across India. Each entry links to ``FetchXMLFile?identifier=<n>``, which returns
the alert as CAP 1.2 XML. The list headline often does not name the place ("in your area"), so the
area is read from each CAP file's ``areaDesc`` and ``sender``. CAP files are immutable per
identifier: each one is fetched once and its summary is cached, so later refreshes only fetch new
alerts.

Only alerts that are ``Actual`` and whose area names Delhi are kept (the sender counts only when
an alert has no area). Relevance is decided
from the CAP ``event`` (and headline): cold wave, cold day and frost are ``cold``; fog is
``related``; everything else is ``other``. A Delhi alert is never relabelled as a cold-wave
warning unless its own event says so.

XML is parsed with defusedxml (no external entities, no entity expansion).
"""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from defusedxml import ElementTree as SafeET

from app.connectors.base import Collected, Connector, ConnectorSpec, SourceFetchError, SourceFormatError, SourceState

FEED_URL = "https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml"
CAP_URL = "https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier={id}"
NS = {"cap": "urn:oasis:names:tc:emergency:cap:1.2"}

_ITEM = re.compile(
    r'<a href="https://sachet\.ndma\.gov\.in/cap_public_website/FetchXMLFile\?identifier=(\d{6,24})">(.*?)</a>'
    r'\s*</dd>\s*<dt>\s*(?:<br\s*/?>)?\s*<span class="comments">([^<]{10,60})</span>', re.S)
_MARKER = "CAP Integrated Alert System"
_DELHI = re.compile(r"\bdelhi\b|\bn\.?c\.?t\.?\b|दिल्ली", re.I)
_COLD = [("cold_wave_severe", re.compile(r"severe\s+cold\s*wave|अति\s*शीत\s*लहर", re.I)),
         ("cold_wave", re.compile(r"cold\s*wave|शीत\s*लहर", re.I)),
         ("cold_day", re.compile(r"cold\s*day|शीत\s*दिवस", re.I)),
         ("frost", re.compile(r"ground\s*frost|frost|पाला", re.I))]
_FOG = re.compile(r"\bfog\b|कोहरा", re.I)


def classify(event: str, headline: str) -> tuple[str, str]:
    """(kind, relevance). Event text decides first; the headline only if the event is empty."""
    for text in (event,) if event.strip() else (headline,):
        for kind, rx in _COLD:
            if rx.search(text):
                return kind, "cold"
        if _FOG.search(text):
            return "fog", "related"
    return "other", "other"


def parse_feed(text: str) -> list[dict[str, Any]]:
    if _MARKER not in text:
        raise SourceFormatError(f"SACHET list page no longer contains '{_MARKER}'")
    items = []
    for ident, title, pub in _ITEM.findall(text):
        try:
            published = parsedate_to_datetime(pub.strip())
        except (TypeError, ValueError) as exc:
            raise SourceFormatError(f"unreadable publish time {pub!r}") from exc
        items.append({"identifier": ident, "title": html.unescape(re.sub(r"\s+", " ", title)).strip()[:400],
                      "published": published.astimezone(timezone.utc).isoformat()})
    if not items:
        raise SourceFormatError("SACHET list page has no alert entries in the expected layout")
    return items


def _t(el, path: str) -> str:
    x = el.find(path, NS)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_cap(xml_text: str) -> dict[str, Any]:
    try:
        root = SafeET.fromstring(xml_text)
    except Exception as exc:  # noqa: BLE001 - defusedxml raises several types
        raise SourceFormatError(f"CAP XML does not parse: {type(exc).__name__}") from exc
    if root.tag != "{urn:oasis:names:tc:emergency:cap:1.2}alert":
        raise SourceFormatError(f"not a CAP 1.2 alert (root {root.tag})")
    ident, sent = _t(root, "cap:identifier"), _t(root, "cap:sent")
    infos = root.findall("cap:info", NS)
    if not ident or not sent or not infos:
        raise SourceFormatError("CAP alert is missing identifier, sent or info")
    info = next((i for i in infos if _t(i, "cap:language").lower().startswith("en")), infos[0])
    areas = [_t(a, "cap:areaDesc") for a in info.findall("cap:area", NS)]
    event, headline = _t(info, "cap:event"), _t(info, "cap:headline")
    kind, relevance = classify(event, headline)
    refs = [r.split(",")[1] for r in _t(root, "cap:references").split() if r.count(",") >= 2]
    return {
        "identifier": ident, "sender": _t(root, "cap:sender")[:120], "sent": sent,
        "status": _t(root, "cap:status"), "msg_type": _t(root, "cap:msgType"), "references": refs,
        "event": event[:120], "category": _t(info, "cap:category"), "urgency": _t(info, "cap:urgency"),
        "severity": _t(info, "cap:severity"), "certainty": _t(info, "cap:certainty"),
        "effective": _t(info, "cap:effective") or None, "onset": _t(info, "cap:onset") or None,
        "expires": _t(info, "cap:expires") or None, "headline": headline[:400],
        "instruction": _t(info, "cap:instruction")[:400], "areas": [a[:200] for a in areas],
        "kind": kind, "relevance": relevance,
    }


def is_delhi(cap: dict[str, Any]) -> bool:
    """The alert's own area decides. The sender is used only when no area is given, because IMD
    headquarters in New Delhi may issue alerts for other states."""
    areas = " ".join(a for a in cap["areas"] if a)
    return bool(_DELHI.search(areas)) if areas else bool(_DELHI.search(cap["sender"]))


def _when(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def active_alerts(payload: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """Delhi alerts with an ``active`` flag, newest first. Superseded updates are already removed."""
    now = now or datetime.now(timezone.utc)
    out = []
    for a in payload.get("alerts", []):
        exp = _when(a.get("expires"))
        out.append({**a, "active": exp is None or exp > now})
    return sorted(out, key=lambda a: a["sent"], reverse=True)


class SachetConnector(Connector):
    spec = ConnectorSpec(
        id="sachet", name="NDMA SACHET alerts", publisher="National Disaster Management Authority, Govt. of India",
        url=FEED_URL, schedule_s=900, max_age_s=3600, schema_version="sachet-html-list+cap-1.2/1",
        terms=("Public early-warning portal; CAP alerts are published for dissemination. No robots.txt (404 on "
               "18 Dec 2026). We poll the list every 15 min and fetch each alert file once."),
        kind="alerts")

    def enabled(self):
        return (True, None) if self.settings.sachet_enabled else (False, "disabled by WG_SACHET_ENABLED=false")

    def collect(self, prev: SourceState | None) -> Collected:
        res = self.http_get(FEED_URL)
        items = parse_feed(res.text)
        seen: dict[str, Any] = dict((prev.payload.get("seen") if prev else None) or {})
        fetched = 0
        for it in items:
            if it["identifier"] in seen:
                continue
            if fetched >= self.settings.sachet_max_cap_fetches:
                break  # the rest are fetched on the next refresh
            cap_res = self.http_get(CAP_URL.format(id=it["identifier"]))
            cap = parse_cap(cap_res.text)
            fetched += 1
            seen[it["identifier"]] = {"delhi": is_delhi(cap), "cap": cap if is_delhi(cap) else None}
            if self.settings.sachet_request_gap_s:
                time.sleep(self.settings.sachet_request_gap_s)
        current = {it["identifier"] for it in items}
        seen = {k: v for k, v in seen.items() if k in current}  # forget alerts that left the list
        delhi = [v["cap"] for v in seen.values() if v["delhi"] and v["cap"] and v["cap"]["status"] == "Actual"]
        superseded = {r for a in delhi for r in a["references"]}
        unique: dict[str, dict] = {}
        for a in delhi:
            if a["identifier"] not in superseded:
                unique.setdefault(a["identifier"], a)
        unchecked = len([it for it in items if it["identifier"] not in seen])
        if unchecked == len(items):
            raise SourceFetchError("no alert file could be checked")
        newest = max(datetime.fromisoformat(it["published"]) for it in items)
        return Collected(
            payload={"alerts": list(unique.values()), "seen": seen, "feed_items": len(items),
                     "unchecked_items": unchecked, "new_files_fetched": fetched},
            items=len(unique), source_time=newest, http_status=res.status, attempts=res.attempts,
            extra_requests=fetched)
