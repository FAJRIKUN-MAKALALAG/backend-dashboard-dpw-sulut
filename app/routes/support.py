from datetime import datetime, timezone
import uuid
from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity
from sqlalchemy import and_, func, or_

from app.auth import current_claims, login_required, super_admin_required
from app.extensions import db
from app.models import AppUser, SupportMessage
from app.services.push_service import send_chat_push_async

bp = Blueprint("support", __name__)

_ONLINE_WINDOW_SECONDS = 300
_LEGACY_MASTER_ALIASES = frozenset(
    {"7106030000000000", "master-superadmin-01", "superadmindpw"}
)
_ADMIN_CONTACT_ROLES = ("SUPER_ADMIN", "KETUA_DPW", "ADMIN_DPW")


def _is_user_online(last_seen_at: datetime | None) -> bool:
    if last_seen_at is None:
        return False
    ts = last_seen_at
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    delta = (datetime.now(timezone.utc) - ts).total_seconds()
    return 0 <= delta <= _ONLINE_WINDOW_SECONDS


def _canonical_user_key(user: AppUser) -> str:
    return str(user.member_nik or user.username or user.id).strip()


def _user_aliases(
    user: AppUser | None,
    claims: dict | None = None,
    raw_key: str | None = None,
) -> set[str]:
    aliases: set[str] = set()
    if user is not None:
        for val in (user.member_nik, user.username, str(user.id)):
            clean = str(val or "").strip().lower()
            if clean:
                aliases.add(clean)
    if claims:
        for field in ("adminNik", "member_nik", "username", "sub"):
            clean = str(claims.get(field) or "").strip().lower()
            if clean:
                aliases.add(clean)
    if raw_key:
        clean = str(raw_key).strip().lower()
        if clean:
            aliases.add(clean)

    # Alias legacy superadmin utama hanya diberikan kepada pemilik akun master tsb
    if aliases & _LEGACY_MASTER_ALIASES:
        aliases.update(_LEGACY_MASTER_ALIASES)
    return aliases


def _resolve_user_by_key(raw_key: str | None) -> AppUser | None:
    key = str(raw_key or "").strip()
    if not key:
        return None
    lower_key = key.lower()

    # Cek UUID terlebih dahulu
    try:
        parsed_uuid = uuid.UUID(key)
        u = db.session.get(AppUser, parsed_uuid)
        if u is not None:
            return u
    except ValueError:
        pass

    u = AppUser.query.filter(
        or_(
            AppUser.member_nik == key,
            func.lower(AppUser.username) == lower_key,
        )
    ).first()
    if u is not None:
        return u

    if lower_key in _LEGACY_MASTER_ALIASES:
        return AppUser.query.filter(
            or_(
                AppUser.member_nik == "7106030000000000",
                func.lower(AppUser.username) == "superadmindpw",
            )
        ).first()

    return None


def _resolve_current_actor() -> tuple[AppUser | None, str, set[str], dict]:
    claims = current_claims() or {}
    uid = get_jwt_identity()
    user: AppUser | None = None

    if uid:
        try:
            user = db.session.get(AppUser, uuid.UUID(str(uid)))
        except (ValueError, TypeError):
            user = None

    if user is None:
        for field in ("adminNik", "username"):
            ident = str(claims.get(field) or "").strip()
            if ident:
                user = _resolve_user_by_key(ident)
                if user is not None:
                    break

    if user is not None:
        canonical_key = _canonical_user_key(user)
    else:
        canonical_key = str(
            claims.get("adminNik")
            or claims.get("member_nik")
            or claims.get("username")
            or claims.get("sub")
            or "USER"
        ).strip()

    aliases = _user_aliases(user, claims=claims, raw_key=canonical_key)
    return user, canonical_key, aliases, claims


def _make_dm_thread_id(key_a: str, key_b: str) -> str:
    a, b = sorted([key_a.strip(), key_b.strip()], key=lambda s: s.lower())
    return f"dm__{a}__{b}"


