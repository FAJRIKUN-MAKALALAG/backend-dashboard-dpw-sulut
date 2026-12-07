"""Rute API modul Komisi Saksi NasDem (KSN): Master Dinamis, Surat Suara, Tweak Count, Foto C.Hasil, dan Tracking TPS."""
from datetime import datetime, timezone
import uuid

from flask import Blueprint, jsonify, request
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from app.auth import current_claims, ksn_access_required
from app.extensions import db
from app.models import Member
from app.models_ksn import (
    ElectionCandidate,
    ElectionDapil,
    ElectionDapilArea,
    ElectionEvent,
    ElectionParty,
    KsnVoteAuditLog,
    KsnWitnessAssignment,
    TpsBallotSubmission,
    TpsCandidateVote,
    TpsEvidencePhoto,
    TpsLocation,
    TpsPartyVote,
)
from app.services.image_storage import (
    delete_physical_image,
    is_base64_data_uri,
    optimize_and_save_image,
    resolve_stored_image_url,
    strip_media_signature,
)
from app.services.ksn_service import (
    build_dapil_ballot_sheet,
    build_dapil_recap,
    build_dapil_region_tree,
    build_dapil_tps_grouped,
    build_dapil_village_tps,
    build_dapils_overview,
    build_party_overview,
    build_tracking_payload,
    resolve_dapil_for_tps,
)
from app.services.ksn_seed_2024 import (
    OFFICIAL_PILEG_2024_BENCHMARK,
    seed_pemilu_2024_sulut,
)
from app.services.ksn_dummy_service import (
    get_dummy_simulation_status,
    reset_dummy_simulation_votes,
    run_dummy_simulation_tick,
    setup_default_and_dummy_events,
)
from app.utils import clean_region_name, ksn_in_scope

bp = Blueprint("ksn", __name__)

VALID_LEVELS = ("DPR_RI", "DPRD_PROV", "DPRD_KABKOTA")


def _is_global_ksn_manager(claims: dict) -> bool:
    role = (claims.get("role") or "").strip().upper()
    if role == "SUPER_ADMIN":
        return True
    if role == "KSN":
        dpd_acc = (claims.get("dpdAccess") or "ALL").strip().upper()
        return dpd_acc in ("", "ALL", "-")
    return False


def _format_tps_number(raw_no: str | int) -> str:
    s = str(raw_no or "").strip()
    if s.isdigit():
        return s.zfill(3)
    return s.upper()


def _serialize_event(ev: ElectionEvent) -> dict:
    return {
        "id": ev.id,
        "nama": ev.nama,
        "tahun": ev.tahun,
        "jenis": ev.jenis,
        "isActive": bool(ev.is_active),
        "catatan": ev.catatan or "",
        "createdBy": ev.created_by or "",
        "createdAt": ev.created_at.isoformat() if ev.created_at else None,
    }


def _serialize_dapil(d: ElectionDapil) -> dict:
    return {
        "id": d.id,
        "eventId": d.event_id,
        "level": d.level,
        "kodeDapil": d.kode_dapil or "",
        "namaDapil": d.nama_dapil,
        "dpdInduk": d.dpd_induk or "ALL",
        "kuotaKursi": int(d.kuota_kursi or 1),
        "urutan": int(d.urutan or 1),
        "areas": [{"id": a.id, "dpd": a.dpd, "dpc": a.dpc} for a in (d.areas or [])],
    }


def _serialize_tps(t: TpsLocation) -> dict:
    return {
        "id": t.id,
        "eventId": t.event_id,
        "dpd": t.dpd,
        "dpc": t.dpc,
        "dprt": t.dprt,
        "nomorTps": t.nomor_tps,
        "jenisTps": t.jenis_tps,
        "jumlahDpt": int(t.jumlah_dpt or 0),
        "alamat": t.alamat or "",
        "isActive": bool(t.is_active),
    }


def _serialize_party(p: ElectionParty) -> dict:
    return {
        "id": p.id,
        "eventId": p.event_id,
        "nomorUrut": int(p.nomor_urut),
        "namaPartai": p.nama_partai,
        "singkatan": p.singkatan,
        "warnaHex": p.warna_hex or "#1A3282",
        "logoUrl": resolve_stored_image_url(p.logo_url) if p.logo_url else None,
        "isNasdem": bool(p.is_nasdem),
        "isActive": bool(p.is_active),
    }


def _serialize_candidate(c: ElectionCandidate) -> dict:
    return {
        "id": c.id,
        "eventId": c.event_id,
        "dapilId": c.dapil_id,
        "partyId": c.party_id,
        "nomorUrut": int(c.nomor_urut),
        "namaCaleg": c.nama_caleg,
        "jenisKelamin": c.jenis_kelamin or "L",
        "memberNik": c.member_nik or "",
        "fotoUrl": resolve_stored_image_url(c.foto_url) if c.foto_url else None,
        "isActive": bool(c.is_active),
    }


def _serialize_witness(w: KsnWitnessAssignment) -> dict:
    return {
        "id": w.id,
        "eventId": w.event_id,
        "tpsId": w.tps_id,
        "memberNik": w.member_nik or "",
        "namaLengkap": w.nama_lengkap,
        "nomorHp": w.nomor_hp or "",
        "dpd": w.dpd,
        "dpc": w.dpc,
        "dprt": w.dprt,
        "tingkatKsn": w.tingkat_ksn,
        "jabatanKsn": w.jabatan_ksn,
        "nomorMandat": w.nomor_mandat or "",
        "statusBimtek": w.status_bimtek or "Belum Bimtek",
        "isActive": bool(w.is_active),
    }


def _serialize_photo(ph: TpsEvidencePhoto) -> dict:
    return {
        "id": ph.id,
        "submissionId": ph.submission_id,
        "tpsId": ph.tps_id,
        "level": ph.level,
        "tipeDokumen": ph.tipe_dokumen,
        "halamanKe": int(ph.halaman_ke or 1),
        "imageUrl": resolve_stored_image_url(ph.image_url) or ph.image_url,
        "catatan": ph.catatan or "",
        "uploadedByNik": ph.uploaded_by_nik or "",
        "uploadedByName": ph.uploaded_by_name or "",
        "createdAt": ph.created_at.isoformat() if ph.created_at else None,
    }


# ==================== 1. ELECTION EVENTS ====================


@bp.get("/ksn/events")
@ksn_access_required
def list_events():
    include_inactive = str(request.args.get("includeInactive") or "").lower() in ("1", "true")
    q = ElectionEvent.query
    if not include_inactive:
        q = q.filter(ElectionEvent.is_active.is_(True))
    rows = q.order_by(ElectionEvent.tahun.desc(), ElectionEvent.created_at.desc()).all()
    # Pastikan DATA DUMMY tampil paling atas untuk simulasi, diikuti Master Default
    priority = {"DUMMY": 0, "DEFAULT": 1}
    rows.sort(key=lambda ev: (priority.get((ev.jenis or "").upper(), 2), -(ev.tahun or 0)))
    return jsonify(items=[_serialize_event(ev) for ev in rows])


