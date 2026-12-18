"""Connector framework: SACHET and DUSIB parsers, refresh history, failure handling, provenance and API.

Fixtures in tests/fixtures/sources are real captures from 18 Dec 2026 (trimmed; DUSIB contact
details redacted). The Delhi CAP alerts below are CONSTRUCTED test inputs built on the real CAP
structure, because no Delhi alert was live when the fixtures were captured.
"""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.connectors import dusib, sachet
from app.connectors.base import SourceFormatError, utcnow
from app.connectors.dusib import DusibConnector
from app.connectors.sachet import SachetConnector
from app.connectors.service import SourceService
from app.services.repository import MemoryRepository

from .conftest import COORD, VIEWER

FIX = Path(__file__).parent / "fixtures" / "sources"
LIST = (FIX / "sachet_list.html").read_text()
FOG_CAP = (FIX / "cap_fog_uttarakhand.xml").read_text()
DUSIB_PAGE = (FIX / "dusib_occupancy.html").read_text()
IDS = re.findall(r"identifier=(\d+)", LIST)


def cap(ident: str, event: str, area: str, sender: str = "IMD-Delhi", headline: str | None = None,
        refs: str = "", expires: str = "2099-01-01T06:00:00+05:30", status: str = "Actual") -> str:
    """CONSTRUCTED CAP 1.2 alert on the real SACHET structure (test input, not a real alert)."""
    return f"""<cap:alert xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2">
<cap:identifier>{ident}</cap:identifier><cap:sender>{sender}</cap:sender>
<cap:sent>2026-12-18T05:00:00+05:30</cap:sent><cap:status>{status}</cap:status><cap:msgType>Alert</cap:msgType>
<cap:scope>Public</cap:scope><cap:references>{refs}</cap:references>
<cap:info><cap:language>en-IN</cap:language><cap:category>Met</cap:category><cap:event>{event}</cap:event>
<cap:urgency>Expected</cap:urgency><cap:severity>Severe</cap:severity><cap:certainty>Likely</cap:certainty>
<cap:effective>2026-12-18T05:00:00+05:30</cap:effective><cap:expires>{expires}</cap:expires>
<cap:headline>{headline or event + ' over ' + area}</cap:headline><cap:instruction>Stay warm.</cap:instruction>
<cap:area><cap:areaDesc>{area}</cap:areaDesc></cap:area></cap:info></cap:alert>"""


# ------------------------------------------------------------------ SACHET parsing
def test_sachet_list_parses_real_capture():
    items = sachet.parse_feed(LIST)
    assert len(items) == 6 and items[0]["identifier"] == IDS[0]
    assert items[0]["published"].startswith("2026-12-18T02:25:10")


@pytest.mark.parametrize("page", [LIST.replace("CAP Integrated Alert System", "Something Else"),
                                  LIST.split("<dd>")[0] + "</body></html>"])
def test_sachet_layout_change_fails_loudly(page):
    with pytest.raises(SourceFormatError):
        sachet.parse_feed(page)


def test_real_fog_alert_is_not_delhi_and_not_cold_wave():
    c = sachet.parse_cap(FOG_CAP)
    assert c["sender"] == "Uttarakhand-SDMA" and not sachet.is_delhi(c)
    assert (c["kind"], c["relevance"]) == ("fog", "related")


@pytest.mark.parametrize("event,headline,expect", [
    ("Severe Cold Wave", "", ("cold_wave_severe", "cold")),
    ("Cold Wave", "", ("cold_wave", "cold")),
    ("Cold Day", "", ("cold_day", "cold")),
    ("Dense Fog", "Dense fog likely over Delhi", ("fog", "related")),
    ("Thunderstorm", "Thunderstorm, then a cold wave later in the week", ("other", "other")),  # event decides
    ("", "अगले 24 घंटों में शीत लहर", ("cold_wave", "cold")),
])
def test_alert_classification_follows_the_event(event, headline, expect):
    assert sachet.classify(event, headline) == expect


def test_alert_from_new_delhi_hq_about_another_state_is_not_delhi():
    c = sachet.parse_cap(cap("IN-2", "Cold Wave", "Bathinda district of Punjab", sender="IMD-New Delhi"))
    assert not sachet.is_delhi(c)