def _parse_thread_participants(thread_id: str | None) -> tuple[str, str] | None:
    raw = str(thread_id or "").strip()
    if not raw:
        return None
    if raw.startswith("dm__"):
        rest = raw[4:]
        if "__" not in rest:
            return None
        p1, p2 = rest.split("__", 1)
    elif "__" in raw:
        p1, p2 = raw.split("__", 1)
    else:
        return None

    p1 = p1.strip()
    p2 = p2.strip()
    if not p1 or not p2:
        return None
    if p1.upper() == "ALL_DPW" or p2.upper() == "ALL_DPW":
        return None
    return p1, p2


def _resolve_peer_for_request(
    my_aliases: set[str],
    thread_id: str | None,
    peer_id: str | None,
) -> tuple[str | None, AppUser | None, set[str], str | None]:
    """Memvalidasi kepemilikan percakapan 1-on-1 dan mengembalikan identitas lawan bicara."""
    clean_peer = str(peer_id or "").strip()
    clean_thread = str(thread_id or "").strip()

    if clean_peer:
        if clean_peer.upper() == "ALL_DPW" or clean_peer.lower() in my_aliases:
            return None, None, set(), "BAD_REQUEST"

        peer_user = _resolve_user_by_key(clean_peer)
        peer_aliases = _user_aliases(peer_user, raw_key=clean_peer)

        if clean_thread:
            parts = _parse_thread_participants(clean_thread)
            if not parts:
                return None, None, set(), "BAD_REQUEST"
            p1_l, p2_l = parts[0].lower(), parts[1].lower()
            valid_pair = (
                (p1_l in my_aliases and p2_l in peer_aliases)
                or (p2_l in my_aliases and p1_l in peer_aliases)
            )
            if not valid_pair:
                return None, None, set(), "FORBIDDEN"

        canonical_peer = _canonical_user_key(peer_user) if peer_user else clean_peer
        return canonical_peer, peer_user, peer_aliases, None

    if clean_thread:
        parts = _parse_thread_participants(clean_thread)
        if not parts:
            return None, None, set(), "BAD_REQUEST"
        p1, p2 = parts
        p1_l, p2_l = p1.lower(), p2.lower()

        if p1_l in my_aliases and p2_l not in my_aliases:
            raw_peer = p2
        elif p2_l in my_aliases and p1_l not in my_aliases:
            raw_peer = p1
        else:
            # Bukan percakapan milik pemanggil -> TOLAK KETAT (403)
            return None, None, set(), "FORBIDDEN"

        peer_user = _resolve_user_by_key(raw_peer)
        peer_aliases = _user_aliases(peer_user, raw_key=raw_peer)
        if peer_aliases & my_aliases:
            return None, None, set(), "BAD_REQUEST"
        canonical_peer = _canonical_user_key(peer_user) if peer_user else raw_peer
        return canonical_peer, peer_user, peer_aliases, None

    return None, None, set(), "BAD_REQUEST"


def _pair_filter(my_aliases: set[str], peer_aliases: set[str]):
    return or_(
        and_(
            func.lower(SupportMessage.sender_nik).in_(my_aliases),
            func.lower(SupportMessage.recipient_nik).in_(peer_aliases),
        ),
        and_(
            func.lower(SupportMessage.sender_nik).in_(peer_aliases),
            func.lower(SupportMessage.recipient_nik).in_(my_aliases),
        ),
    )


def _serialize_contact(u: AppUser, my_key: str) -> dict:
    key = _canonical_user_key(u)
    return {
        "id": key,
        "userId": str(u.id),
        "nik": u.member_nik or u.username,
        "username": u.username,
        "name": u.full_name or u.username,
        "role": u.role,
        "jabatan": u.jabatan or u.role,
        "dpd": u.dpd_access or "ALL",
        "dpc": u.dpc_access if u.dpc_access and u.dpc_access != "ALL" else None,
        "dprt": u.dprt_access if u.dprt_access and u.dprt_access != "ALL" else None,
        "isOnline": _is_user_online(u.last_seen_at),
        "lastSeenAt": u.last_seen_at.isoformat() if u.last_seen_at else None,
        "threadId": _make_dm_thread_id(my_key, key),
    }


