from datetime import datetime, timedelta, timezone
import json
import uuid

from flask import Blueprint, jsonify, request
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from app.auth import current_claims, login_required
from app.cache import get_or_compute, invalidate_all_data_cache
from app.extensions import db
from app.models import AuditLog, Member
from app.utils import apply_scope, row_to_dict

bp = Blueprint("audit", __name__)

AUDIT_FIELDS = {
    "id": "id", "timestamp": "timestamp", "member_nik": "memberNik", "member_name": "memberName",
    "action": "action", "previous_status": "previousStatus", "new_status": "newStatus",
    "reason": "reason", "actor": "actor", "dpd": "dpd",
    "dpc": "dpc", "dprt": "dprt", "tingkat": "tingkat",
}

_SYNTHETIC_NIKS = {"", "-", "MATRIKS-TERITORIAL", "MASS-UPLOAD", "DELETE-TERITORIAL"}


def _dedupe_labels(values) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        text = str(raw or "").strip()
        if not text or text == "-":
            continue
        low = text.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(text)
    return out


def _serialize_member_items(members_list) -> tuple[list[dict], dict]:
    items: list[dict] = []
    dpds: list[str] = []
    dpcs: list[str] = []
    dprts: list[str] = []
    levels: list[str] = []

    for m in members_list:
        if m.positions:
            for p in m.positions:
                lvl = p.tingkat_kepengurusan or m.tingkat_kepengurusan or "Pengurus"
                dpd = p.dpd or m.dpd or "-"
                dpc = p.dpc or m.dpc or "-"
                dprt = p.dprt or m.dprt or "-"
                dpds.append(dpd)
                dpcs.append(dpc)
                dprts.append(dprt)
                levels.append(lvl)
                items.append({
                    "nik": m.nik,
                    "nama": m.nama_lengkap,
                    "dpd": dpd,
                    "dpc": dpc,
                    "dprt": dprt,
                    "tingkat": lvl,
                    "jabatan": p.jabatan or m.jabatan or "-",
                    "wilayahPenugasan": p.wilayah_penugasan or "",
                    "status": m.status or "Aktif",
                    "existsInDb": True,
                })
        else:
            lvl = m.tingkat_kepengurusan or "Bukan Pengurus"
            dpds.append(m.dpd or "-")
            dpcs.append(m.dpc or "-")
            dprts.append(m.dprt or "-")
            levels.append(lvl)
            items.append({
                "nik": m.nik,
                "nama": m.nama_lengkap,
                "dpd": m.dpd or "-",
                "dpc": m.dpc or "-",
                "dprt": m.dprt or "-",
                "tingkat": lvl,
                "jabatan": m.jabatan or "Anggota Biasa",
                "wilayahPenugasan": m.wilayah_penugasan or "",
                "status": m.status or "Aktif",
                "existsInDb": True,
            })

    summary = {
        "dpds": _dedupe_labels(dpds),
        "dpcs": _dedupe_labels(dpcs),
        "dprts": _dedupe_labels(dprts),
        "levels": _dedupe_labels(levels),
    }
    return items[:250], {**summary, "_total": len(items)}


