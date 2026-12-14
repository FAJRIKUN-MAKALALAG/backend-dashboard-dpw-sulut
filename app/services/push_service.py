"""Service Web Push (VAPID) untuk notifikasi PWA chat 1-on-1 secara privat dan aman."""
from __future__ import annotations

import json
import logging
import os
import threading
from urllib.parse import quote

from flask import Flask
from sqlalchemy import func, or_

from app.extensions import db
from app.models import PushSubscription

logger = logging.getLogger("nasdem.push")


def get_vapid_public_key() -> str:
    return (os.getenv("VAPID_PUBLIC_KEY") or "").strip()


def get_vapid_private_key() -> str:
    # Izinkan \n literal jika user menyalin PEM satu baris di .env
    raw = (os.getenv("VAPID_PRIVATE_KEY") or "").strip()
    return raw.replace("\\n", "\n")


def get_vapid_subject() -> str:
    subj = (os.getenv("VAPID_SUBJECT") or "").strip()
    if subj:
        return subj
    return "mailto:admin@nasdemsulut.io"


def is_push_configured() -> bool:
    return bool(get_vapid_public_key() and get_vapid_private_key())


def ensure_push_subscriptions_table_exists() -> None:
    """Membuat tabel push_subscriptions secara otomatis bila belum ada di database."""
    PushSubscription.__table__.create(db.engine, checkfirst=True)


def upsert_subscription(
    *,
    user_key: str,
    user_id: str | None,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str | None = None,
) -> PushSubscription:
    """Simpan atau perbarui subscription untuk endpoint perangkat ini, terikat ke user aktif."""
    clean_endpoint = endpoint.strip()
    existing = PushSubscription.query.filter(
        PushSubscription.endpoint == clean_endpoint
    ).first()

    if existing is not None:
        existing.user_key = user_key
        existing.user_id = user_id
        existing.p256dh = p256dh.strip()
        existing.auth = auth.strip()
        if user_agent:
            existing.user_agent = user_agent[:255]
        db.session.commit()
        return existing

    sub = PushSubscription(
        user_key=user_key,
        user_id=user_id,
        endpoint=clean_endpoint,
        p256dh=p256dh.strip(),
        auth=auth.strip(),
        user_agent=(user_agent or "")[:255] or None,
    )
    db.session.add(sub)
    db.session.commit()
    return sub


def remove_subscription(
    *,
    endpoint: str,
    user_aliases: set[str],
    user_id: str | None = None,
) -> int:
    """Hapus subscription milik user saat ini (dipanggil saat logout atau nonaktifkan notif)."""
    clean_endpoint = endpoint.strip()
    if not clean_endpoint:
        return 0

    filters = []
    if user_aliases:
        filters.append(func.lower(PushSubscription.user_key).in_(user_aliases))
    if user_id:
        filters.append(PushSubscription.user_id == user_id)

    if not filters:
        return 0

    deleted = (
        PushSubscription.query.filter(
            PushSubscription.endpoint == clean_endpoint,
            or_(*filters),
        ).delete(synchronize_session=False)
    )
    db.session.commit()
    return int(deleted or 0)


def _dispatch_push_worker(
    app: Flask,
    recipient_aliases: list[str],
    recipient_user_id: str | None,
    sender_name: str,
    sender_key: str,
    thread_id: str,
) -> None:
    if not is_push_configured():
        return

    try:
        from pywebpush import WebPushException, webpush
    except Exception as exc:
        logger.warning(f"[PUSH-IMPORT] pywebpush tidak tersedia: {exc}")
        return

    private_key = get_vapid_private_key()
    subject = get_vapid_subject()

    with app.app_context():
        filters = []
        if recipient_aliases:
            filters.append(func.lower(PushSubscription.user_key).in_(recipient_aliases))
        if recipient_user_id:
            filters.append(PushSubscription.user_id == recipient_user_id)

        if not filters:
            return

        subs = PushSubscription.query.filter(or_(*filters)).all()
        if not subs:
            return

        # Payload privasi lock-screen: tidak menyertakan isi pesan mentah / data sensitif
        safe_sender = (sender_name or "Pengurus").strip()[:60]
        payload = json.dumps(
            {
                "title": "Pesan Baru · NasDem Sulut",
                "body": f"Ada pesan baru dari {safe_sender}",
                "tag": f"nasdem-chat-{thread_id}",
                "url": f"/?openChat=1&threadId={quote(thread_id)}&peerId={quote(sender_key)}",
                "threadId": thread_id,
                "peerId": sender_key,
            }
        )

        stale_ids = []
        seen_endpoints: set[str] = set()
        for sub in subs:
            if sub.endpoint in seen_endpoints:
                continue
            seen_endpoints.add(sub.endpoint)

            try:
                webpush(
                    subscription_info={
                        "endpoint": sub.endpoint,
                        "keys": {
                            "p256dh": sub.p256dh,
                            "auth": sub.auth,
                        },
                    },
                    data=payload,
                    vapid_private_key=private_key,
                    vapid_claims={"sub": subject},
                    ttl=86400,
                )
            except WebPushException as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code in (404, 410):
                    stale_ids.append(sub.id)
                else:
                    logger.warning(f"[PUSH-SEND-ERR] Gagal kirim push ({status_code}): {exc}")
            except Exception as exc:
                logger.warning(f"[PUSH-ERR] Gagal mengirim notifikasi push: {exc}")

        if stale_ids:
            try:
                PushSubscription.query.filter(PushSubscription.id.in_(stale_ids)).delete(
                    synchronize_session=False
                )
                db.session.commit()
            except Exception:
                db.session.rollback()


def send_chat_push_async(
    app: Flask,
    *,
    recipient_aliases: set[str],
    recipient_user_id: str | None,
    sender_name: str,
    sender_key: str,
    thread_id: str,
) -> None:
    """Mengirim notifikasi Web Push di background thread tanpa menghambat respons chat."""
    if not is_push_configured():
        return
    aliases_list = sorted({a.strip().lower() for a in recipient_aliases if a and a.strip()})
    if not aliases_list and not recipient_user_id:
        return

    t = threading.Thread(
        target=_dispatch_push_worker,
        args=(app, aliases_list, recipient_user_id, sender_name, sender_key, thread_id),
        daemon=True,
    )
    t.start()