def _msg_to_dict(m: SupportMessage, my_aliases: set[str] | None = None) -> dict:
    sender_norm = (m.sender_nik or "").strip().lower()
    is_mine = bool(my_aliases and sender_norm in my_aliases)
    rec_nik = m.recipient_nik or ""
    rec_name = getattr(m, "recipient_name", None) or rec_nik
    return {
        "id": m.id,
        "threadId": m.thread_id,
        "senderNik": m.sender_nik,
        "senderName": m.sender_name,
        "senderRole": m.sender_role,
        "senderDpd": m.sender_dpd,
        "senderDpc": m.sender_dpc,
        "senderDprt": m.sender_dprt,
        "senderJabatan": m.sender_jabatan,
        "recipientRole": m.recipient_role,
        "recipientNik": rec_nik,
        "recipientName": rec_name,
        "category": m.category or "UMUM",
        "message": m.message,
        "attachmentUrl": m.attachment_url,
        "isRead": bool(m.is_read),
        "isMine": is_mine,
        "createdAt": m.created_at.isoformat() if m.created_at else None,
    }


def _load_user_lookup() -> dict[str, AppUser]:
    lookup: dict[str, AppUser] = {}
    for u in AppUser.query.all():
        for k in (u.member_nik, u.username, str(u.id)):
            clean = str(k or "").strip().lower()
            if clean:
                lookup[clean] = u
        if any(
            str(v or "").strip().lower() in _LEGACY_MASTER_ALIASES
            for v in (u.member_nik, u.username)
        ):
            for legacy_k in _LEGACY_MASTER_ALIASES:
                lookup.setdefault(legacy_k, u)
    return lookup


def _apply_role_filter(query, role_filter: str):
    rf = (role_filter or "").strip().upper()
    if not rf or rf == "ALL":
        return query
    if rf == "SUPER_ADMIN":
        return query.filter(AppUser.role == "SUPER_ADMIN")
    if rf == "DPW_DPD":
        return query.filter(
            or_(AppUser.role.ilike("%DPW%"), AppUser.role.ilike("%DPD%"))
        )
    if rf == "DPC_DPRT":
        return query.filter(
            or_(AppUser.role.ilike("%DPC%"), AppUser.role.ilike("%DPRT%"))
        )
    if rf == "KSN":
        return query.filter(AppUser.role == "KSN")
    if rf == "OTHER":
        return query.filter(
            AppUser.role.in_(["ADMIN_INVENTORY", "WAKIL_BENDAHARA", "ANGGOTA"])
        )
    return query.filter(AppUser.role == rf)


