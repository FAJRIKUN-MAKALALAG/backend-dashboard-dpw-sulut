"""Helper otorisasi, cakupan wilayah, atribusi kader perekrut, dan sinkronisasi lokal DPP e-KTA."""
import re
from sqlalchemy import func
from app.cache import invalidate_all_data_cache
from app.extensions import db
from app.models import AuditLog, Member
from app.services.image_storage import intercept_and_store_member_photos
from app.services.referral_service import (
    find_direct_leader,
    find_ketua_dpc,
    find_ketua_dpd,
    find_ketua_dprt,
    find_ketua_dpw,
    generate_unique_referral_code,
)
from app.utils import payload_to_member_values

ATTRIBUTION_FIELDS = (
    "kader_perekrut_kode_referral",
    "kader_perekrut_nama",
    "kader_perekrut_nik",
    "kader_perekrut_ekta",
    "kader_perekrut_jabatan",
    "ketua_langsung_nik",
    "ketua_langsung_nama",
    "ketua_langsung_jabatan",
    "ketua_langsung_tingkat",
)


def _can_use_dpp_ekta(claims: dict) -> bool:
    role = claims.get("role")
    if role in ("ANGGOTA", "ADMIN_INVENTORY", "INVENTORY", "WAKIL_BENDAHARA", "KSN"):
        return False
    return bool(claims.get("canAddMembers", True))


def _scoped_fallback_territory(claims: dict) -> tuple[str, str, str]:
    dpd = (claims.get("dpdAccess") or "").strip()
    if not dpd or dpd == "ALL":
        dpd = "Kota Manado"
    dpc = (claims.get("dpcAccess") or "").strip()
    if not dpc or dpc in ("ALL", "Umum (DPD)", "-"):
        dpc = "Umum"
    dprt = (claims.get("dprtAccess") or "").strip()
    if not dprt or dprt in ("ALL", "Pusat/Umum", "-"):
        dprt = "Umum"
    return dpd, dpc, dprt


def _apply_dpp_referral_and_leader(
    raw_values: dict, data: dict, claims: dict, *, overwrite_existing: bool = True
) -> None:
    """Mengisi otomatis Kader Perekrut & Ketua Langsung agar tercatat di leaderboard rekrutmen."""
    ref_code = str(data.get("kaderPerekrutKodeReferral") or data.get("kodeReferral") or "").strip().upper()
    explicit_recruiter_nik = re.sub(r"\D", "", str(data.get("kaderPerekrutNik") or "").strip())
    recruiter = None

    if ref_code:
        recruiter = Member.query.filter(func.upper(Member.kode_referral) == ref_code).first()
    if recruiter is None and explicit_recruiter_nik:
        recruiter = db.session.get(Member, explicit_recruiter_nik)
    if recruiter is None:
        actor_nik = str(claims.get("adminNik") or "").strip()
        if actor_nik:
            recruiter = db.session.get(Member, actor_nik)

    def _assign(key: str, val):
        if val is None:
            return
        if overwrite_existing or not raw_values.get(key):
            raw_values[key] = val

    if recruiter is not None:
        code = recruiter.kode_referral
        if not code or len(code.strip()) < 4:
            try:
                code = generate_unique_referral_code(recruiter)
            except Exception:
                code = recruiter.kode_referral
        _assign("kader_perekrut_kode_referral", code)
        _assign("kader_perekrut_nama", recruiter.nama_lengkap)
        _assign("kader_perekrut_nik", recruiter.nik)
        _assign("kader_perekrut_ekta", recruiter.nomor_ekta)
        _assign("kader_perekrut_jabatan", recruiter.jabatan or "Pengurus Partai NasDem")
        leader = find_direct_leader(recruiter)
        if leader:
            _assign("ketua_langsung_nik", leader.get("nik"))
            _assign("ketua_langsung_nama", leader.get("nama"))
            _assign("ketua_langsung_jabatan", leader.get("jabatan"))
            _assign("ketua_langsung_tingkat", leader.get("tingkat"))
        return

    # Fallback jika akun penginput tidak memiliki baris di tabel members (mis. Super Admin / Admin Delegasi)
    fallback_nama = str(data.get("kaderPerekrutNama") or claims.get("adminName") or "Admin DPW").strip()
    fallback_nik = (explicit_recruiter_nik or str(claims.get("adminNik") or "").strip()) or None
    fallback_jabatan = str(
        data.get("kaderPerekrutJabatan") or claims.get("jabatan") or claims.get("role") or "Pengurus"
    ).strip()
    if ref_code:
        _assign("kader_perekrut_kode_referral", ref_code)
    _assign("kader_perekrut_nama", fallback_nama)
    _assign("kader_perekrut_nik", fallback_nik)
    _assign("kader_perekrut_jabatan", fallback_jabatan)

    delegated_nik = str(claims.get("delegatedForKetuaNik") or "").strip()
    leader_member = db.session.get(Member, delegated_nik) if delegated_nik else None
    if leader_member is None:
        dpd = raw_values.get("dpd") or data.get("dpd") or ""
        dpc = raw_values.get("dpc") or data.get("dpc") or ""
        dprt = raw_values.get("dprt") or data.get("dprt") or ""
        leader_member = (
            find_ketua_dprt(dpd, dpc, dprt)
            or find_ketua_dpc(dpd, dpc)
            or find_ketua_dpd(dpd)
            or find_ketua_dpw()
        )

    if leader_member is not None:
        _assign("ketua_langsung_nik", leader_member.nik)
        _assign("ketua_langsung_nama", leader_member.nama_lengkap)
        _assign(
            "ketua_langsung_jabatan",
            leader_member.jabatan or f"Ketua {leader_member.tingkat_kepengurusan or 'DPD'}",
        )
        _assign("ketua_langsung_tingkat", leader_member.tingkat_kepengurusan or "DPD")
    else:
        _assign("ketua_langsung_nik", "-")
        _assign("ketua_langsung_nama", "Ketua DPW Partai NasDem Sulawesi Utara")
        _assign("ketua_langsung_jabatan", "Ketua DPW")
        _assign("ketua_langsung_tingkat", "DPW")