def test_delhi_fog_is_not_reported_as_a_cold_wave():
    c = sachet.parse_cap(cap("IN-1", "Dense Fog", "New Delhi, South Delhi districts of Delhi"))
    assert sachet.is_delhi(c) and c["relevance"] == "related" and c["kind"] == "fog"


@pytest.mark.parametrize("bad", [
    '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>',
    '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY a "aaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]><a>&b;</a>',
    "<alert>not cap</alert>", "<<<",
])
def test_unsafe_or_non_cap_xml_is_rejected(bad):
    with pytest.raises(SourceFormatError):
        sachet.parse_cap(bad)


# ------------------------------------------------------------------ SACHET connector with a mock server
class FakeSachet:
    def __init__(self, caps: dict[str, str], list_page: str = LIST, list_status: int = 200):
        self.caps, self.list_page, self.list_status, self.calls = caps, list_page, list_status, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(str(req.url))
        if req.url.path.endswith("rss_india.xml"):
            return httpx.Response(self.list_status, text=self.list_page)
        ident = req.url.params.get("identifier")
        return httpx.Response(200, text=self.caps.get(ident, FOG_CAP))


def sachet_service(server: FakeSachet, **kw) -> tuple[SourceService, MemoryRepository]:
    s = Settings(env="test", weather_offline=True, sachet_request_gap_s=0, **kw)
    conn = SachetConnector(s, httpx.Client(transport=httpx.MockTransport(server)))
    conn.spec = conn.spec.__class__(**{**conn.spec.__dict__, "retries": 0})
    repo = MemoryRepository()
    return SourceService(repo, [conn]), repo


def test_sachet_keeps_only_delhi_and_drops_superseded_updates():
    caps = {IDS[0]: cap("IN-A_1", "Cold Wave", "North Delhi district of Delhi"),
            IDS[1]: cap("IN-A_2", "Severe Cold Wave", "North Delhi district of Delhi",
                        refs="IMD-Delhi,IN-A_1,2026-12-18T04:00:00+05:30"),
            IDS[2]: cap("IN-B_1", "Dense Fog", "Delhi", sender="Delhi-SDMA"),
            IDS[3]: cap("IN-C_1", "Cold Wave", "Bathinda district of Punjab", sender="Punjab-SDMA"),
            IDS[4]: cap("IN-D_1", "Cold Wave", "Delhi", status="Exercise")}
    server = FakeSachet(caps)
    svc, repo = sachet_service(server)
    rec = svc.refresh("sachet", "test")
    assert rec.ok and rec.outcome == "updated"
    alerts = sachet.active_alerts(repo.get_source_state("sachet").payload)
    assert {a["identifier"] for a in alerts} == {"IN-A_2", "IN-B_1"}  # update replaces IN-A_1; Punjab, exercise dropped
    assert {a["identifier"]: a["relevance"] for a in alerts} == {"IN-A_2": "cold", "IN-B_1": "related"}
    first = len(server.calls)
    assert first == 1 + len(IDS)  # list + each alert file once
    rec2 = svc.refresh("sachet", "test")  # second cycle: list only, alert files are cached
    assert rec2.ok and len(server.calls) == first + 1
    assert [r.outcome for r in svc.history("sachet")] == ["updated", "updated"]


def test_expired_alert_is_marked_inactive():
    server = FakeSachet({IDS[0]: cap("IN-E_1", "Cold Wave", "Delhi", expires="2020-01-01T00:00:00+05:30")})
    svc, repo = sachet_service(server)
    svc.refresh("sachet", "test")
    a = sachet.active_alerts(repo.get_source_state("sachet").payload)
    assert a[0]["identifier"] == "IN-E_1" and a[0]["active"] is False


def test_failed_refresh_keeps_old_data_old_and_reports_it():
    server = FakeSachet({IDS[0]: cap("IN-F_1", "Cold Wave", "Delhi")})
    svc, repo = sachet_service(server)
    assert svc.refresh("sachet", "test").ok
    good = repo.get_source_state("sachet")
    server.list_status = 503
    rec = svc.refresh("sachet", "test")
    assert not rec.ok and rec.outcome == "error" and "503" in rec.error
    st = repo.get_source_state("sachet")
    assert st.fetched_at == good.fetched_at and st.payload == good.payload and st.consecutive_failures == 1
    assert svc.health("sachet")["status"] == "DEGRADED"
    later = svc.health("sachet", now=utcnow() + timedelta(hours=2))
    assert later["status"] == "STALE" and later["provenance"] == "STALE"


