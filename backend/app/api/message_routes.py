"""Team messaging endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import envelope, get_principal
from app.services.messaging import ChannelCreate, MessageCreate, MessagingService
from app.services.platform import Principal

router = APIRouter(prefix="/v1")
CURSOR = r"^[0-9T:.+\-]{10,40}#MSG-[A-F0-9]{12}$"


def messaging(request: Request) -> MessagingService:
    return request.app.state.messaging


@router.get("/channels")
def list_channels(request: Request, p: Principal = Depends(get_principal), svc: MessagingService = Depends(messaging)):
    chans = svc.channels(p)
    return envelope(request, chans, unread_total=sum(c["unread"] for c in chans))


@router.post("/channels", status_code=201)
def create_channel(body: ChannelCreate, request: Request, p: Principal = Depends(get_principal),
                   svc: MessagingService = Depends(messaging)):
    return envelope(request, svc.create_channel(p, body).model_dump(mode="json"))


@router.get("/channels/{channel_id}/messages")
def list_messages(channel_id: str, request: Request, before: str | None = Query(default=None, pattern=CURSOR),
                  limit: int = Query(default=50, ge=1, le=100), p: Principal = Depends(get_principal),
                  svc: MessagingService = Depends(messaging)):
    ms = svc.messages(p, channel_id, before, limit)
    nxt = f"{ms[0].created_at.isoformat()}#{ms[0].id}" if len(ms) == limit else None
    return envelope(request, [m.model_dump(mode="json") for m in ms], next_before=nxt)


@router.post("/channels/{channel_id}/messages", status_code=201)
def post_message(channel_id: str, body: MessageCreate, request: Request, p: Principal = Depends(get_principal),
                 svc: MessagingService = Depends(messaging)):
    return envelope(request, svc.post(p, channel_id, body).model_dump(mode="json"))


@router.post("/channels/{channel_id}/read")
def mark_read(channel_id: str, request: Request, p: Principal = Depends(get_principal),
              svc: MessagingService = Depends(messaging)):
    svc.mark_read(p, channel_id)
    return envelope(request, {"read": True})


@router.post("/channels/{channel_id}/messages/{message_id}/delete")
def delete_message(channel_id: str, message_id: str, request: Request, p: Principal = Depends(get_principal),
                   svc: MessagingService = Depends(messaging)):
    return envelope(request, svc.delete(p, channel_id, message_id).model_dump(mode="json"))
