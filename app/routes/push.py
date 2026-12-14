"""Rute API manajemen langganan Web Push (VAPID) untuk notifikasi chat PWA."""
from flask import Blueprint, current_app, jsonify, request

from app.auth import login_required
from app.rate_limit import rate_limit
from app.routes.support import _resolve_current_actor
from app.services.push_service import (
    get_vapid_public_key,
    is_push_configured,
    remove_subscription,
    send_test_push,
    upsert_subscription,
)

bp = Blueprint("push", __name__)


@bp.get("/push/vapid-public-key")
@login_required
def get_vapid_key():
    """Mengembalikan VAPID public key (aman untuk klien) agar browser dapat subscribe push."""
    configured = is_push_configured()
    return jsonify(
        configured=configured,
        publicKey=get_vapid_public_key() if configured else None,
    ), 200


@bp.post("/push/subscribe")
@login_required
@rate_limit(20, 60, scope="user_or_ip", key_prefix="push_sub")
def subscribe_push():
    """Mendaftarkan PushSubscription perangkat untuk akun yang sedang login."""
    if not is_push_configured():
        return jsonify(
            error="Layanan Web Push belum dikonfigurasi di server (VAPID key belum diisi)."
        ), 503

    data = request.get_json(silent=True) or {}
    sub = data.get("subscription") if isinstance(data.get("subscription"), dict) else data
    endpoint = str((sub or {}).get("endpoint") or "").strip()
    keys = (sub or {}).get("keys") if isinstance((sub or {}).get("keys"), dict) else {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth = str(keys.get("auth") or "").strip()

    if not endpoint.startswith("https://") or len(endpoint) > 2048:
        return jsonify(error="Endpoint push subscription tidak valid"), 400
    if not p256dh or not auth:
        return jsonify(error="Kunci enkripsi p256dh dan auth wajib tersedia"), 400

    current_user, my_key, _, _ = _resolve_current_actor()
    user_id = str(current_user.id) if current_user is not None else None
    user_agent = request.headers.get("User-Agent", "")

    upsert_subscription(
        user_key=my_key,
        user_id=user_id,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        user_agent=user_agent,
    )
    return jsonify(success=True, subscribed=True), 200


@bp.post("/push/unsubscribe")
@login_required
@rate_limit(20, 60, scope="user_or_ip", key_prefix="push_unsub")
def unsubscribe_push():
    """Menghapus PushSubscription perangkat ini dari akun yang sedang login."""
    data = request.get_json(silent=True) or {}
    endpoint = str(data.get("endpoint") or "").strip()
    if not endpoint:
        return jsonify(error="Endpoint wajib diisi"), 400

    current_user, _, my_aliases, _ = _resolve_current_actor()
    user_id = str(current_user.id) if current_user is not None else None

    deleted = remove_subscription(
        endpoint=endpoint,
        user_aliases=my_aliases,
        user_id=user_id,
    )
    return jsonify(success=True, removed=deleted), 200


@bp.post("/push/test")
@login_required
@rate_limit(10, 60, scope="user_or_ip", key_prefix="push_test")
def test_push_notification():
    """Mengirim notifikasi uji coba ke perangkat akun yang sedang login (opsional jeda detik)."""
    if not is_push_configured():
        return jsonify(error="VAPID key belum dikonfigurasi di server."), 503

    data = request.get_json(silent=True) or {}
    try:
        delay_seconds = max(0, min(15, int(data.get("delaySeconds") or 0)))
    except (TypeError, ValueError):
        delay_seconds = 0

    current_user, my_key, my_aliases, _ = _resolve_current_actor()
    user_id = str(current_user.id) if current_user is not None else None

    result = send_test_push(
        current_app._get_current_object(),
        user_aliases=my_aliases,
        user_id=user_id,
        user_key=my_key,
        delay_seconds=delay_seconds,
    )
    return jsonify(success=True, **result), 200