@bp.get("/support/contacts")
@login_required
def get_support_contacts():
    """Mengembalikan daftar kontak yang boleh dihubungi oleh user yang sedang login."""
    current_user, my_key, my_aliases, claims = _resolve_current_actor()
    role = (claims.get("role") or (current_user.role if current_user else "") or "").upper()

    q = (request.args.get("q") or "").strip()
    role_filter = (request.args.get("role") or "ALL").strip()
    dpd_filter = (request.args.get("dpd") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit") or 50), 1), 100)
    except ValueError:
        limit = 50

    if role == "SUPER_ADMIN":
        query = AppUser.query.filter(AppUser.is_active == True)
        if current_user is not None:
            query = query.filter(AppUser.id != current_user.id)
        if dpd_filter and dpd_filter.upper() != "ALL":
            query = query.filter(func.lower(AppUser.dpd_access) == dpd_filter.lower())
        query = _apply_role_filter(query, role_filter)
        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(
                    AppUser.full_name.ilike(like),
                    AppUser.username.ilike(like),
                    AppUser.member_nik.ilike(like),
                    AppUser.jabatan.ilike(like),
                    AppUser.role.ilike(like),
                    AppUser.dpd_access.ilike(like),
                    AppUser.dpc_access.ilike(like),
                    AppUser.dprt_access.ilike(like),
                )
            )
        candidates = query.all()
    else:
        # User non-Super Admin dapat menghubungi Admin DPW/Super Admin + siapa pun yang pernah mengirim pesan privat ke mereka
        peer_msgs = (
            SupportMessage.query.filter(
                or_(
                    func.lower(SupportMessage.sender_nik).in_(my_aliases),
                    func.lower(SupportMessage.recipient_nik).in_(my_aliases),
                )
            )
            .with_entities(SupportMessage.sender_nik, SupportMessage.recipient_nik)
            .all()
        )
        known_peer_keys: set[str] = set()
        for s_nik, r_nik in peer_msgs:
            s_l = str(s_nik or "").strip().lower()
            r_l = str(r_nik or "").strip().lower()
            if not s_l or not r_l or r_l == "all_dpw":
                continue
            if s_l in my_aliases and r_l not in my_aliases:
                known_peer_keys.add(r_l)
            elif r_l in my_aliases and s_l not in my_aliases:
                known_peer_keys.add(s_l)

        query = AppUser.query.filter(AppUser.is_active == True)
        if current_user is not None:
            query = query.filter(AppUser.id != current_user.id)

        if known_peer_keys:
            query = query.filter(
                or_(
                    AppUser.role.in_(list(_ADMIN_CONTACT_ROLES)),
                    func.lower(AppUser.member_nik).in_(known_peer_keys),
                    func.lower(AppUser.username).in_(known_peer_keys),
                )
            )
        else:
            query = query.filter(AppUser.role.in_(list(_ADMIN_CONTACT_ROLES)))

        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(
                    AppUser.full_name.ilike(like),
                    AppUser.username.ilike(like),
                    AppUser.jabatan.ilike(like),
                    AppUser.role.ilike(like),
                    AppUser.dpd_access.ilike(like),
                )
            )
        candidates = query.all()

    items: list[tuple[tuple, dict]] = []
    seen_ids: set[str] = set()
    for u in candidates:
        u_aliases = _user_aliases(u)
        if u_aliases & my_aliases:
            continue
        key = _canonical_user_key(u)
        if key.lower() in seen_ids:
            continue
        seen_ids.add(key.lower())
        serialized = _serialize_contact(u, my_key)
        is_online = serialized["isOnline"]
        is_sa = 0 if u.role == "SUPER_ADMIN" else 1
        sort_tuple = (
            0 if is_online else 1,
            is_sa if role != "SUPER_ADMIN" else 0,
            (serialized["name"] or "").lower(),
        )
        items.append((sort_tuple, serialized))

    items.sort(key=lambda pair: pair[0])
    return jsonify([entry for _, entry in items[:limit]])


@bp.get("/support/admins")
@login_required
def get_available_support_admins():
    """Mengembalikan daftar kontak Admin DPW / Super Admin individual (tanpa room bersama ALL_DPW)."""
    current_user, my_key, my_aliases, _ = _resolve_current_actor()

    query = AppUser.query.filter(
        AppUser.role.in_(list(_ADMIN_CONTACT_ROLES)),
        AppUser.is_active == True,
    )
    if current_user is not None:
        query = query.filter(AppUser.id != current_user.id)

    rows = query.order_by(AppUser.role.asc(), AppUser.full_name.asc()).all()
    items = []
    seen = set()
    for u in rows:
        if _user_aliases(u) & my_aliases:
            continue
        key = _canonical_user_key(u)
        if key.lower() in seen:
            continue
        seen.add(key.lower())
        items.append(_serialize_contact(u, my_key))

    items.sort(key=lambda c: (0 if c["isOnline"] else 1, (c["name"] or "").lower()))
    return jsonify(items)