def _parse_iso_since(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        # Buffer 2 detik untuk memastikan transaksi paralel tidak terlewat di batas milidetik
        return dt - timedelta(seconds=2)
    except ValueError:
        return None


@bp.get("/audit-logs")
@login_required
def list_audit():
    claims = current_claims()
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = min(max(request.args.get("per_page", 50, type=int), 1), 200)
    action_filter = request.args.get("action") or ""
    nik_filter = request.args.get("nik") or ""
    since_raw = request.args.get("since") or ""
    skip_count = request.args.get("skip_count", "").lower() == "true"

    cache_subkey = f"p={page}&pp={per_page}&act={action_filter}&nik={nik_filter}&since={since_raw}&sc={skip_count}"

    def _compute():
        q = apply_scope(AuditLog.query, claims, AuditLog)
        if action_filter:
            q = q.filter(AuditLog.action == action_filter)
        if nik_filter:
            q = q.filter(AuditLog.member_nik == nik_filter)

        since_dt = _parse_iso_since(since_raw)
        if since_dt is not None:
            q = q.filter(AuditLog.timestamp >= since_dt)

        rows = q.order_by(AuditLog.timestamp.desc()).offset((page - 1) * per_page).limit(per_page).all()

        # Enrich log lama yang belum menyimpan kolom dpc/dprt jika member_nik merupakan NIK asli
        legacy_niks = {
            r.member_nik
            for r in rows
            if r.dpc is None and (r.member_nik or "").strip() not in _SYNTHETIC_NIKS
        }
        member_loc_by_nik: dict[str, tuple[str | None, str | None, str | None]] = {}
        if legacy_niks:
            for m_nik, m_dpc, m_dprt, m_lvl in (
                apply_scope(Member.query, claims, Member)
                .with_entities(Member.nik, Member.dpc, Member.dprt, Member.tingkat_kepengurusan)
                .filter(Member.nik.in_(legacy_niks))
                .all()
            ):
                member_loc_by_nik[m_nik] = (
                    m_dpc if m_dpc and m_dpc != "-" else None,
                    m_dprt if m_dprt and m_dprt != "-" else None,
                    m_lvl if m_lvl and m_lvl != "-" else None,
                )

        items = []
        for r in rows:
            d = row_to_dict(r, AUDIT_FIELDS)
            if not d.get("dpc") and r.member_nik in member_loc_by_nik:
                ldpc, ldprt, llvl = member_loc_by_nik[r.member_nik]
                if ldpc:
                    d["dpc"] = ldpc
                if not d.get("dprt") and ldprt:
                    d["dprt"] = ldprt
                if not d.get("tingkat") and llvl:
                    d["tingkat"] = llvl

            item_count = None
            has_details = bool(r.details_json)
            if r.details_json:
                try:
                    parsed = json.loads(r.details_json)
                    item_count = parsed.get("totalItems")
                    if item_count is None and isinstance(parsed.get("items"), list):
                        item_count = len(parsed["items"])
                except Exception:
                    pass
            elif r.action == "IMPORT_MASSAL" or (r.member_nik or "").strip() not in _SYNTHETIC_NIKS:
                has_details = True

            d["hasDetails"] = has_details
            d["itemCount"] = item_count
            items.append(d)

        total = len(items) if skip_count else q.count()
        return {
            "items": items,
            "page": page,
            "perPage": per_page,
            "total": total,
            "serverTime": datetime.now(timezone.utc).isoformat(),
        }

    payload = get_or_compute("audit", claims, cache_subkey, ttl_seconds=3.0, compute_fn=_compute)
    return jsonify(payload)


@bp.get("/audit-logs/<log_id>/detail")
@login_required
def get_audit_detail(log_id):
    """Mengambil detail wilayah (DPC/DPRt), perubahan field, dan daftar hasil anggota/jabatan dari 1 entri audit."""
    claims = current_claims()
    try:
        parsed_id = uuid.UUID(str(log_id).strip())
    except ValueError:
        return jsonify(error="ID riwayat audit tidak valid"), 400

    row = apply_scope(AuditLog.query, claims, AuditLog).filter(AuditLog.id == parsed_id).first()
    if not row:
        return jsonify(error="Riwayat audit tidak ditemukan atau di luar cakupan wilayah Anda"), 404

    base = row_to_dict(row, AUDIT_FIELDS)
    source = "SNAPSHOT" if row.details_json else "LIVE_MATCH"
    note = None
    summary = {"dpds": [], "dpcs": [], "dprts": [], "levels": []}
    changes = []
    items = []
    total_items = 0
    truncated = False

    if row.details_json:
        try:
            parsed = json.loads(row.details_json)
            if isinstance(parsed.get("summary"), dict):
                summary = parsed["summary"]
            if isinstance(parsed.get("changes"), list):
                changes = parsed["changes"]
            if isinstance(parsed.get("items"), list):
                items = parsed["items"]
            total_items = int(parsed.get("totalItems") if parsed.get("totalItems") is not None else len(items))
            truncated = bool(parsed.get("truncated"))
        except Exception:
            items = []

        # Tandai item mana yang saat ini masih ada di database anggota (bisa dibuka profilnya)
        item_niks = {str(it.get("nik") or "").strip() for it in items if str(it.get("nik") or "").strip()}
        existing_niks: set[str] = set()
        if item_niks:
            existing_niks = {
                n
                for (n,) in apply_scope(Member.query, claims, Member)
                .with_entities(Member.nik)
                .filter(Member.nik.in_(item_niks))
                .all()
            }
        for it in items:
            it["existsInDb"] = str(it.get("nik") or "").strip() in existing_niks
    else:
        clean_nik = (row.member_nik or "").strip()
        if clean_nik not in _SYNTHETIC_NIKS:
            m = (
                apply_scope(Member.query, claims, Member)
                .options(selectinload(Member.positions))
                .filter(Member.nik == clean_nik)
                .first()
            )
            if m:
                items, meta_sum = _serialize_member_items([m])
                total_items = meta_sum.pop("_total", len(items))
                summary = meta_sum
                note = "Data detail ditampilkan dari profil anggota aktif di database."
            else:
                note = "Anggota ini sudah dihapus atau tidak ditemukan di database aktif."
        else:
            # Rekonstruksi otomatis untuk riwayat lama (sebelum kolom detail ditambahkan)
            ts = row.timestamp
            if ts and ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)

            matched_members = []
            if ts is not None:
                q_base = apply_scope(Member.query, claims, Member).options(selectinload(Member.positions))
                if row.dpd and row.dpd != "Sulawesi Utara":
                    q_base = q_base.filter(func.lower(Member.dpd) == str(row.dpd).strip().lower())
                if row.actor:
                    q_base = q_base.filter(func.lower(Member.diubah_oleh) == str(row.actor).strip().lower())

                matched_members = (
                    q_base.filter(
                        Member.terakhir_diubah >= ts - timedelta(minutes=30),
                        Member.terakhir_diubah <= ts + timedelta(minutes=30),
                    )
                    .order_by(Member.dpc.asc(), Member.dprt.asc(), Member.nama_lengkap.asc())
                    .limit(200)
                    .all()
                )
                if not matched_members:
                    matched_members = (
                        q_base.filter(
                            Member.terakhir_diubah >= ts - timedelta(hours=24),
                            Member.terakhir_diubah <= ts + timedelta(hours=24),
                        )
                        .order_by(Member.dpc.asc(), Member.dprt.asc(), Member.nama_lengkap.asc())
                        .limit(200)
                        .all()
                    )

            if matched_members:
                items, meta_sum = _serialize_member_items(matched_members)
                total_items = meta_sum.pop("_total", len(items))
                truncated = total_items > len(items)
                summary = meta_sum
                note = (
                    f"Catatan lama direkonstruksi dari {len(matched_members)} anggota aktif yang diperbarui oleh "
                    f"{row.actor or 'operator'} di sekitar waktu transaksi."
                )
            else:
                note = (
                    "Catatan ini dibuat sebelum fitur pelacakan wilayah rinci diaktifkan dan tidak ditemukan "
                    "anggota aktif pada rentang waktu terkait (kemungkinan sudah ditimpa import ulang atau dihapus)."
                )

    return jsonify({
        **base,
        "hasDetails": bool(row.details_json or items),
        "itemCount": total_items,
        "source": source,
        "note": note,
        "summary": summary,
        "changes": changes,
        "items": items,
        "totalItems": total_items,
        "truncated": truncated,
    })


@bp.delete("/audit-logs")
@login_required
def clear_audit():
    claims = current_claims()
    if claims.get("role") != "SUPER_ADMIN":
        return jsonify(error="Hanya Super Administrator yang berwenang menghapus seluruh riwayat audit."), 403

    deleted_count = db.session.query(AuditLog).delete()
    db.session.commit()
    invalidate_all_data_cache()
    return jsonify(
        message=f"Berhasil membersihkan seluruh riwayat audit ({deleted_count} log dihapus).",
        count=deleted_count
    )