def apply_missing_recruiter_attribution(member: Member, data: dict, claims: dict) -> None:
    """Catat perekrut & ketua langsung jika anggota lokal belum punya atribusi atau diberi kode referral eksplisit."""
    explicit_ref = bool(str(data.get("kaderPerekrutKodeReferral") or data.get("kodeReferral") or "").strip())
    if explicit_ref or (not member.kader_perekrut_nama and not member.kader_perekrut_nik):
        attr_vals = {"dpd": member.dpd, "dpc": member.dpc, "dprt": member.dprt}
        _apply_dpp_referral_and_leader(attr_vals, data, claims)
        for field in ATTRIBUTION_FIELDS:
            if attr_vals.get(field):
                setattr(member, field, attr_vals[field])


def save_new_local_member_from_dpp(
    clean_nik: str,
    member_payload: dict,
    data: dict,
    claims: dict,
    audit_reason: str,
    *,
    store_photos: bool = True,
    override_ekta: str | None = None,
) -> Member:
    """Buat baris Member baru + AuditLog dari pendaftaran/sinkronisasi DPP dan invalidasi cache."""
    raw_values = payload_to_member_values(member_payload)
    if store_photos:
        raw_values = intercept_and_store_member_photos(raw_values, clean_nik)
    raw_values["diubah_oleh"] = claims.get("adminName") or "Admin"
    if override_ekta:
        raw_values["nomor_ekta"] = override_ekta
    _apply_dpp_referral_and_leader(raw_values, data, claims)
    new_m = Member(**raw_values)
    db.session.add(new_m)
    db.session.add(
        AuditLog(
            member_nik=clean_nik,
            member_name=new_m.nama_lengkap,
            action="CREATE",
            new_status="Aktif",
            reason=audit_reason,
            actor=claims.get("adminName") or "Admin",
            dpd=new_m.dpd,
            dpc=new_m.dpc,
            dprt=new_m.dprt,
            tingkat=new_m.tingkat_kepengurusan,
        )
    )
    db.session.commit()
    invalidate_all_data_cache()
    return new_m