@bp.get("/support/threads")
@login_required
def get_threads():
    """Mengembalikan daftar percakapan 1-on-1 KHUSUS milik user yang sedang login."""
    _, my_key, my_aliases, _ = _resolve_current_actor()
    user_lookup = _load_user_lookup()

    my_msgs = (
        SupportMessage.query.filter(
            or_(
                func.lower(SupportMessage.sender_nik).in_(my_aliases),
                func.lower(SupportMessage.recipient_nik).in_(my_aliases),
            )
        )
        .order_by(SupportMessage.created_at.desc())
        .all()
    )

    peer_groups: dict[str, dict] = {}
    for m in my_msgs:
        sender_raw = str(m.sender_nik or "").strip()
        rec_raw = str(m.recipient_nik or "").strip()
        # Abaikan pesan broadcast legacy tanpa penerima spesifik agar tidak pernah bocor
        if not sender_raw or not rec_raw or rec_raw.upper() == "ALL_DPW":
            continue

        s_lower = sender_raw.lower()
        r_lower = rec_raw.lower()

        if s_lower in my_aliases and r_lower not in my_aliases:
            peer_raw = rec_raw
        elif r_lower in my_aliases and s_lower not in my_aliases:
            peer_raw = sender_raw
        else:
            continue

        peer_user = user_lookup.get(peer_raw.lower())
        if peer_user is not None:
            canonical_peer = _canonical_user_key(peer_user)
            if _user_aliases(peer_user) & my_aliases:
                continue
        else:
            canonical_peer = peer_raw

        group_key = canonical_peer.lower()
        if group_key not in peer_groups:
            peer_groups[group_key] = {
                "canonicalPeer": canonical_peer,
                "peerUser": peer_user,
                "msgs": [],
            }
        elif peer_groups[group_key]["peerUser"] is None and peer_user is not None:
            peer_groups[group_key]["peerUser"] = peer_user
            peer_groups[group_key]["canonicalPeer"] = canonical_peer

        peer_groups[group_key]["msgs"].append(m)

    threads = []
    for group in peer_groups.values():
        msgs: list[SupportMessage] = group["msgs"]
        last_m = msgs[0]
        peer_user: AppUser | None = group["peerUser"]
        canonical_peer: str = group["canonicalPeer"]

        peer_incoming = next(
            (m for m in msgs if (m.sender_nik or "").strip().lower() not in my_aliases),
            None,
        )

        unread_count = sum(
            1
            for m in msgs
            if (m.recipient_nik or "").strip().lower() in my_aliases and not m.is_read
        )

        if peer_user is not None:
            peer_name = peer_user.full_name or peer_user.username
            peer_role = peer_user.role
            peer_jabatan = peer_user.jabatan or peer_user.role
            peer_dpd = peer_user.dpd_access or "Sulawesi Utara"
            peer_dpc = (
                peer_user.dpc_access
                if peer_user.dpc_access and peer_user.dpc_access != "ALL"
                else None
            )
            peer_dprt = (
                peer_user.dprt_access
                if peer_user.dprt_access and peer_user.dprt_access != "ALL"
                else None
            )
            peer_is_online = _is_user_online(peer_user.last_seen_at)
            peer_last_seen = (
                peer_user.last_seen_at.isoformat() if peer_user.last_seen_at else None
            )
        elif peer_incoming is not None:
            peer_name = peer_incoming.sender_name or canonical_peer
            peer_role = peer_incoming.sender_role or "PENGURUS"
            peer_jabatan = peer_incoming.sender_jabatan or peer_role
            peer_dpd = peer_incoming.sender_dpd or "Sulawesi Utara"
            peer_dpc = peer_incoming.sender_dpc
            peer_dprt = peer_incoming.sender_dprt
            peer_is_online = False
            peer_last_seen = None
        else:
            peer_name = getattr(last_m, "recipient_name", None) or canonical_peer
            peer_role = last_m.recipient_role or "PENGURUS"
            peer_jabatan = peer_role
            peer_dpd = "Sulawesi Utara"
            peer_dpc = None
            peer_dprt = None
            peer_is_online = False
            peer_last_seen = None

        dm_thread_id = _make_dm_thread_id(my_key, canonical_peer)
        threads.append(
            {
                "threadId": dm_thread_id,
                "peerId": canonical_peer,
                "peerNik": canonical_peer,
                "peerName": peer_name,
                "peerRole": peer_role,
                "peerJabatan": peer_jabatan,
                "peerDpd": peer_dpd,
                "peerDpc": peer_dpc,
                "peerDprt": peer_dprt,
                "peerIsOnline": peer_is_online,
                "peerLastSeenAt": peer_last_seen,
                # Kompatibilitas field lama
                "pengurusNik": canonical_peer,
                "pengurusName": peer_name,
                "pengurusRole": peer_role,
                "pengurusDpd": peer_dpd,
                "pengurusDpc": peer_dpc,
                "pengurusDprt": peer_dprt,
                "pengurusJabatan": peer_jabatan,
                "recipientNik": canonical_peer,
                "recipientName": peer_name,
                "lastMessage": last_m.message,
                "lastMessageSenderNik": last_m.sender_nik,
                "lastMessageTime": last_m.created_at.isoformat() if last_m.created_at else None,
                "category": last_m.category or "UMUM",
                "unreadCount": unread_count,
            }
        )

    threads.sort(key=lambda x: x["lastMessageTime"] or "", reverse=True)
    return jsonify(threads)


