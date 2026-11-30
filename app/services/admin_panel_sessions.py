"""Perhitungan telemetri sesi login & daftar pengguna online per wilayah untuk Admin Panel."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, case, func

from app.extensions import db
from app.models import AppUser

PROVINCE_TERRITORY_LABEL = "DPW Sulawesi Utara (Provinsi / Pusat)"


def _role_category_key(role: str | None) -> str:
    r = (role or "").strip().upper()
    if r == "SUPER_ADMIN":
        return "superAdmin"
    if r.startswith("KETUA_"):
        return "ketua"
    if r in ("ADMIN_DPW", "ADMIN_DPD", "ADMIN_DPC", "ADMIN_DPRT"):
        return "adminDelegasi"
    if r.startswith("PENGURUS_"):
        return "pengurus"
    return "anggotaKhusus"


def _is_blank_territory(val: str | None) -> bool:
    return (val or "").strip().upper() in ("", "-", "ALL")


def _resolve_territory_group(role: str | None, dpd_access: str | None) -> tuple[str, bool]:
    r = (role or "").strip().upper()
    dpd = (dpd_access or "").strip()
    if r in ("SUPER_ADMIN", "KETUA_DPW", "ADMIN_DPW", "PENGURUS_DPW") or dpd.upper() in (
        "",
        "-",
        "ALL",
        "SULAWESI UTARA",
        "DPW",
        "DPW SULAWESI UTARA",
    ):
        return PROVINCE_TERRITORY_LABEL, True
    return dpd, False


def _format_sub_territory(dpc_access: str | None, dprt_access: str | None) -> str:
    parts: list[str] = []
    if not _is_blank_territory(dpc_access):
        parts.append(f"DPC {dpc_access.strip()}")
    if not _is_blank_territory(dprt_access):
        parts.append(f"DPRt {dprt_access.strip()}")
    return " · ".join(parts)


def _normalize_utc(dt: datetime | None, fallback: datetime) -> datetime:
    if dt is None:
        return fallback
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def build_online_users_payload(
    rows,
    now_utc: datetime,
    online_window_seconds: int = 180,
) -> tuple[list[dict], list[dict]]:
    """Susun daftar flat pengguna dan terkelompok per wilayah."""
    now_norm = _normalize_utc(now_utc, datetime.now(timezone.utc))
    online_users: list[dict] = []
    grouped_map: dict[tuple[str, bool], list[dict]] = defaultdict(list)

    for user_id, full_name, username, role, jabatan, dpd_access, dpc_access, dprt_access, last_seen_at in rows:
        territory_label, is_province = _resolve_territory_group(role, dpd_access)
        last_seen_norm = _normalize_utc(last_seen_at, now_norm)
        seconds_ago = max(0, int((now_norm - last_seen_norm).total_seconds()))

        dpd_clean = "" if _is_blank_territory(dpd_access) else dpd_access.strip()
        dpc_clean = "" if _is_blank_territory(dpc_access) else dpc_access.strip()
        dprt_clean = "" if _is_blank_territory(dprt_access) else dprt_access.strip()

        item = {
            "id": str(user_id),
            "fullName": (full_name or username or "Pengguna").strip(),
            "username": (username or "").strip(),
            "role": (role or "").strip(),
            "roleCategory": _role_category_key(role),
            "jabatan": (jabatan or "").strip(),
            "territory": territory_label,
            "isProvince": is_province,
            "dpd": dpd_clean,
            "dpc": dpc_clean,
            "dprt": dprt_clean,
            "subTerritory": _format_sub_territory(dpc_access, dprt_access),
            "lastSeenAt": last_seen_norm.isoformat(),
            "secondsAgo": seconds_ago,
            "isOnline": seconds_ago <= online_window_seconds,
        }
        online_users.append(item)
        grouped_map[(territory_label, is_province)].append(item)

    online_users.sort(key=lambda u: (u["secondsAgo"], u["fullName"].lower()))

    online_by_territory: list[dict] = []
    for (territory_label, is_province), users in grouped_map.items():
        users_sorted = sorted(users, key=lambda u: (u["secondsAgo"], u["fullName"].lower()))
        online_by_territory.append(
            {
                "territory": territory_label,
                "isProvince": is_province,
                "count": len(users_sorted),
                "users": users_sorted,
            }
        )

    online_by_territory.sort(
        key=lambda g: (0 if g["isProvince"] else 1, -g["count"], g["territory"].lower())
    )

    return online_users, online_by_territory


def compute_sessions(now_utc: datetime, today_local_start: datetime) -> tuple[dict, int]:
    online_window_minutes = 3
    online_cutoff = now_utc - timedelta(minutes=online_window_minutes)
    accounts_by_category = {
        "superAdmin": 0,
        "ketua": 0,
        "adminDelegasi": 0,
        "pengurus": 0,
        "anggotaKhusus": 0,
    }
    online_by_category = dict(accounts_by_category)
    total_accounts = 0
    active_accounts = 0
    online_now = 0
    active_today = 0

    user_rows = (
        db.session.query(
            AppUser.role,
            func.count().label("total"),
            func.sum(case((AppUser.is_active.is_(True), 1), else_=0)).label("active"),
            func.sum(
                case(
                    (
                        and_(
                            AppUser.is_active.is_(True),
                            AppUser.last_seen_at.isnot(None),
                            AppUser.last_seen_at >= online_cutoff,
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("online"),
            func.sum(
                case(
                    (
                        and_(
                            AppUser.last_seen_at.isnot(None),
                            AppUser.last_seen_at >= today_local_start,
                        ),
                        1,
                    ),
                    else_=0,
                )
            ).label("today"),
        )
        .group_by(AppUser.role)
        .all()
    )
    for role_val, cnt_total, cnt_active, cnt_online, cnt_today in user_rows:
        t = int(cnt_total or 0)
        a = int(cnt_active or 0)
        o = int(cnt_online or 0)
        td = int(cnt_today or 0)
        total_accounts += t
        active_accounts += a
        online_now += o
        active_today += td
        cat = _role_category_key(role_val)
        accounts_by_category[cat] += t
        online_by_category[cat] += o

    user_detail_cols = (
        AppUser.id,
        AppUser.full_name,
        AppUser.username,
        AppUser.role,
        AppUser.jabatan,
        AppUser.dpd_access,
        AppUser.dpc_access,
        AppUser.dprt_access,
        AppUser.last_seen_at,
    )
    online_rows = (
        db.session.query(*user_detail_cols)
        .filter(
            AppUser.is_active.is_(True),
            AppUser.last_seen_at.isnot(None),
            AppUser.last_seen_at >= online_cutoff,
        )
        .order_by(AppUser.last_seen_at.desc(), AppUser.full_name.asc())
        .all()
    )
    active_today_rows = (
        db.session.query(*user_detail_cols)
        .filter(
            AppUser.last_seen_at.isnot(None),
            AppUser.last_seen_at >= today_local_start,
        )
        .order_by(AppUser.last_seen_at.desc(), AppUser.full_name.asc())
        .all()
    )
    window_seconds = online_window_minutes * 60
    online_users, online_by_territory = build_online_users_payload(
        online_rows, now_utc, online_window_seconds=window_seconds
    )
    active_today_users, active_today_by_territory = build_online_users_payload(
        active_today_rows, now_utc, online_window_seconds=window_seconds
    )

    return {
        "onlineWindowMinutes": online_window_minutes,
        "onlineNow": online_now,
        "activeToday": active_today,
        "totalAccounts": total_accounts,
        "activeAccounts": active_accounts,
        "inactiveAccounts": max(0, total_accounts - active_accounts),
        "onlineByCategory": online_by_category,
        "accountsByCategory": accounts_by_category,
        "onlineUsers": online_users,
        "onlineByTerritory": online_by_territory,
        "activeTodayUsers": active_today_users,
        "activeTodayByTerritory": active_today_by_territory,
    }, total_accounts