@bp.post("/ksn/events")
@ksn_access_required
def create_event():
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat membuat periode pemilu."), 403
    data = request.get_json(silent=True) or {}
    nama = (data.get("nama") or "").strip()
    if not nama:
        return jsonify(error="Nama periode pemilu wajib diisi."), 400
    ev = ElectionEvent(
        id=str(uuid.uuid4()),
        nama=nama,
        tahun=int(data.get("tahun") or 2024),
        jenis=(data.get("jenis") or "PILEG").strip().upper(),
        is_active=bool(data.get("isActive", True)),
        catatan=(data.get("catatan") or "").strip() or None,
        created_by=claims.get("adminName") or "Admin",
    )
    db.session.add(ev)
    db.session.commit()
    return jsonify(_serialize_event(ev)), 201


@bp.put("/ksn/events/<event_id>")
@ksn_access_required
def update_event(event_id):
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mengubah periode pemilu."), 403
    ev = db.session.get(ElectionEvent, event_id)
    if not ev:
        return jsonify(error="Periode pemilu tidak ditemukan."), 404
    data = request.get_json(silent=True) or {}
    if "nama" in data and str(data["nama"]).strip():
        ev.nama = str(data["nama"]).strip()
    if "tahun" in data:
        ev.tahun = int(data["tahun"])
    if "jenis" in data:
        ev.jenis = str(data["jenis"]).strip().upper()
    if "isActive" in data:
        ev.is_active = bool(data["isActive"])
    if "catatan" in data:
        ev.catatan = (str(data["catatan"] or "").strip()) or None
    db.session.commit()
    return jsonify(_serialize_event(ev))


@bp.delete("/ksn/events/<event_id>")
@ksn_access_required
def delete_event(event_id):
    claims = current_claims()
    if claims.get("role") != "SUPER_ADMIN":
        return jsonify(error="Hanya Super Admin yang dapat menghapus periode pemilu."), 403
    ev = db.session.get(ElectionEvent, event_id)
    if not ev:
        return jsonify(error="Periode pemilu tidak ditemukan."), 404
    db.session.delete(ev)
    db.session.commit()
    return jsonify(deleted=event_id)


# ==================== 2. DAPIL & PEMETAAN WILAYAH ====================


@bp.get("/ksn/dapils")
@ksn_access_required
def list_dapils():
    event_id = (request.args.get("eventId") or "").strip()
    level = (request.args.get("level") or "").strip().upper()
    q = ElectionDapil.query.options(joinedload(ElectionDapil.areas))
    if event_id:
        q = q.filter(ElectionDapil.event_id == event_id)
    if level:
        q = q.filter(ElectionDapil.level == level)
    rows = q.order_by(ElectionDapil.level.asc(), ElectionDapil.urutan.asc(), ElectionDapil.nama_dapil.asc()).all()
    return jsonify(items=[_serialize_dapil(d) for d in rows])


@bp.post("/ksn/dapils")
@ksn_access_required
def create_dapil():
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mengatur Dapil."), 403
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    nama_dapil = (data.get("namaDapil") or "").strip()
    level = (data.get("level") or "DPRD_KABKOTA").strip().upper()
    if not event_id or not nama_dapil or level not in VALID_LEVELS:
        return jsonify(error="eventId, level (DPR_RI/DPRD_PROV/DPRD_KABKOTA), dan namaDapil wajib diisi."), 400

    d = ElectionDapil(
        id=str(uuid.uuid4()),
        event_id=event_id,
        level=level,
        kode_dapil=(data.get("kodeDapil") or "").strip() or None,
        nama_dapil=nama_dapil,
        dpd_induk=(data.get("dpdInduk") or "ALL").strip(),
        kuota_kursi=max(1, int(data.get("kuotaKursi") or 1)),
        urutan=int(data.get("urutan") or 1),
    )
    db.session.add(d)
    db.session.flush()

    for area in data.get("areas") or []:
        dpd_val = (area.get("dpd") or "").strip()
        if not dpd_val:
            continue
        db.session.add(
            ElectionDapilArea(
                id=str(uuid.uuid4()),
                dapil_id=d.id,
                dpd=dpd_val,
                dpc=(area.get("dpc") or "ALL").strip() or "ALL",
            )
        )
    db.session.commit()
    return jsonify(_serialize_dapil(d)), 201


@bp.put("/ksn/dapils/<dapil_id>")
@ksn_access_required
def update_dapil(dapil_id):
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mengubah Dapil."), 403
    d = db.session.get(ElectionDapil, dapil_id)
    if not d:
        return jsonify(error="Dapil tidak ditemukan."), 404
    data = request.get_json(silent=True) or {}
    if "namaDapil" in data and str(data["namaDapil"]).strip():
        d.nama_dapil = str(data["namaDapil"]).strip()
    if "kodeDapil" in data:
        d.kode_dapil = (str(data["kodeDapil"] or "").strip()) or None
    if "level" in data and str(data["level"]).strip().upper() in VALID_LEVELS:
        d.level = str(data["level"]).strip().upper()
    if "dpdInduk" in data:
        d.dpd_induk = (str(data["dpdInduk"] or "ALL")).strip()
    if "kuotaKursi" in data:
        d.kuota_kursi = max(1, int(data["kuotaKursi"] or 1))
    if "urutan" in data:
        d.urutan = int(data["urutan"] or 1)
    if "areas" in data and isinstance(data["areas"], list):
        ElectionDapilArea.query.filter_by(dapil_id=d.id).delete(synchronize_session=False)
        for area in data["areas"]:
            dpd_val = (area.get("dpd") or "").strip()
            if not dpd_val:
                continue
            db.session.add(
                ElectionDapilArea(
                    id=str(uuid.uuid4()),
                    dapil_id=d.id,
                    dpd=dpd_val,
                    dpc=(area.get("dpc") or "ALL").strip() or "ALL",
                )
            )
    db.session.commit()
    return jsonify(_serialize_dapil(d))


@bp.delete("/ksn/dapils/<dapil_id>")
@ksn_access_required
def delete_dapil(dapil_id):
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat menghapus Dapil."), 403
    d = db.session.get(ElectionDapil, dapil_id)
    if not d:
        return jsonify(error="Dapil tidak ditemukan."), 404
    db.session.delete(d)
    db.session.commit()
    return jsonify(deleted=dapil_id)


# ==================== 3. MASTER TPS DINAMIS & GENERATOR ====================


@bp.get("/ksn/tps")
@ksn_access_required
def list_tps():
    claims = current_claims()
    event_id = (request.args.get("eventId") or "").strip()
    dpd = (request.args.get("dpd") or "").strip()
    dpc = (request.args.get("dpc") or "").strip()
    dprt = (request.args.get("dprt") or "").strip()
    search = (request.args.get("search") or "").strip().lower()

    q = TpsLocation.query
    if event_id:
        q = q.filter(TpsLocation.event_id == event_id)
    rows = q.order_by(TpsLocation.dpd.asc(), TpsLocation.dpc.asc(), TpsLocation.dprt.asc(), TpsLocation.nomor_tps.asc()).all()

    filtered = []
    for t in rows:
        if not ksn_in_scope(claims, t.dpd, t.dpc, t.dprt):
            continue
        if dpd and clean_region_name(t.dpd) != clean_region_name(dpd):
            continue
        if dpc and clean_region_name(t.dpc) != clean_region_name(dpc):
            continue
        if dprt and (t.dprt or "").strip().lower() != dprt.lower():
            continue
        if search and search not in f"{t.nomor_tps} {t.dprt} {t.dpc} {t.dpd} {t.alamat or ''}".lower():
            continue
        filtered.append(t)

    tps_ids = [t.id for t in filtered]
    subs_by_tps = {}
    if tps_ids:
        for s in TpsBallotSubmission.query.filter(TpsBallotSubmission.tps_id.in_(tps_ids)).all():
            subs_by_tps.setdefault(s.tps_id, {})[s.level] = s.status

    witness_by_tps = {}
    if tps_ids:
        for w in KsnWitnessAssignment.query.filter(KsnWitnessAssignment.tps_id.in_(tps_ids), KsnWitnessAssignment.is_active.is_(True)).all():
            witness_by_tps.setdefault(w.tps_id, []).append(w.nama_lengkap)

    out = []
    for t in filtered[:1000]:
        item = _serialize_tps(t)
        item["submissionStatuses"] = subs_by_tps.get(t.id, {})
        item["witnessNames"] = witness_by_tps.get(t.id, [])
        out.append(item)

    return jsonify(items=out, totalCount=len(filtered))