def test_layout_change_is_recorded_as_a_format_error():
    server = FakeSachet({}, list_page="<html><body>maintenance</body></html>")
    svc, _ = sachet_service(server)
    rec = svc.refresh("sachet", "test")
    assert not rec.ok and rec.error.startswith("format changed")
    assert svc.health("sachet")["status"] == "FAILING" and svc.health("sachet")["provenance"] == "UNKNOWN"


# ------------------------------------------------------------------ DUSIB
def test_dusib_parses_real_capture_without_personal_data():
    d = dusib.parse(DUSIB_PAGE)
    assert len(d["dates"]) == 7 and d["report_updated_at"].startswith("2026-12-18T08:20:36")
    s0 = d["shelters"][0]
    assert s0["ns_code"] == "001" and s0["capacity"] == 150 and s0["building_type"] == "RCC BUILDING"
    assert s0["occupancy"][-1]["night"] is None  # "NA" stays unknown, not zero
    assert s0["occupancy"][0]["night"] == 68 and s0["occupancy"][0]["night_reported_at"]
    blob = repr(d)
    assert "redacted" not in blob and not re.search(r"\d{10}", blob)
    assert dusib.latest_night(s0)["date"] == d["dates"][-2]


def test_dusib_layout_change_fails_loudly():
    with pytest.raises(SourceFormatError):
        dusib.parse(DUSIB_PAGE.replace("Report Last Updated on", "Updated"))
    with pytest.raises(SourceFormatError):
        dusib.parse(DUSIB_PAGE.replace('<td colspan="2">11/12/2026</td>', "", 1))


def test_dusib_refuses_phone_numbers_in_kept_fields():
    page = DUSIB_PAGE.replace("Katra Maula Bux", "Katra Maula Bux call 9876543210", 1)
    with pytest.raises(SourceFormatError, match="phone-like"):
        dusib.parse(page)


def test_dusib_makes_no_request_when_turned_off():
    repo = MemoryRepository()
    calls = []
    conn = DusibConnector(Settings(env="test"), httpx.Client(transport=httpx.MockTransport(
        lambda r: calls.append(r) or httpx.Response(200, text=DUSIB_PAGE))))
    svc = SourceService(repo, [conn])
    rec = svc.refresh("dusib", "test")
    assert rec.outcome == "disabled" and "WG_DUSIB_ENABLED" in rec.error and calls == []
    assert svc.health("dusib")["status"] == "DISABLED"
    conn.settings = Settings(env="test", dusib_enabled=True)
    rec = svc.refresh("dusib", "test")
    assert rec.ok and rec.items == 3 and len(calls) == 1
    newest = max(o[k] for sh in dusib.parse(DUSIB_PAGE)["shelters"] for o in sh["occupancy"]
                 for k in ("day_reported_at", "night_reported_at") if o[k])
    assert rec.source_time.isoformat() == newest  # newest headcount report, not the page-generation time


# ------------------------------------------------------------------ API
def test_source_api_roles_and_shapes(client):
    items = client.get("/v1/sources", headers=VIEWER).json()["data"]
    by = {s["id"]: s for s in items}
    assert set(by) == {"open-meteo", "sachet", "dusib"}
    assert by["dusib"]["status"] == "DISABLED" and by["open-meteo"]["status"] == "DISABLED"  # offline test settings
    assert client.post("/v1/sources/sachet/refresh", headers=VIEWER).status_code == 403
    assert client.post("/v1/sources/nope/refresh", headers=COORD).status_code == 404
    r = client.post("/v1/sources/dusib/refresh", headers=COORD)
    assert r.status_code == 200 and r.json()["data"]["refresh"]["outcome"] == "disabled"
    assert client.get("/v1/sources/dusib/refreshes", headers=VIEWER).json()["data"][0]["outcome"] == "disabled"
    occ = client.get("/v1/shelter-occupancy", headers=VIEWER).json()["data"]
    assert occ["shelters"] == [] and occ["source"]["status"] == "DISABLED"
    al = client.get("/v1/alerts", headers=VIEWER).json()["data"]
    assert al["alerts"] == [] and al["source"]["provenance"] == "UNKNOWN"
    audit = client.get("/v1/audit-events", headers=COORD).json()["data"]
    assert any(e["action"] == "source.refresh" for e in audit)