@bp.get("/support/messages")
@login_required
def get_messages():
    """Mengambil riwayat pesan 1-on-1 hanya jika pemanggil adalah salah satu peserta."""
    _, _, my_aliases, _ = _resolve_current_actor()
    req_thread = request.args.get("thread_id")
    req_peer = request.args.get("peer_id")

    canonical_peer, _, peer_aliases, err = _resolve_peer_for_request(
        my_aliases, req_thread, req_peer
    )
    if err == "FORBIDDEN":
        return jsonify(error="Anda tidak memiliki akses ke percakapan pribadi ini."), 403
    if err == "BAD_REQUEST" or not canonical_peer:
        return jsonify(error="Parameter thread_id atau peer_id tidak valid."), 400

    rows = (
        SupportMessage.query.filter(_pair_filter(my_aliases, peer_aliases))
        .order_by(SupportMessage.created_at.asc())
        .all()
    )
    return jsonify([_msg_to_dict(r, my_aliases) for r in rows])


@bp.post("/support/messages")
@login_required
def send_message():
    """Mengirim pesan pribadi 1-on-1 antara pengirim dan satu penerima spesifik."""
    current_user, my_key, my_aliases, claims = _resolve_current_actor()
    role = (claims.get("role") or (current_user.role if current_user else "") or "").upper()
    user_name = (
        claims.get("adminName")
        or (current_user.full_name if current_user else None)
        or "Pengurus"
    )
    user_dpd = claims.get("dpdAccess") or (current_user.dpd_access if current_user else "") or ""
    user_dpc = claims.get("dpcAccess") or (current_user.dpc_access if current_user else "") or ""
    user_dprt = claims.get("dprtAccess") or (current_user.dprt_access if current_user else "") or ""
    user_jabatan = claims.get("jabatan") or (current_user.jabatan if current_user else None) or role

    data = request.get_json(silent=True) or {}
    msg_text = (data.get("message") or "").strip()
    if not msg_text:
        return jsonify(error="Pesan tidak boleh kosong"), 400

    req_peer = data.get("peerId") or data.get("recipientNik")
    req_thread = data.get("threadId") or data.get("thread_id")

    canonical_peer, peer_user, peer_aliases, err = _resolve_peer_for_request(
        my_aliases, req_thread, req_peer
    )
    if err == "FORBIDDEN":
        return jsonify(error="Anda tidak memiliki akses untuk mengirim ke percakapan ini."), 403
    if err == "BAD_REQUEST" or not canonical_peer:
        return jsonify(error="Penerima pesan harus user spesifik (bukan ALL_DPW)."), 400

    # Pengguna non-Super Admin hanya dapat mengirim ke Admin DPW/Super Admin atau membalas pihak yang pernah mengirim pesan
    if role != "SUPER_ADMIN":
        peer_is_admin = bool(peer_user and (peer_user.role or "").upper() in _ADMIN_CONTACT_ROLES)
        if not peer_is_admin:
            has_existing_dm = (
                SupportMessage.query.filter(_pair_filter(my_aliases, peer_aliases))
                .with_entities(SupportMessage.id)
                .first()
                is not None
            )
            if not has_existing_dm:
                return jsonify(
                    error="Anda hanya dapat mengirim pesan langsung ke Admin DPW/Super Admin atau membalas pesan masuk."
                ), 403

    canonical_thread_id = _make_dm_thread_id(my_key, canonical_peer)
    recipient_name = (
        (peer_user.full_name or peer_user.username) if peer_user else None
    ) or str(data.get("recipientName") or "").strip() or canonical_peer
    recipient_role = (
        peer_user.role
        if peer_user
        else ("PENGURUS" if role == "SUPER_ADMIN" else "SUPER_ADMIN")
    )

    msg = SupportMessage(
        id=data.get("id") or f"msg_{uuid.uuid4().hex[:12]}",
        thread_id=canonical_thread_id,
        sender_nik=my_key,
        sender_name=user_name,
        sender_role=role,
        sender_dpd=user_dpd,
        sender_dpc=user_dpc,
        sender_dprt=user_dprt,
        sender_jabatan=user_jabatan,
        recipient_role=recipient_role,
        recipient_nik=canonical_peer,
        recipient_name=recipient_name,
        category=data.get("category") or "UMUM",
        message=msg_text,
        attachment_url=data.get("attachmentUrl"),
        is_read=False,
    )
    db.session.add(msg)
    db.session.commit()

    try:
        send_chat_push_async(
            current_app._get_current_object(),
            recipient_aliases=peer_aliases,
            recipient_user_id=str(peer_user.id) if peer_user is not None else None,
            sender_name=user_name,
            sender_key=my_key,
            thread_id=canonical_thread_id,
        )
    except Exception:
        pass

    return jsonify(_msg_to_dict(msg, my_aliases)), 201


