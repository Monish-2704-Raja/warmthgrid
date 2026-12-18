"""Source faults for evaluation cases: the real SACHET and DUSIB connectors, fed through a mock HTTP transport.

Pages are the real captures in tests/fixtures/sources (18 Dec 2026). Delhi CAP alerts are CONSTRUCTED test
inputs on the real CAP 1.2 structure, because no Delhi alert was live when the fixtures were captured.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import httpx

from app.config import Settings
from app.connectors.dusib import DusibConnector
from app.connectors.sachet import SachetConnector
from app.connectors.service import SourceService
from app.services.platform import Platform

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sources"
LIST = (FIX / "sachet_list.html").read_text()
FOG_CAP = (FIX / "cap_fog_uttarakhand.xml").read_text()
DUSIB_PAGE = (FIX / "dusib_occupancy.html").read_text()
IDS = re.findall(r"identifier=(\d+)", LIST)

# The page as DUSIB might change it: same data, but the occupancy table replaced by a card layout.
DUSIB_CHANGED = re.sub(r"</?(table|thead|tbody|tr|th|td)\b", lambda m: m.group(0).replace(m.group(1), "div"),
                       DUSIB_PAGE, flags=re.I)


def cap(ident: str, event: str, area: str, headline: str | None = None, sender: str = "IMD-Delhi") -> str:
    """CONSTRUCTED CAP 1.2 alert (test input, not a real alert)."""
    return f"""<cap:alert xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2">
<cap:identifier>{ident}</cap:identifier><cap:sender>{sender}</cap:sender>
<cap:sent>2026-12-18T05:00:00+05:30</cap:sent><cap:status>Actual</cap:status><cap:msgType>Alert</cap:msgType>
<cap:scope>Public</cap:scope><cap:references></cap:references>
<cap:info><cap:language>en-IN</cap:language><cap:category>Met</cap:category><cap:event>{event}</cap:event>
<cap:urgency>Expected</cap:urgency><cap:severity>Severe</cap:severity><cap:certainty>Likely</cap:certainty>
<cap:effective>2026-12-18T05:00:00+05:30</cap:effective><cap:expires>2099-01-01T06:00:00+05:30</cap:expires>
<cap:headline>{headline or event + ' over ' + area}</cap:headline><cap:instruction>Stay warm.</cap:instruction>
<cap:area><cap:areaDesc>{area}</cap:areaDesc></cap:area></cap:info></cap:alert>"""


def sources(*, sachet_status: int = 200, sachet_caps: dict[int, str] | None = None, dusib_page: str | None = None,
            dusib_status: int = 200) -> Callable[[Platform], SourceService]:
    """A setup step: attach a SourceService with SACHET and DUSIB to the platform and refresh both once."""
    caps = {IDS[i]: body(IDS[i]) for i, body in (sachet_caps or {}).items()}

    def sachet_http(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("rss_india.xml"):
            return httpx.Response(sachet_status, text=LIST if sachet_status == 200 else "Service Unavailable")
        return httpx.Response(200, text=caps.get(req.url.params.get("identifier"), FOG_CAP))

    def dusib_http(req: httpx.Request) -> httpx.Response:
        return httpx.Response(dusib_status, text=dusib_page if dusib_page is not None else DUSIB_PAGE)

    def attach(pf: Platform) -> SourceService:
        s = Settings(env="test", weather_offline=True, sachet_request_gap_s=0, dusib_enabled=True)
        conns = []
        for cls, handler in ((SachetConnector, sachet_http), (DusibConnector, dusib_http)):
            c = cls(s, httpx.Client(transport=httpx.MockTransport(handler)))
            c.spec = c.spec.__class__(**{**c.spec.__dict__, "retries": 0})
            conns.append(c)
        svc = SourceService(pf.repo, conns)
        svc.refresh_all("test", "eval-harness")
        pf.sources = svc
        return svc
    return attach