@bp.post("/ksn/tps")
@ksn_access_required
def create_tps():
    claims = current_claims()
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    dpd = (data.get("dpd") or "").strip()
    dpc = (data.get("dpc") or "").strip()
    dprt = (data.get("dprt") or "").strip()
    nomor_tps = _format_tps_number(data.get("nomorTps") or "")
    if not event_id or not dpd or not dpc or not dprt or not nomor_tps:
        return jsonify(error="eventId, dpd, dpc, dprt, dan nomorTps wajib diisi."), 400
    if not ksn_in_scope(claims, dpd, dpc, dprt):
        return jsonify(error="Wilayah TPS di luar cakupan akun Anda."), 403

    existing = TpsLocation.query.filter_by(
        event_id=event_id, dpd=dpd, dpc=dpc, dprt=dprt, nomor_tps=nomor_tps
    ).first()
    if existing:
        return jsonify(error=f"TPS {nomor_tps} di {dprt} sudah terdaftar."), 409

    t = TpsLocation(
        id=str(uuid.uuid4()),
        event_id=event_id,
        dpd=dpd,
        dpc=dpc,
        dprt=dprt,
        nomor_tps=nomor_tps,
        jenis_tps=(data.get("jenisTps") or "REGULER").strip().upper(),
        jumlah_dpt=max(0, int(data.get("jumlahDpt") or 300)),
        alamat=(data.get("alamat") or "").strip() or None,
        is_active=bool(data.get("isActive", True)),
    )
    db.session.add(t)
    db.session.commit()
    return jsonify(_serialize_tps(t)), 201


@bp.post("/ksn/tps/generate")
@ksn_access_required
def generate_tps_batch():
    """Membuat banyak TPS sekaligus (mis. TPS 001 s.d 010) untuk 1 Desa/Kelurahan."""
    claims = current_claims()
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    dpd = (data.get("dpd") or "").strip()
    dpc = (data.get("dpc") or "").strip()
    dprt = (data.get("dprt") or "").strip()
    start_no = max(1, int(data.get("startNumber") or 1))
    end_no = min(999, int(data.get("endNumber") or start_no))
    default_dpt = max(0, int(data.get("defaultDpt") or 300))
    jenis_tps = (data.get("jenisTps") or "REGULER").strip().upper()

    if not event_id or not dpd or not dpc or not dprt or end_no < start_no:
        return jsonify(error="Wilayah dan rentang nomor TPS tidak valid."), 400
    if (end_no - start_no + 1) > 100:
        return jsonify(error="Maksimal generate 100 TPS per sekali proses."), 400
    if not ksn_in_scope(claims, dpd, dpc, dprt):
        return jsonify(error="Wilayah TPS di luar cakupan akun Anda."), 403

    existing_nums = {
        row.nomor_tps
        for row in TpsLocation.query.filter_by(event_id=event_id, dpd=dpd, dpc=dpc, dprt=dprt).all()
    }
    created = []
    for n in range(start_no, end_no + 1):
        no_str = _format_tps_number(n)
        if no_str in existing_nums:
            continue
        t = TpsLocation(
            id=str(uuid.uuid4()),
            event_id=event_id,
            dpd=dpd,
            dpc=dpc,
            dprt=dprt,
            nomor_tps=no_str,
            jenis_tps=jenis_tps,
            jumlah_dpt=default_dpt,
            is_active=True,
        )
        db.session.add(t)
        created.append(t)
    db.session.commit()
    return jsonify(createdCount=len(created), items=[_serialize_tps(t) for t in created]), 201


@bp.put("/ksn/tps/<tps_id>")
@ksn_access_required
def update_tps(tps_id):
    claims = current_claims()
    t = db.session.get(TpsLocation, tps_id)
    if not t:
        return jsonify(error="TPS tidak ditemukan."), 404
    if not ksn_in_scope(claims, t.dpd, t.dpc, t.dprt):
        return jsonify(error="TPS berada di luar wilayah akses Anda."), 403

    data = request.get_json(silent=True) or {}
    if "nomorTps" in data and str(data["nomorTps"]).strip():
        t.nomor_tps = _format_tps_number(data["nomorTps"])
    if "jenisTps" in data:
        t.jenis_tps = str(data["jenisTps"]).strip().upper()
    if "jumlahDpt" in data:
        t.jumlah_dpt = max(0, int(data["jumlahDpt"] or 0))
    if "alamat" in data:
        t.alamat = (str(data["alamat"] or "").strip()) or None
    if "isActive" in data:
        t.is_active = bool(data["isActive"])
    db.session.commit()
    return jsonify(_serialize_tps(t))


@bp.delete("/ksn/tps/<tps_id>")
@ksn_access_required
def delete_tps(tps_id):
    claims = current_claims()
    t = db.session.get(TpsLocation, tps_id)
    if not t:
        return jsonify(error="TPS tidak ditemukan."), 404
    if not ksn_in_scope(claims, t.dpd, t.dpc, t.dprt):
        return jsonify(error="TPS berada di luar wilayah akses Anda."), 403
    db.session.delete(t)
    db.session.commit()
    return jsonify(deleted=tps_id)


# ==================== 4. PENUGASAN SAKSI & PENGURUS KSN ====================


@bp.get("/ksn/members-lookup")
@ksn_access_required
def lookup_members_for_witness():
    """Pencarian ringan data kader (NIK/Nama/HP/Wilayah) untuk ditugaskan sebagai Saksi KSN."""
    claims = current_claims()
    q_str = (request.args.get("q") or "").strip()
    if len(q_str) < 2:
        return jsonify(items=[])
    like = f"%{q_str}%"
    rows = (
        Member.query.filter(
            or_(
                Member.nama_lengkap.ilike(like),
                Member.nik.ilike(like),
                Member.nomor_ekta.ilike(like),
            )
        )
        .limit(40)
        .all()
    )
    items = []
    for m in rows:
        if not ksn_in_scope(claims, m.dpd, m.dpc, m.dprt):
            continue
        items.append({
            "nik": m.nik,
            "nomorEkta": m.nomor_ekta or "",
            "namaLengkap": m.nama_lengkap,
            "nomorHp": m.nomor_hp or "",
            "dpd": m.dpd,
            "dpc": m.dpc,
            "dprt": m.dprt,
            "jabatan": m.jabatan or "Anggota",
        })
    return jsonify(items=items[:20])