@bp.post("/support/read")
@login_required
def mark_read():
    """Menandai pesan masuk di room 1-on-1 sebagai telah dibaca hanya oleh penerima sah."""
    _, _, my_aliases, _ = _resolve_current_actor()
    data = request.get_json(silent=True) or {}
    thread_id = data.get("thread_id") or data.get("threadId")
    peer_id = data.get("peer_id") or data.get("peerId")

    canonical_peer, _, peer_aliases, err = _resolve_peer_for_request(
        my_aliases, thread_id, peer_id
    )
    if err == "FORBIDDEN":
        return jsonify(error="Anda tidak berwenang menandai percakapan ini."), 403
    if err == "BAD_REQUEST" or not canonical_peer:
        return jsonify(error="thread_id atau peer_id wajib valid"), 400

    SupportMessage.query.filter(
        func.lower(SupportMessage.recipient_nik).in_(my_aliases),
        func.lower(SupportMessage.sender_nik).in_(peer_aliases),
        SupportMessage.is_read == False,
    ).update({"is_read": True}, synchronize_session=False)

    db.session.commit()
    return jsonify(success=True)


@bp.delete("/support/messages/<message_id>")
@super_admin_required
def delete_message(message_id: str):
    """Menghapus satu pesan tertentu dalam percakapan milik Super Admin itu sendiri."""
    _, _, my_aliases, _ = _resolve_current_actor()
    msg = db.session.get(SupportMessage, message_id)
    if not msg:
        return jsonify(error="Pesan tidak ditemukan"), 404

    sender_l = (msg.sender_nik or "").strip().lower()
    rec_l = (msg.recipient_nik or "").strip().lower()
    if sender_l not in my_aliases and rec_l not in my_aliases:
        return jsonify(error="Anda tidak berwenang menghapus pesan di percakapan milik admin lain."), 403

    thread_id = msg.thread_id
    db.session.delete(msg)
    db.session.commit()
    return jsonify(success=True, messageId=message_id, threadId=thread_id), 200


@bp.delete("/support/threads")
@super_admin_required
def delete_thread():
    """Menghapus riwayat percakapan 1-on-1 KHUSUS milik Super Admin yang sedang login."""
    _, my_key, my_aliases, _ = _resolve_current_actor()
    data = request.get_json(silent=True) or {}
    thread_id = request.args.get("thread_id") or data.get("threadId") or data.get("thread_id")
    peer_id = request.args.get("peer_id") or data.get("peerId") or data.get("peer_id")

    canonical_peer, _, peer_aliases, err = _resolve_peer_for_request(
        my_aliases, thread_id, peer_id
    )
    if err == "FORBIDDEN":
        return jsonify(error="Anda tidak berwenang menghapus percakapan milik admin lain."), 403
    if err == "BAD_REQUEST" or not canonical_peer:
        return jsonify(error="Parameter thread_id atau peer_id wajib valid"), 400

    deleted_count = SupportMessage.query.filter(
        _pair_filter(my_aliases, peer_aliases)
    ).delete(synchronize_session=False)

    db.session.commit()
    return jsonify(
        success=True,
        threadId=_make_dm_thread_id(my_key, canonical_peer),
        deletedCount=deleted_count,
    ), 200