@bp.get("/ksn/witnesses")
@ksn_access_required
def list_witnesses():
    claims = current_claims()
    event_id = (request.args.get("eventId") or "").strip()
    q = KsnWitnessAssignment.query
    if event_id:
        q = q.filter(KsnWitnessAssignment.event_id == event_id)
    rows = q.order_by(KsnWitnessAssignment.created_at.desc()).all()
    scoped = [w for w in rows if ksn_in_scope(claims, w.dpd, w.dpc, w.dprt)]
    return jsonify(items=[_serialize_witness(w) for w in scoped])


@bp.post("/ksn/witnesses")
@ksn_access_required
def create_witness():
    claims = current_claims()
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    nama = (data.get("namaLengkap") or "").strip()
    dpd = (data.get("dpd") or "ALL").strip()
    dpc = (data.get("dpc") or "ALL").strip()
    dprt = (data.get("dprt") or "ALL").strip()
    if not event_id or not nama:
        return jsonify(error="eventId dan namaLengkap saksi wajib diisi."), 400
    if dpd != "ALL" and not ksn_in_scope(claims, dpd, None if dpc == "ALL" else dpc, None if dprt == "ALL" else dprt):
        return jsonify(error="Wilayah penugasan saksi di luar cakupan Anda."), 403

    w = KsnWitnessAssignment(
        id=str(uuid.uuid4()),
        event_id=event_id,
        tps_id=(data.get("tpsId") or "").strip() or None,
        member_nik=(data.get("memberNik") or "").strip() or None,
        nama_lengkap=nama,
        nomor_hp=(data.get("nomorHp") or "").strip() or None,
        dpd=dpd,
        dpc=dpc,
        dprt=dprt,
        tingkat_ksn=(data.get("tingkatKsn") or "TPS").strip().upper(),
        jabatan_ksn=(data.get("jabatanKsn") or "Saksi TPS").strip(),
        nomor_mandat=(data.get("nomorMandat") or "").strip() or None,
        status_bimtek=(data.get("statusBimtek") or "Belum Bimtek").strip(),
        is_active=bool(data.get("isActive", True)),
    )
    db.session.add(w)
    db.session.commit()
    return jsonify(_serialize_witness(w)), 201


@bp.put("/ksn/witnesses/<wid>")
@ksn_access_required
def update_witness(wid):
    claims = current_claims()
    w = db.session.get(KsnWitnessAssignment, wid)
    if not w:
        return jsonify(error="Data saksi tidak ditemukan."), 404
    if w.dpd != "ALL" and not ksn_in_scope(claims, w.dpd, None if w.dpc == "ALL" else w.dpc, None if w.dprt == "ALL" else w.dprt):
        return jsonify(error="Wilayah saksi di luar cakupan Anda."), 403
    data = request.get_json(silent=True) or {}
    for camel, col in {
        "tpsId": "tps_id",
        "memberNik": "member_nik",
        "namaLengkap": "nama_lengkap",
        "nomorHp": "nomor_hp",
        "dpd": "dpd",
        "dpc": "dpc",
        "dprt": "dprt",
        "tingkatKsn": "tingkat_ksn",
        "jabatanKsn": "jabatan_ksn",
        "nomorMandat": "nomor_mandat",
        "statusBimtek": "status_bimtek",
        "isActive": "is_active",
    }.items():
        if camel in data:
            val = data[camel]
            if col in ("tps_id", "member_nik", "nomor_hp", "nomor_mandat") and (val == "" or val is None):
                val = None
            setattr(w, col, val)
    db.session.commit()
    return jsonify(_serialize_witness(w))


@bp.delete("/ksn/witnesses/<wid>")
@ksn_access_required
def delete_witness(wid):
    claims = current_claims()
    w = db.session.get(KsnWitnessAssignment, wid)
    if not w:
        return jsonify(error="Data saksi tidak ditemukan."), 404
    if w.dpd != "ALL" and not ksn_in_scope(claims, w.dpd, None if w.dpc == "ALL" else w.dpc, None if w.dprt == "ALL" else w.dprt):
        return jsonify(error="Wilayah saksi di luar cakupan Anda."), 403
    db.session.delete(w)
    db.session.commit()
    return jsonify(deleted=wid)


# ==================== 5. PARTAI POLITIK & CALEG DINAMIS ====================


@bp.get("/ksn/parties")
@ksn_access_required
def list_parties():
    event_id = (request.args.get("eventId") or "").strip()
    q = ElectionParty.query
    if event_id:
        q = q.filter(ElectionParty.event_id == event_id)
    rows = q.order_by(ElectionParty.nomor_urut.asc()).all()
    return jsonify(items=[_serialize_party(p) for p in rows])


@bp.post("/ksn/parties")
@ksn_access_required
def create_party():
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat menambah partai surat suara."), 403
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    nama = (data.get("namaPartai") or "").strip()
    singkatan = (data.get("singkatan") or "").strip() or nama
    if not event_id or not nama:
        return jsonify(error="eventId dan namaPartai wajib diisi."), 400

    pid = str(uuid.uuid4())
    logo_url = data.get("logoUrl")
    if logo_url and isinstance(logo_url, str) and is_base64_data_uri(logo_url):
        logo_url = optimize_and_save_image(logo_url, category="ksn_logo", identifier=f"party_{pid[:8]}", max_dimension=512)
    elif logo_url:
        logo_url = strip_media_signature(str(logo_url))

    p = ElectionParty(
        id=pid,
        event_id=event_id,
        nomor_urut=int(data.get("nomorUrut") or 1),
        nama_partai=nama,
        singkatan=singkatan,
        warna_hex=(data.get("warnaHex") or "#1A3282").strip(),
        logo_url=logo_url or None,
        is_nasdem=bool(data.get("isNasdem", False)),
        is_active=bool(data.get("isActive", True)),
    )
    db.session.add(p)
    db.session.commit()
    return jsonify(_serialize_party(p)), 201


@bp.put("/ksn/parties/<party_id>")
@ksn_access_required
def update_party(party_id):
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mengubah partai."), 403
    p = db.session.get(ElectionParty, party_id)
    if not p:
        return jsonify(error="Partai tidak ditemukan."), 404
    data = request.get_json(silent=True) or {}
    if "nomorUrut" in data:
        p.nomor_urut = int(data["nomorUrut"])
    if "namaPartai" in data and str(data["namaPartai"]).strip():
        p.nama_partai = str(data["namaPartai"]).strip()
    if "singkatan" in data and str(data["singkatan"]).strip():
        p.singkatan = str(data["singkatan"]).strip()
    if "warnaHex" in data:
        p.warna_hex = (str(data["warnaHex"] or "#1A3282")).strip()
    if "isNasdem" in data:
        p.is_nasdem = bool(data["isNasdem"])
    if "isActive" in data:
        p.is_active = bool(data["isActive"])
    if "logoUrl" in data:
        logo_val = data["logoUrl"]
        if logo_val and isinstance(logo_val, str) and is_base64_data_uri(logo_val):
            p.logo_url = optimize_and_save_image(logo_val, category="ksn_logo", identifier=f"party_{p.id[:8]}", max_dimension=512)
        elif not logo_val:
            if p.logo_url:
                delete_physical_image(p.logo_url)
            p.logo_url = None
        else:
            p.logo_url = strip_media_signature(str(logo_val))

        # Cerminkan perubahan logo ke template Master Default & DATA DUMMY agar logo selalu tersimpan
        sibling_evs = ElectionEvent.query.filter(ElectionEvent.jenis.in_(("DEFAULT", "DUMMY"))).all()
        sibling_ev_ids = [ev.id for ev in sibling_evs if ev.id != p.event_id]
        if sibling_ev_ids:
            siblings = ElectionParty.query.filter(
                ElectionParty.event_id.in_(sibling_ev_ids),
                ElectionParty.nomor_urut == p.nomor_urut,
            ).all()
            for sp in siblings:
                sp.logo_url = p.logo_url
    db.session.commit()
    return jsonify(_serialize_party(p))


@bp.delete("/ksn/parties/<party_id>")
@ksn_access_required
def delete_party(party_id):
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat menghapus partai."), 403
    p = db.session.get(ElectionParty, party_id)
    if not p:
        return jsonify(error="Partai tidak ditemukan."), 404
    if p.logo_url:
        delete_physical_image(p.logo_url)
    db.session.delete(p)
    db.session.commit()
    return jsonify(deleted=party_id)


@bp.get("/ksn/candidates")
@ksn_access_required
def list_candidates():
    event_id = (request.args.get("eventId") or "").strip()
    dapil_id = (request.args.get("dapilId") or "").strip()
    party_id = (request.args.get("partyId") or "").strip()
    q = ElectionCandidate.query
    if event_id:
        q = q.filter(ElectionCandidate.event_id == event_id)
    if dapil_id:
        q = q.filter(ElectionCandidate.dapil_id == dapil_id)
    if party_id:
        q = q.filter(ElectionCandidate.party_id == party_id)
    rows = q.order_by(ElectionCandidate.nomor_urut.asc()).all()
    return jsonify(items=[_serialize_candidate(c) for c in rows])


@bp.post("/ksn/candidates/bulk")
@ksn_access_required
def save_candidates_bulk():
    """Menyimpan daftar caleg dinamis untuk 1 Partai pada 1 Dapil (menentukan berapa orang yang mencalonkan)."""
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mengatur daftar caleg."), 403
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    dapil_id = (data.get("dapilId") or "").strip()
    party_id = (data.get("partyId") or "").strip()
    items = data.get("candidates") or []
    if not event_id or not dapil_id or not party_id:
        return jsonify(error="eventId, dapilId, dan partyId wajib diisi."), 400

    existing = {
        c.id: c
        for c in ElectionCandidate.query.filter_by(event_id=event_id, dapil_id=dapil_id, party_id=party_id).all()
    }
    kept_ids = set()
    saved = []

    for idx, item in enumerate(items, start=1):
        nama = (item.get("namaCaleg") or "").strip()
        if not nama:
            continue
        cid = (item.get("id") or "").strip()
        no_urut = int(item.get("nomorUrut") or idx)
        gender = (item.get("jenisKelamin") or "L").strip().upper()[:1] or "L"
        nik = (item.get("memberNik") or "").strip() or None
        active = bool(item.get("isActive", True))
        if cid and cid in existing:
            c = existing[cid]
            c.nomor_urut = no_urut
            c.nama_caleg = nama
            c.jenis_kelamin = gender
            c.member_nik = nik
            c.is_active = active
            kept_ids.add(cid)
        else:
            c = ElectionCandidate(
                id=str(uuid.uuid4()),
                event_id=event_id,
                dapil_id=dapil_id,
                party_id=party_id,
                nomor_urut=no_urut,
                nama_caleg=nama,
                jenis_kelamin=gender,
                member_nik=nik,
                is_active=active,
            )
            db.session.add(c)
            kept_ids.add(c.id)
        saved.append(c)

    # Nonaktifkan caleg lama yang tidak ada di list baru (aman bagi vote historis) atau hapus jika belum ada vote
    for old_id, old_c in existing.items():
        if old_id not in kept_ids:
            has_votes = TpsCandidateVote.query.filter_by(candidate_id=old_id).first() is not None
            if has_votes:
                old_c.is_active = False
            else:
                db.session.delete(old_c)

    db.session.commit()
    return jsonify(items=[_serialize_candidate(c) for c in sorted(saved, key=lambda x: x.nomor_urut)])


# ==================== 6. SURAT SUARA DIGITAL, TWEAK COUNT & FOTO C.HASIL ====================


@bp.get("/ksn/tps/<tps_id>/ballot")
@ksn_access_required
def get_tps_ballot(tps_id):
    claims = current_claims()
    tps = db.session.get(TpsLocation, tps_id)
    if not tps:
        return jsonify(error="TPS tidak ditemukan."), 404
    if not ksn_in_scope(claims, tps.dpd, tps.dpc, tps.dprt):
        return jsonify(error="TPS di luar cakupan wilayah akun Anda."), 403

    level = (request.args.get("level") or "DPRD_KABKOTA").strip().upper()
    if level not in VALID_LEVELS:
        return jsonify(error="Level surat suara tidak valid."), 400

    dapil = resolve_dapil_for_tps(tps.event_id, level, tps.dpd, tps.dpc)
    submission = TpsBallotSubmission.query.filter_by(tps_id=tps.id, level=level).first()
    if not dapil and submission and submission.dapil_id:
        dapil = db.session.get(ElectionDapil, submission.dapil_id)

    parties = (
        ElectionParty.query.filter_by(event_id=tps.event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    candidates = []
    if dapil:
        candidates = (
            ElectionCandidate.query.filter_by(event_id=tps.event_id, dapil_id=dapil.id, is_active=True)
            .order_by(ElectionCandidate.nomor_urut.asc())
            .all()
        )

    party_vote_map = {}
    cand_vote_map = {}
    photos = []
    audit_logs = []
    if submission:
        for pv in TpsPartyVote.query.filter_by(submission_id=submission.id).all():
            party_vote_map[pv.party_id] = int(pv.jumlah_suara or 0)
        for cv in TpsCandidateVote.query.filter_by(submission_id=submission.id).all():
            cand_vote_map[cv.candidate_id] = int(cv.jumlah_suara or 0)
        photos = [
            _serialize_photo(ph)
            for ph in TpsEvidencePhoto.query.filter_by(submission_id=submission.id)
            .order_by(TpsEvidencePhoto.halaman_ke.asc(), TpsEvidencePhoto.created_at.asc())
            .all()
        ]
        audit_logs = [
            {
                "id": al.id,
                "targetType": al.target_type,
                "targetLabel": al.target_label,
                "oldValue": al.old_value,
                "newValue": al.new_value,
                "reason": al.reason or "",
                "actorName": al.actor_name or "",
                "createdAt": al.created_at.isoformat() if al.created_at else None,
            }
            for al in KsnVoteAuditLog.query.filter_by(submission_id=submission.id)
            .order_by(KsnVoteAuditLog.created_at.desc())
            .limit(50)
            .all()
        ]

    cands_by_party = {}
    for c in candidates:
        c_dict = _serialize_candidate(c)
        c_dict["jumlahSuara"] = cand_vote_map.get(c.id, 0)
        cands_by_party.setdefault(c.party_id, []).append(c_dict)

    ballot_parties = []
    for p in parties:
        p_dict = _serialize_party(p)
        p_cands = cands_by_party.get(p.id, [])
        p_only = party_vote_map.get(p.id, 0)
        p_dict["partyVotes"] = p_only
        p_dict["candidates"] = p_cands
        p_dict["totalPartyVotes"] = p_only + sum(int(c["jumlahSuara"] or 0) for c in p_cands)
        ballot_parties.append(p_dict)

    return jsonify({
        "tps": _serialize_tps(tps),
        "level": level,
        "dapil": _serialize_dapil(dapil) if dapil else None,
        "submission": {
            "id": submission.id,
            "status": submission.status,
            "penggunaHakPilih": int(submission.pengguna_hak_pilih or 0),
            "suaraSah": int(submission.suara_sah or 0),
            "suaraTidakSah": int(submission.suara_tidak_sah or 0),
            "catatan": submission.catatan or "",
            "submittedByName": submission.submitted_by_name or "",
            "verifiedByName": submission.verified_by_name or "",
            "verifiedAt": submission.verified_at.isoformat() if submission.verified_at else None,
            "updatedAt": submission.updated_at.isoformat() if submission.updated_at else None,
        } if submission else None,
        "parties": ballot_parties,
        "photos": photos,
        "auditLogs": audit_logs,
    })


@bp.post("/ksn/tps/<tps_id>/ballot")
@ksn_access_required
def save_tps_ballot(tps_id):
    """Menyimpan atau melakukan Tweak Count suara Surat Suara 1 TPS + mencatat riwayat perubahan."""
    claims = current_claims()
    tps = db.session.get(TpsLocation, tps_id)
    if not tps:
        return jsonify(error="TPS tidak ditemukan."), 404
    if not ksn_in_scope(claims, tps.dpd, tps.dpc, tps.dprt):
        return jsonify(error="TPS di luar cakupan wilayah akun Anda."), 403

    data = request.get_json(silent=True) or {}
    level = (data.get("level") or "DPRD_KABKOTA").strip().upper()
    if level not in VALID_LEVELS:
        return jsonify(error="Level surat suara tidak valid."), 400

    dapil = resolve_dapil_for_tps(tps.event_id, level, tps.dpd, tps.dpc)
    dapil_id = (data.get("dapilId") or "").strip() or (dapil.id if dapil else None)

    actor_nik = str(claims.get("adminNik") or claims.get("username") or "")
    actor_name = str(claims.get("adminName") or "Pengurus KSN")
    reason = (data.get("tweakReason") or "").strip() or "Input / pembaruan suara TPS"

    submission = TpsBallotSubmission.query.filter_by(tps_id=tps.id, level=level).first()
    is_new = submission is None
    if is_new:
        submission = TpsBallotSubmission(
            id=str(uuid.uuid4()),
            event_id=tps.event_id,
            tps_id=tps.id,
            dapil_id=dapil_id,
            level=level,
            submitted_by_nik=actor_nik,
            submitted_by_name=actor_name,
        )
        db.session.add(submission)
        db.session.flush()
    else:
        if dapil_id:
            submission.dapil_id = dapil_id

    # Hitung total suara sah otomatis bila suaraSah tidak dikirim eksplisit
    party_votes_in = data.get("partyVotes") or []
    cand_votes_in = data.get("candidateVotes") or []
    computed_valid = sum(max(0, int(pv.get("jumlahSuara") or 0)) for pv in party_votes_in) + sum(
        max(0, int(cv.get("jumlahSuara") or 0)) for cv in cand_votes_in
    )

    new_sah = int(data["suaraSah"]) if "suaraSah" in data and data["suaraSah"] is not None else computed_valid
    new_tidak_sah = max(0, int(data.get("suaraTidakSah") or 0))
    new_pengguna = (
        int(data["penggunaHakPilih"])
        if "penggunaHakPilih" in data and data["penggunaHakPilih"] is not None
        else (new_sah + new_tidak_sah)
    )
    next_status = (data.get("status") or "SUBMITTED").strip().upper()
    if next_status not in ("DRAFT", "SUBMITTED", "VERIFIED"):
        next_status = "SUBMITTED"

    audit_entries = []
    if not is_new:
        if int(submission.suara_sah or 0) != new_sah:
            audit_entries.append(("REKAP", "Total Suara Sah", str(submission.suara_sah), str(new_sah)))
        if int(submission.suara_tidak_sah or 0) != new_tidak_sah:
            audit_entries.append(("REKAP", "Suara Tidak Sah", str(submission.suara_tidak_sah), str(new_tidak_sah)))
        if submission.status != next_status:
            audit_entries.append(("STATUS", "Status TPS", str(submission.status), next_status))

    submission.pengguna_hak_pilih = max(0, new_pengguna)
    submission.suara_sah = max(0, new_sah)
    submission.suara_tidak_sah = max(0, new_tidak_sah)
    if "catatan" in data:
        submission.catatan = (str(data.get("catatan") or "").strip()) or None
    submission.status = next_status
    submission.submitted_by_nik = actor_nik
    submission.submitted_by_name = actor_name
    if next_status == "VERIFIED":
        submission.verified_by_nik = actor_nik
        submission.verified_by_name = actor_name
        submission.verified_at = datetime.now(timezone.utc)

    # Party Votes
    existing_pv = {
        pv.party_id: pv for pv in TpsPartyVote.query.filter_by(submission_id=submission.id).all()
    }
    party_names = {
        p.id: p.singkatan for p in ElectionParty.query.filter_by(event_id=tps.event_id).all()
    }
    for pv_in in party_votes_in:
        pid = (pv_in.get("partyId") or "").strip()
        if not pid:
            continue
        val = max(0, int(pv_in.get("jumlahSuara") or 0))
        if pid in existing_pv:
            old_val = int(existing_pv[pid].jumlah_suara or 0)
            if old_val != val:
                audit_entries.append(("PARTAI", f"Suara Partai {party_names.get(pid, pid)}", str(old_val), str(val)))
                existing_pv[pid].jumlah_suara = val
        else:
            if val > 0:
                audit_entries.append(("PARTAI", f"Suara Partai {party_names.get(pid, pid)}", "0", str(val)))
            db.session.add(
                TpsPartyVote(id=str(uuid.uuid4()), submission_id=submission.id, party_id=pid, jumlah_suara=val)
            )

    # Candidate Votes
    existing_cv = {
        cv.candidate_id: cv for cv in TpsCandidateVote.query.filter_by(submission_id=submission.id).all()
    }
    cand_names = {
        c.id: f"{c.nomor_urut}. {c.nama_caleg}"
        for c in ElectionCandidate.query.filter_by(event_id=tps.event_id).all()
    }
    for cv_in in cand_votes_in:
        cid = (cv_in.get("candidateId") or "").strip()
        pid = (cv_in.get("partyId") or "").strip()
        if not cid or not pid:
            continue
        val = max(0, int(cv_in.get("jumlahSuara") or 0))
        if cid in existing_cv:
            old_val = int(existing_cv[cid].jumlah_suara or 0)
            if old_val != val:
                audit_entries.append(("CALEG", cand_names.get(cid, cid), str(old_val), str(val)))
                existing_cv[cid].jumlah_suara = val
        else:
            if val > 0:
                audit_entries.append(("CALEG", cand_names.get(cid, cid), "0", str(val)))
            db.session.add(
                TpsCandidateVote(
                    id=str(uuid.uuid4()),
                    submission_id=submission.id,
                    party_id=pid,
                    candidate_id=cid,
                    jumlah_suara=val,
                )
            )

    for target_type, label, old_v, new_v in audit_entries:
        db.session.add(
            KsnVoteAuditLog(
                id=str(uuid.uuid4()),
                submission_id=submission.id,
                tps_id=tps.id,
                target_type=target_type,
                target_label=label,
                old_value=old_v,
                new_value=new_v,
                reason=reason,
                actor_nik=actor_nik,
                actor_name=actor_name,
            )
        )

    db.session.commit()
    return jsonify(success=True, submissionId=submission.id, changesRecorded=len(audit_entries))


@bp.post("/ksn/tps/<tps_id>/photos")
@ksn_access_required
def upload_tps_photo(tps_id):
    """Upload dokumentasi foto C.Hasil / C1 Plano / suasana TPS oleh pengurus KSN."""
    claims = current_claims()
    tps = db.session.get(TpsLocation, tps_id)
    if not tps:
        return jsonify(error="TPS tidak ditemukan."), 404
    if not ksn_in_scope(claims, tps.dpd, tps.dpc, tps.dprt):
        return jsonify(error="TPS di luar cakupan wilayah akun Anda."), 403

    data = request.get_json(silent=True) or {}
    level = (data.get("level") or "DPRD_KABKOTA").strip().upper()
    if level not in VALID_LEVELS:
        return jsonify(error="Level surat suara tidak valid."), 400
    image_data = data.get("image")
    if not image_data:
        return jsonify(error="Berkas foto dokumentasi wajib dilampirkan."), 400

    actor_nik = str(claims.get("adminNik") or claims.get("username") or "")
    actor_name = str(claims.get("adminName") or "Pengurus KSN")

    submission = TpsBallotSubmission.query.filter_by(tps_id=tps.id, level=level).first()
    if not submission:
        dapil = resolve_dapil_for_tps(tps.event_id, level, tps.dpd, tps.dpc)
        submission = TpsBallotSubmission(
            id=str(uuid.uuid4()),
            event_id=tps.event_id,
            tps_id=tps.id,
            dapil_id=dapil.id if dapil else None,
            level=level,
            status="DRAFT",
            submitted_by_nik=actor_nik,
            submitted_by_name=actor_name,
        )
        db.session.add(submission)
        db.session.flush()

    unique_ident = f"{tps.id[:8]}_{level}_{uuid.uuid4().hex[:8]}"
    stored_url = optimize_and_save_image(image_data, category="ksn", identifier=unique_ident, max_dimension=1600, quality=84)

    ph = TpsEvidencePhoto(
        id=str(uuid.uuid4()),
        submission_id=submission.id,
        tps_id=tps.id,
        level=level,
        tipe_dokumen=(data.get("tipeDokumen") or "C_HASIL_PLANO").strip().upper(),
        halaman_ke=max(1, int(data.get("halamanKe") or 1)),
        image_url=stored_url,
        catatan=(data.get("catatan") or "").strip() or None,
        uploaded_by_nik=actor_nik,
        uploaded_by_name=actor_name,
    )
    db.session.add(ph)
    db.session.commit()
    return jsonify(_serialize_photo(ph)), 201


@bp.delete("/ksn/photos/<photo_id>")
@ksn_access_required
def delete_tps_photo(photo_id):
    claims = current_claims()
    ph = db.session.get(TpsEvidencePhoto, photo_id)
    if not ph:
        return jsonify(error="Foto dokumentasi tidak ditemukan."), 404
    tps = db.session.get(TpsLocation, ph.tps_id)
    if tps and not ksn_in_scope(claims, tps.dpd, tps.dpc, tps.dprt):
        return jsonify(error="Foto di luar cakupan wilayah akun Anda."), 403
    if ph.image_url:
        delete_physical_image(ph.image_url)
    db.session.delete(ph)
    db.session.commit()
    return jsonify(deleted=photo_id)


# ==================== 7. TRACKING BOTTOM-UP & REKAP DAPIL ====================


@bp.get("/ksn/tracking")
@ksn_access_required
def tracking_votes():
    claims = current_claims()
    event_id = (request.args.get("eventId") or "").strip()
    level = (request.args.get("level") or "DPRD_KABKOTA").strip().upper()
    if level not in VALID_LEVELS:
        level = "DPRD_KABKOTA"
    dpd = (request.args.get("dpd") or "").strip() or None
    dpc = (request.args.get("dpc") or "").strip() or None
    dprt = (request.args.get("dprt") or "").strip() or None
    verified_only = str(request.args.get("verifiedOnly") or "").lower() in ("true", "1")

    if not event_id:
        ev = ElectionEvent.query.filter_by(is_active=True).order_by(ElectionEvent.tahun.desc()).first()
        if not ev:
            return jsonify(
                childType="DPD",
                summary={"totalTps": 0, "submittedTps": 0, "verifiedTps": 0, "totalDpt": 0, "penggunaHakPilih": 0, "suaraSah": 0, "suaraTidakSah": 0, "nasdemVotes": 0, "partyTotals": []},
                items=[],
            )
        event_id = ev.id

    return jsonify(
        build_tracking_payload(
            claims,
            event_id=event_id,
            level=level,
            dpd=dpd,
            dpc=dpc,
            dprt=dprt,
            verified_only=verified_only,
        )
    )


@bp.get("/ksn/dapils/<dapil_id>/recap")
@ksn_access_required
def dapil_recap(dapil_id):
    claims = current_claims()
    dapil = db.session.get(ElectionDapil, dapil_id)
    if not dapil:
        return jsonify(error="Dapil tidak ditemukan."), 404
    verified_only = str(request.args.get("verifiedOnly") or "").lower() in ("true", "1")
    return jsonify(build_dapil_recap(claims, dapil, verified_only=verified_only))


@bp.get("/ksn/candidates/<candidate_id>/tps-breakdown")
@ksn_access_required
def candidate_tps_breakdown(candidate_id):
    """Melacak suara seorang Caleg berasal dari TPS mana saja."""
    claims = current_claims()
    c = db.session.get(ElectionCandidate, candidate_id)
    if not c:
        return jsonify(error="Caleg tidak ditemukan."), 404
    votes = TpsCandidateVote.query.filter_by(candidate_id=c.id).all()
    sub_ids = [v.submission_id for v in votes]
    subs = {
        s.id: s
        for s in TpsBallotSubmission.query.filter(TpsBallotSubmission.id.in_(sub_ids)).all()
    } if sub_ids else {}
    tps_ids = [s.tps_id for s in subs.values()]
    tps_map = {
        t.id: t for t in TpsLocation.query.filter(TpsLocation.id.in_(tps_ids)).all()
    } if tps_ids else {}

    rows = []
    for v in votes:
        sub = subs.get(v.submission_id)
        t = tps_map.get(sub.tps_id) if sub else None
        if not t or not ksn_in_scope(claims, t.dpd, t.dpc, t.dprt):
            continue
        rows.append({
            "tpsId": t.id,
            "dpd": t.dpd,
            "dpc": t.dpc,
            "dprt": t.dprt,
            "nomorTps": t.nomor_tps,
            "jumlahSuara": int(v.jumlah_suara or 0),
            "status": sub.status if sub else "DRAFT",
        })
    rows.sort(key=lambda x: (-x["jumlahSuara"], x["dpd"], x["dpc"], x["dprt"], x["nomorTps"]))
    return jsonify(candidate=_serialize_candidate(c), items=rows, totalVotes=sum(r["jumlahSuara"] for r in rows))


@bp.post("/ksn/seed-2024")
@ksn_access_required
def seed_2024_endpoint():
    """Mengisi master Dapil PKPU 6/2023, 18 Partai Nasional, dan Caleg DPR RI/DPRD Prov 2024 secara idempoten."""
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat memuat template Pemilu 2024."), 403
    res = seed_pemilu_2024_sulut(actor_name=str(claims.get("adminName") or "Admin"))
    return jsonify(res), 200


@bp.get("/ksn/reference-2024")
@ksn_access_required
def reference_2024_endpoint():
    """Mengembalikan data referensi resmi rekapitulasi KPU RI/Sulut untuk Pemilu Legislatif 2024."""
    return jsonify(OFFICIAL_PILEG_2024_BENCHMARK)


@bp.get("/ksn/party-overview")
@ksn_access_required
def party_overview_endpoint():
    """Halaman 1: Ringkasan total suara tiap partai & total partai terdata."""
    claims = current_claims()
    event_id = (request.args.get("eventId") or "").strip()
    level = (request.args.get("level") or "ALL").strip().upper()
    if not event_id:
        ev = ElectionEvent.query.filter_by(is_active=True).order_by(ElectionEvent.tahun.desc()).first()
        if not ev:
            return jsonify(
                level=level, totalParties=0, totalVotesAllParties=0, nasdemTotalVotes=0,
                totalTps=0, submittedBallots=0, parties=[]
            )
        event_id = ev.id
    return jsonify(build_party_overview(claims, event_id=event_id, level=level))


@bp.get("/ksn/dapils/<dapil_id>/ballot-sheet")
@ksn_access_required
def dapil_ballot_sheet_endpoint(dapil_id):
    """Halaman 2: Lembar Kertas Suara 1 Dapil (partai, daftar caleg, dan total suara)."""
    claims = current_claims()
    dapil = db.session.get(ElectionDapil, dapil_id)
    if not dapil:
        return jsonify(error="Dapil tidak ditemukan."), 404
    return jsonify(build_dapil_ballot_sheet(claims, dapil))


@bp.get("/ksn/dapils-overview")
@ksn_access_required
def dapils_overview_endpoint():
    """Halaman 3: Daftar kotak tiap Dapil beserta jumlah TPS, foto, dan suara masuk."""
    claims = current_claims()
    event_id = (request.args.get("eventId") or "").strip()
    level = (request.args.get("level") or "DPRD_KABKOTA").strip().upper()
    dpd = (request.args.get("dpd") or "").strip() or None
    if not event_id:
        ev = ElectionEvent.query.filter_by(is_active=True).order_by(ElectionEvent.tahun.desc()).first()
        if not ev:
            return jsonify(items=[])
        event_id = ev.id
    return jsonify(items=build_dapils_overview(claims, event_id=event_id, level=level, dpd=dpd))


@bp.get("/ksn/dapils/<dapil_id>/tps-grouped")
@ksn_access_required
def dapil_tps_grouped_endpoint(dapil_id):
    """Halaman 3 Detail: Daftar TPS di dalam 1 Dapil dikelompokkan per Desa/Kelurahan."""
    claims = current_claims()
    dapil = db.session.get(ElectionDapil, dapil_id)
    if not dapil:
        return jsonify(error="Dapil tidak ditemukan."), 404
    return jsonify(build_dapil_tps_grouped(claims, dapil))


@bp.get("/ksn/dapils/<dapil_id>/region-tree")
@ksn_access_required
def dapil_region_tree_endpoint(dapil_id):
    """Halaman 3 Hirarki: Pohon Kab/Kota -> Kecamatan -> Desa/Kelurahan di dalam 1 Dapil."""
    claims = current_claims()
    dapil = db.session.get(ElectionDapil, dapil_id)
    if not dapil:
        return jsonify(error="Dapil tidak ditemukan."), 404
    return jsonify(build_dapil_region_tree(claims, dapil))


@bp.get("/ksn/dapils/<dapil_id>/village-tps")
@ksn_access_required
def dapil_village_tps_endpoint(dapil_id):
    """Halaman 3 Detail Desa: Daftar TPS spesifik di 1 Desa/Kelurahan dalam 1 Dapil."""
    claims = current_claims()
    dapil = db.session.get(ElectionDapil, dapil_id)
    if not dapil:
        return jsonify(error="Dapil tidak ditemukan."), 404
    dpd = (request.args.get("dpd") or "").strip()
    dpc = (request.args.get("dpc") or "").strip()
    dprt = (request.args.get("dprt") or "").strip()
    if not dpd or not dpc or not dprt:
        return jsonify(error="Parameter dpd, dpc, dan dprt wajib diisi."), 400
    return jsonify(build_dapil_village_tps(claims, dapil, dpd=dpd, dpc=dpc, dprt=dprt))


# ==================== 10. MASTER DEFAULT & SIMULASI DATA DUMMY 5 DETIK ====================


@bp.post("/ksn/dummy/setup")
@ksn_access_required
def dummy_setup_endpoint():
    """Menyembunyikan Pemilu 2024, menyimpan template Master Default, dan menyiapkan periode [DATA DUMMY]."""
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat menyiapkan data default & dummy."), 403
    res = setup_default_and_dummy_events(actor_name=str(claims.get("adminName") or "Admin"))
    return jsonify(res), 200


@bp.get("/ksn/dummy/status")
@ksn_access_required
def dummy_status_endpoint():
    """Mengembalikan progres simulasi TPS data dummy."""
    event_id = (request.args.get("eventId") or "").strip()
    if not event_id:
        ev = ElectionEvent.query.filter_by(jenis="DUMMY", is_active=True).first()
        if not ev:
            return jsonify(eventId="", totalTps=0, submittedTps=0, percent=0.0, done=False)
        event_id = ev.id
    return jsonify(get_dummy_simulation_status(event_id))


@bp.post("/ksn/dummy/tick")
@ksn_access_required
def dummy_tick_endpoint():
    """Menjalankan 1 batch pemasukan suara dummy (dipanggil otomatis tiap 5 detik dari UI)."""
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat menjalankan simulasi data dummy."), 403
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    if not event_id:
        ev = ElectionEvent.query.filter_by(jenis="DUMMY", is_active=True).first()
        if not ev:
            return jsonify(error="Periode DATA DUMMY belum dibuat."), 404
        event_id = ev.id
    batch_size = int(data.get("batchSize") or 120)
    try:
        res = run_dummy_simulation_tick(event_id=event_id, batch_size=batch_size)
        return jsonify(res), 200
    except ValueError as err:
        return jsonify(error=str(err)), 400


@bp.post("/ksn/dummy/reset")
@ksn_access_required
def dummy_reset_endpoint():
    """Mereset suara simulasi DATA DUMMY kembali ke 0% tanpa menghapus struktur master."""
    claims = current_claims()
    if not _is_global_ksn_manager(claims):
        return jsonify(error="Hanya Super Admin atau KSN Provinsi yang dapat mereset simulasi data dummy."), 403
    data = request.get_json(silent=True) or {}
    event_id = (data.get("eventId") or "").strip()
    if not event_id:
        ev = ElectionEvent.query.filter_by(jenis="DUMMY", is_active=True).first()
        if not ev:
            return jsonify(error="Periode DATA DUMMY belum dibuat."), 404
        event_id = ev.id
    try:
        res = reset_dummy_simulation_votes(event_id=event_id)
        return jsonify(res), 200
    except ValueError as err:
        return jsonify(error=str(err)), 400
