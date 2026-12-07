"""Layanan agregasi bottom-up (TPS -> DPRt -> DPC -> DPD -> Dapil), Sainte-Lague, dan resolusi Dapil KSN."""
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from sqlalchemy import case, func
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models_ksn import (
    ElectionCandidate,
    ElectionDapil,
    ElectionDapilArea,
    ElectionParty,
    TpsBallotSubmission,
    TpsCandidateVote,
    TpsEvidencePhoto,
    TpsLocation,
    TpsPartyVote,
)
from app.services.image_storage import resolve_stored_image_url
from app.utils import clean_region_name, ksn_in_scope


def resolve_dapil_for_tps(event_id: str, level: str, dpd: str, dpc: str) -> Optional[ElectionDapil]:
    """Menentukan Dapil yang menaungi suatu TPS berdasarkan level surat suara dan wilayah (DPD/DPC)."""
    lvl = (level or "").strip().upper()
    dapils = (
        ElectionDapil.query.filter_by(event_id=event_id, level=lvl)
        .order_by(ElectionDapil.urutan.asc(), ElectionDapil.nama_dapil.asc())
        .all()
    )
    if not dapils:
        return None

    c_dpd = clean_region_name(dpd)
    c_dpc = clean_region_name(dpc)

    # 1. Prioritaskan kecocokan paling spesifik: (dpd + dpc)
    for dapil in dapils:
        for area in dapil.areas:
            a_dpd = clean_region_name(area.dpd)
            a_dpc = (area.dpc or "ALL").strip()
            if a_dpd == c_dpd and a_dpc.upper() != "ALL" and clean_region_name(a_dpc) == c_dpc:
                return dapil

    # 2. Cocokkan DPD dengan cakupan seluruh kecamatan (dpc == ALL)
    for dapil in dapils:
        for area in dapil.areas:
            a_dpd = clean_region_name(area.dpd)
            a_dpc = (area.dpc or "ALL").strip().upper()
            if a_dpd == c_dpd and a_dpc == "ALL":
                return dapil

    # 3. Khusus DPR RI: fallback ke Dapil provinsi (area dpd == ALL atau dpd_induk == ALL)
    if lvl == "DPR_RI":
        for dapil in dapils:
            if (dapil.dpd_induk or "").strip().upper() == "ALL":
                return dapil
            for area in dapil.areas:
                if (area.dpd or "").strip().upper() == "ALL":
                    return dapil

    return None


def tps_matches_dapil(tps: TpsLocation, dapil: ElectionDapil) -> bool:
    """Memeriksa apakah suatu TPS berada di dalam cakupan area Dapil tertentu."""
    if dapil.level == "DPR_RI":
        if (dapil.dpd_induk or "").strip().upper() == "ALL":
            return True
    c_dpd = clean_region_name(tps.dpd)
    c_dpc = clean_region_name(tps.dpc)
    for area in dapil.areas:
        raw_dpd = (area.dpd or "").strip().upper()
        if raw_dpd == "ALL":
            return True
        if clean_region_name(area.dpd) == c_dpd:
            raw_dpc = (area.dpc or "ALL").strip()
            if raw_dpc.upper() == "ALL" or clean_region_name(raw_dpc) == c_dpc:
                return True
    return False


def compute_sainte_lague(party_totals: List[dict], kuota_kursi: int) -> Dict[str, int]:
    """Menghitung alokasi kursi metode Sainte-Lague (pembagi 1, 3, 5, 7, ...)."""
    seats: Dict[str, int] = {p["partyId"]: 0 for p in party_totals}
    if kuota_kursi <= 0:
        return seats

    quotients: List[Tuple[float, int, str]] = []
    for p in party_totals:
        votes = int(p.get("totalVotes") or 0)
        if votes <= 0:
            continue
        pid = p["partyId"]
        for k in range(kuota_kursi):
            divisor = 2 * k + 1
            quotients.append((votes / divisor, votes, pid))

    quotients.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _, _, pid in quotients[:kuota_kursi]:
        seats[pid] = seats.get(pid, 0) + 1
    return seats


def aggregate_votes_for_tps_list(
    event_id: str,
    level: str,
    tps_rows: List[TpsLocation],
    verified_only: bool = False,
) -> dict:
    """Menghitung agregasi suara dari kumpulan TPS secara bottom-up."""
    tps_ids = [t.id for t in tps_rows]
    parties = (
        ElectionParty.query.filter_by(event_id=event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    party_map = {p.id: p for p in parties}

    if not tps_ids:
        return {
            "totalTps": 0,
            "submittedTps": 0,
            "verifiedTps": 0,
            "totalDpt": 0,
            "penggunaHakPilih": 0,
            "suaraSah": 0,
            "suaraTidakSah": 0,
            "nasdemVotes": 0,
            "partyTotals": [
                {
                    "partyId": p.id,
                    "nomorUrut": p.nomor_urut,
                    "namaPartai": p.nama_partai,
                    "singkatan": p.singkatan,
                    "warnaHex": p.warna_hex,
                    "isNasdem": bool(p.is_nasdem),
                    "partyOnlyVotes": 0,
                    "candidateVotes": 0,
                    "totalVotes": 0,
                }
                for p in parties
            ],
            "subByTps": {},
            "votesBySub": {},
            "photoCountBySub": {},
        }

    tps_id_set = set(tps_ids)
    submissions = [
        s
        for s in TpsBallotSubmission.query.filter_by(event_id=event_id, level=level).all()
        if s.tps_id in tps_id_set
    ]

    sub_by_tps: Dict[str, TpsBallotSubmission] = {s.tps_id: s for s in submissions}
    active_subs = [
        s for s in submissions if (not verified_only or s.status == "VERIFIED") and s.status in ("SUBMITTED", "VERIFIED")
    ]
    all_sub_ids = [s.id for s in submissions]
    active_sub_ids = [s.id for s in active_subs]

    party_only_by_sub: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    cand_sum_by_sub: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    photo_count_by_sub: Dict[str, int] = defaultdict(int)

    if all_sub_ids:
        for pv in TpsPartyVote.query.filter(TpsPartyVote.submission_id.in_(all_sub_ids)).all():
            party_only_by_sub[pv.submission_id][pv.party_id] += int(pv.jumlah_suara or 0)
        for cv in TpsCandidateVote.query.filter(TpsCandidateVote.submission_id.in_(all_sub_ids)).all():
            cand_sum_by_sub[cv.submission_id][cv.party_id] += int(cv.jumlah_suara or 0)
        for ph in TpsEvidencePhoto.query.filter(TpsEvidencePhoto.submission_id.in_(all_sub_ids)).all():
            photo_count_by_sub[ph.submission_id] += 1

    party_only_totals: Dict[str, int] = defaultdict(int)
    cand_totals: Dict[str, int] = defaultdict(int)
    votes_by_sub: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for s in submissions:
        for pid in party_map:
            total_p = party_only_by_sub[s.id].get(pid, 0) + cand_sum_by_sub[s.id].get(pid, 0)
            votes_by_sub[s.id][pid] = total_p

    for sid in active_sub_ids:
        for pid, val in party_only_by_sub[sid].items():
            party_only_totals[pid] += val
        for pid, val in cand_sum_by_sub[sid].items():
            cand_totals[pid] += val

    total_dpt = sum(int(t.jumlah_dpt or 0) for t in tps_rows)
    pengguna = sum(int(s.pengguna_hak_pilih or 0) for s in active_subs)
    suara_sah = sum(int(s.suara_sah or 0) for s in active_subs)
    suara_tidak_sah = sum(int(s.suara_tidak_sah or 0) for s in active_subs)
    submitted_count = sum(1 for s in submissions if s.status in ("SUBMITTED", "VERIFIED"))
    verified_count = sum(1 for s in submissions if s.status == "VERIFIED")

    party_totals = []
    nasdem_votes = 0
    for p in parties:
        po = party_only_totals.get(p.id, 0)
        cv = cand_totals.get(p.id, 0)
        tot = po + cv
        if p.is_nasdem:
            nasdem_votes += tot
        party_totals.append({
            "partyId": p.id,
            "nomorUrut": p.nomor_urut,
            "namaPartai": p.nama_partai,
            "singkatan": p.singkatan,
            "warnaHex": p.warna_hex,
            "isNasdem": bool(p.is_nasdem),
            "partyOnlyVotes": po,
            "candidateVotes": cv,
            "totalVotes": tot,
        })

    return {
        "totalTps": len(tps_rows),
        "submittedTps": submitted_count,
        "verifiedTps": verified_count,
        "totalDpt": total_dpt,
        "penggunaHakPilih": pengguna,
        "suaraSah": suara_sah,
        "suaraTidakSah": suara_tidak_sah,
        "nasdemVotes": nasdem_votes,
        "partyTotals": party_totals,
        "subByTps": sub_by_tps,
        "votesBySub": votes_by_sub,
        "photoCountBySub": photo_count_by_sub,
    }


def build_tracking_payload(
    claims: dict,
    event_id: str,
    level: str,
    dpd: Optional[str] = None,
    dpc: Optional[str] = None,
    dprt: Optional[str] = None,
    verified_only: bool = False,
) -> dict:
    """Menghasilkan data tracking drill-down: Provinsi -> DPD -> DPC -> DPRt -> TPS."""
    all_tps = (
        TpsLocation.query.filter_by(event_id=event_id, is_active=True)
        .order_by(TpsLocation.dpd.asc(), TpsLocation.dpc.asc(), TpsLocation.dprt.asc(), TpsLocation.nomor_tps.asc())
        .all()
    )
    scoped_tps = [t for t in all_tps if ksn_in_scope(claims, t.dpd, t.dpc, t.dprt)]

    if dpd:
        scoped_tps = [t for t in scoped_tps if clean_region_name(t.dpd) == clean_region_name(dpd)]
    if dpc:
        scoped_tps = [t for t in scoped_tps if clean_region_name(t.dpc) == clean_region_name(dpc)]
    if dprt:
        scoped_tps = [t for t in scoped_tps if (t.dprt or "").strip().lower() == dprt.strip().lower()]

    agg = aggregate_votes_for_tps_list(event_id, level, scoped_tps, verified_only=verified_only)
    sub_by_tps = agg["subByTps"]
    votes_by_sub = agg["votesBySub"]
    photo_count_by_sub = agg["photoCountBySub"]
    nasdem_ids = {p["partyId"] for p in agg["partyTotals"] if p["isNasdem"]}

    # Tentukan level breakdown anak
    if dpd and dpc and dprt:
        child_type = "TPS"
        items = []
        for t in scoped_tps:
            sub = sub_by_tps.get(t.id)
            sid = sub.id if sub else None
            include_votes = bool(sub and sub.status in ("SUBMITTED", "VERIFIED") and (not verified_only or sub.status == "VERIFIED"))
            nasdem_v = sum(votes_by_sub[sid].get(pid, 0) for pid in nasdem_ids) if (sid and include_votes) else 0
            per_party = (
                {pid: votes_by_sub[sid].get(pid, 0) for pid in votes_by_sub[sid]}
                if (sid and include_votes)
                else {}
            )
            items.append({
                "tpsId": t.id,
                "label": f"TPS {t.nomor_tps}",
                "nomorTps": t.nomor_tps,
                "jenisTps": t.jenis_tps,
                "alamat": t.alamat or "",
                "dpd": t.dpd,
                "dpc": t.dpc,
                "dprt": t.dprt,
                "totalTps": 1,
                "submittedTps": 1 if (sub and sub.status in ("SUBMITTED", "VERIFIED")) else 0,
                "verifiedTps": 1 if (sub and sub.status == "VERIFIED") else 0,
                "status": sub.status if sub else "KOSONG",
                "totalDpt": int(t.jumlah_dpt or 0),
                "penggunaHakPilih": int(sub.pengguna_hak_pilih or 0) if (sub and include_votes) else 0,
                "suaraSah": int(sub.suara_sah or 0) if (sub and include_votes) else 0,
                "suaraTidakSah": int(sub.suara_tidak_sah or 0) if (sub and include_votes) else 0,
                "nasdemVotes": nasdem_v,
                "photoCount": photo_count_by_sub.get(sid, 0) if sid else 0,
                "submittedByName": sub.submitted_by_name if sub else None,
                "verifiedByName": sub.verified_by_name if sub else None,
                "partyVotes": per_party,
            })
    else:
        if not dpd:
            child_type = "DPD"
            key_fn = lambda t: t.dpd
        elif not dpc:
            child_type = "DPC"
            key_fn = lambda t: t.dpc
        else:
            child_type = "DPRT"
            key_fn = lambda t: t.dprt

        groups: Dict[str, List[TpsLocation]] = defaultdict(list)
        for t in scoped_tps:
            groups[key_fn(t)].append(t)

        items = []
        for label in sorted(groups.keys()):
            g_tps = groups[label]
            g_subs = [sub_by_tps[t.id] for t in g_tps if t.id in sub_by_tps]
            g_active = [
                s for s in g_subs if s.status in ("SUBMITTED", "VERIFIED") and (not verified_only or s.status == "VERIFIED")
            ]
            nasdem_v = 0
            for s in g_active:
                nasdem_v += sum(votes_by_sub[s.id].get(pid, 0) for pid in nasdem_ids)

            items.append({
                "label": label,
                "dpd": g_tps[0].dpd,
                "dpc": g_tps[0].dpc if child_type in ("DPC", "DPRT") else None,
                "dprt": g_tps[0].dprt if child_type == "DPRT" else None,
                "totalTps": len(g_tps),
                "submittedTps": sum(1 for s in g_subs if s.status in ("SUBMITTED", "VERIFIED")),
                "verifiedTps": sum(1 for s in g_subs if s.status == "VERIFIED"),
                "totalDpt": sum(int(t.jumlah_dpt or 0) for t in g_tps),
                "penggunaHakPilih": sum(int(s.pengguna_hak_pilih or 0) for s in g_active),
                "suaraSah": sum(int(s.suara_sah or 0) for s in g_active),
                "suaraTidakSah": sum(int(s.suara_tidak_sah or 0) for s in g_active),
                "nasdemVotes": nasdem_v,
                "photoCount": sum(photo_count_by_sub.get(s.id, 0) for s in g_subs),
            })

    return {
        "childType": child_type,
        "summary": {
            "totalTps": agg["totalTps"],
            "submittedTps": agg["submittedTps"],
            "verifiedTps": agg["verifiedTps"],
            "totalDpt": agg["totalDpt"],
            "penggunaHakPilih": agg["penggunaHakPilih"],
            "suaraSah": agg["suaraSah"],
            "suaraTidakSah": agg["suaraTidakSah"],
            "nasdemVotes": agg["nasdemVotes"],
            "partyTotals": agg["partyTotals"],
        },
        "items": items,
    }


def build_dapil_recap(claims: dict, dapil: ElectionDapil, verified_only: bool = False) -> dict:
    """Rekapitulasi suara Dapil, alokasi kursi Sainte-Lague, dan peringkat suara Caleg."""
    all_tps = (
        TpsLocation.query.filter_by(event_id=dapil.event_id, is_active=True)
        .order_by(TpsLocation.dpd.asc(), TpsLocation.dpc.asc(), TpsLocation.dprt.asc(), TpsLocation.nomor_tps.asc())
        .all()
    )
    dapil_tps = [t for t in all_tps if tps_matches_dapil(t, dapil) and ksn_in_scope(claims, t.dpd, t.dpc, t.dprt)]
    agg = aggregate_votes_for_tps_list(dapil.event_id, dapil.level, dapil_tps, verified_only=verified_only)

    seats = compute_sainte_lague(agg["partyTotals"], int(dapil.kuota_kursi or 0))
    for p in agg["partyTotals"]:
        p["seats"] = seats.get(p["partyId"], 0)
    agg["partyTotals"].sort(key=lambda x: (x["totalVotes"], -x["nomorUrut"]), reverse=True)

    # Agregasi per Caleg di Dapil ini
    candidates = (
        ElectionCandidate.query.filter_by(dapil_id=dapil.id, is_active=True)
        .order_by(ElectionCandidate.nomor_urut.asc())
        .all()
    )
    party_lookup = {p["partyId"]: p for p in agg["partyTotals"]}
    active_sub_ids = [
        s.id
        for s in agg["subByTps"].values()
        if s.status in ("SUBMITTED", "VERIFIED") and (not verified_only or s.status == "VERIFIED")
    ]
    cand_votes_map: Dict[str, int] = defaultdict(int)
    if active_sub_ids:
        for cv in TpsCandidateVote.query.filter(TpsCandidateVote.submission_id.in_(active_sub_ids)).all():
            cand_votes_map[cv.candidate_id] += int(cv.jumlah_suara or 0)

    cand_ranking = []
    for c in candidates:
        pinfo = party_lookup.get(c.party_id, {})
        cand_ranking.append({
            "candidateId": c.id,
            "partyId": c.party_id,
            "partySingkatan": pinfo.get("singkatan", ""),
            "partyNomorUrut": pinfo.get("nomorUrut", 0),
            "partyWarnaHex": pinfo.get("warnaHex", "#1A3282"),
            "isNasdem": bool(pinfo.get("isNasdem")),
            "nomorUrut": c.nomor_urut,
            "namaCaleg": c.nama_caleg,
            "jenisKelamin": c.jenis_kelamin,
            "totalVotes": cand_votes_map.get(c.id, 0),
        })
    cand_ranking.sort(key=lambda x: (x["totalVotes"], -x["nomorUrut"]), reverse=True)

    return {
        "dapil": {
            "id": dapil.id,
            "eventId": dapil.event_id,
            "level": dapil.level,
            "kodeDapil": dapil.kode_dapil,
            "namaDapil": dapil.nama_dapil,
            "dpdInduk": dapil.dpd_induk,
            "kuotaKursi": dapil.kuota_kursi,
        },
        "summary": {
            "totalTps": agg["totalTps"],
            "submittedTps": agg["submittedTps"],
            "verifiedTps": agg["verifiedTps"],
            "totalDpt": agg["totalDpt"],
            "penggunaHakPilih": agg["penggunaHakPilih"],
            "suaraSah": agg["suaraSah"],
            "suaraTidakSah": agg["suaraTidakSah"],
            "nasdemVotes": agg["nasdemVotes"],
        },
        "partyTotals": agg["partyTotals"],
        "candidateRanking": cand_ranking,
    }


def _load_scoped_tps_rows(claims: dict, event_id: str, dpd_filter: Optional[str] = None):
    """Memuat tuple ringan (id, dpd, dpc, dprt) untuk TPS aktif tanpa hidrasi ORM penuh."""
    q = db.session.query(
        TpsLocation.id,
        TpsLocation.dpd,
        TpsLocation.dpc,
        TpsLocation.dprt,
    ).filter_by(event_id=event_id, is_active=True)
    if dpd_filter and dpd_filter.strip().upper() not in ("", "ALL", "SULAWESI UTARA"):
        # Pre-filter by clean/exact dpd when a single Kab/Kota owns the Dapil
        rows = q.filter(TpsLocation.dpd == dpd_filter).all()
        if not rows:
            c_target = clean_region_name(dpd_filter)
            rows = [r for r in q.all() if clean_region_name(r.dpd) == c_target]
    else:
        rows = q.all()
    return [r for r in rows if ksn_in_scope(claims, r.dpd, r.dpc, r.dprt)]


def _build_tps_spatial_index(tps_rows) -> Tuple[Dict[str, list], Dict[Tuple[str, str], list]]:
    """Mengindeks TPS per (DPD) dan (DPD, DPC) agar pencocokan Dapil berjalan O(N)."""
    by_dpd: Dict[str, list] = defaultdict(list)
    by_dpd_dpc: Dict[Tuple[str, str], list] = defaultdict(list)
    for t in tps_rows:
        c_dpd = clean_region_name(t.dpd)
        c_dpc = clean_region_name(t.dpc)
        by_dpd[c_dpd].append(t)
        by_dpd_dpc[(c_dpd, c_dpc)].append(t)
    return by_dpd, by_dpd_dpc


def _select_dapil_tps_fast(
    dapil: ElectionDapil,
    all_tps,
    by_dpd: Dict[str, list],
    by_dpd_dpc: Dict[Tuple[str, str], list],
) -> list:
    """Mengambil daftar TPS di bawah naungan suatu Dapil tanpa nested loop O(Dapil * TPS)."""
    if dapil.level == "DPR_RI" and (dapil.dpd_induk or "").strip().upper() == "ALL":
        return all_tps

    selected: list = []
    seen_ids = set()
    for area in dapil.areas:
        raw_dpd = (area.dpd or "").strip()
        if raw_dpd.upper() == "ALL":
            return all_tps
        c_dpd = clean_region_name(raw_dpd)
        raw_dpc = (area.dpc or "ALL").strip()
        bucket = (
            by_dpd.get(c_dpd, [])
            if raw_dpc.upper() == "ALL"
            else by_dpd_dpc.get((c_dpd, clean_region_name(raw_dpc)), [])
        )
        for t in bucket:
            if t.id not in seen_ids:
                seen_ids.add(t.id)
                selected.append(t)
    return selected


def _is_global_scope(claims: dict) -> bool:
    role = (claims.get("role") or "").strip().upper()
    if role == "SUPER_ADMIN":
        return True
    dpd = (claims.get("dpdAccess") or "ALL").strip().upper()
    dpc = (claims.get("dpcAccess") or "ALL").strip().upper()
    dprt = (claims.get("dprtAccess") or "ALL").strip().upper()
    return dpd in ("", "ALL", "-") and dpc in ("", "ALL", "-") and dprt in ("", "ALL", "-")


def _aggregate_nasdem_and_stats_by_village(
    claims: dict,
    event_id: str,
    level: str,
    dpd_filter: Optional[str] = None,
) -> dict:
    """Agregasi TPS, laporan masuk, suara sah, suara NasDem, dan foto per (dpd, dpc, dprt) langsung via SQL GROUP BY."""
    is_global = _is_global_scope(claims)

    def _matches_dpd_hint(dpd_val: str) -> bool:
        if not dpd_filter or dpd_filter.strip().upper() in ("", "ALL", "SULAWESI UTARA"):
            return True
        return clean_region_name(dpd_val) == clean_region_name(dpd_filter)

    # 1. Hitung total TPS per (dpd, dpc, dprt)
    tps_q = db.session.query(
        TpsLocation.dpd,
        TpsLocation.dpc,
        TpsLocation.dprt,
        func.count(TpsLocation.id),
    ).filter(TpsLocation.event_id == event_id, TpsLocation.is_active.is_(True))
    if dpd_filter and dpd_filter.strip().upper() not in ("", "ALL", "SULAWESI UTARA"):
        # Gunakan clean filter di Python setelah group jika format nama berbeda; untuk kecepatan ekstra bila exact match ada:
        exact_cnt = tps_q.filter(TpsLocation.dpd == dpd_filter).count()
        if exact_cnt > 0:
            tps_q = tps_q.filter(TpsLocation.dpd == dpd_filter)

    village_stats: Dict[Tuple[str, str, str], dict] = {}
    for g_dpd, g_dpc, g_dprt, cnt in tps_q.group_by(TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt).all():
        if not _matches_dpd_hint(g_dpd):
            continue
        if not is_global and not ksn_in_scope(claims, g_dpd, g_dpc, g_dprt):
            continue
        village_stats[(g_dpd, g_dpc, g_dprt)] = {
            "dpd": g_dpd,
            "dpc": g_dpc,
            "dprt": g_dprt,
            "totalTps": int(cnt or 0),
            "submittedTps": 0,
            "verifiedTps": 0,
            "suaraSah": 0,
            "nasdemVotes": 0,
            "photoCount": 0,
        }

    # 2. Hitung laporan masuk, verifikasi, & suara sah per (dpd, dpc, dprt)
    sub_q = (
        db.session.query(
            TpsLocation.dpd,
            TpsLocation.dpc,
            TpsLocation.dprt,
            func.sum(case((TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")), 1), else_=0)),
            func.sum(case((TpsBallotSubmission.status == "VERIFIED", 1), else_=0)),
            func.coalesce(
                func.sum(case((TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")), TpsBallotSubmission.suara_sah), else_=0)),
                0,
            ),
        )
        .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
        .filter(
            TpsBallotSubmission.event_id == event_id,
            TpsBallotSubmission.level == level,
            TpsLocation.is_active.is_(True),
        )
        .group_by(TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
    )
    for g_dpd, g_dpc, g_dprt, sub_cnt, ver_cnt, sah_sum in sub_q.all():
        st = village_stats.get((g_dpd, g_dpc, g_dprt))
        if st:
            st["submittedTps"] = int(sub_cnt or 0)
            st["verifiedTps"] = int(ver_cnt or 0)
            st["suaraSah"] = int(sah_sum or 0)

    # 3. Hitung suara NasDem (partai + caleg) per (dpd, dpc, dprt)
    nasdem_party_ids = [
        p.id for p in ElectionParty.query.filter_by(event_id=event_id, is_nasdem=True).all()
    ]
    if nasdem_party_ids:
        pv_q = (
            db.session.query(
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsPartyVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsPartyVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.level == level,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
                TpsPartyVote.party_id.in_(nasdem_party_ids),
            )
            .group_by(TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
        )
        for g_dpd, g_dpc, g_dprt, v_sum in pv_q.all():
            st = village_stats.get((g_dpd, g_dpc, g_dprt))
            if st:
                st["nasdemVotes"] += int(v_sum or 0)

        cv_q = (
            db.session.query(
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsCandidateVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsCandidateVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.level == level,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
                TpsCandidateVote.party_id.in_(nasdem_party_ids),
            )
            .group_by(TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
        )
        for g_dpd, g_dpc, g_dprt, v_sum in cv_q.all():
            st = village_stats.get((g_dpd, g_dpc, g_dprt))
            if st:
                st["nasdemVotes"] += int(v_sum or 0)

    # 4. Hitung jumlah foto C.Hasil per (dpd, dpc, dprt)
    ph_q = (
        db.session.query(
            TpsLocation.dpd,
            TpsLocation.dpc,
            TpsLocation.dprt,
            func.count(TpsEvidencePhoto.id),
        )
        .join(TpsBallotSubmission, TpsEvidencePhoto.submission_id == TpsBallotSubmission.id)
        .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
        .filter(
            TpsBallotSubmission.event_id == event_id,
            TpsBallotSubmission.level == level,
        )
        .group_by(TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
    )
    for g_dpd, g_dpc, g_dprt, ph_cnt in ph_q.all():
        st = village_stats.get((g_dpd, g_dpc, g_dprt))
        if st:
            st["photoCount"] = int(ph_cnt or 0)

    return village_stats


def build_party_overview(claims: dict, event_id: str, level: str = "ALL") -> dict:
    """Ringkasan keseluruhan suara tiap partai via SQL GROUP BY (cepat pada ribuan TPS)."""
    parties = (
        ElectionParty.query.filter_by(event_id=event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    lvl = (level or "ALL").strip().upper()
    is_global = _is_global_scope(claims)

    party_only_map: Dict[str, int] = defaultdict(int)
    cand_map: Dict[str, int] = defaultdict(int)

    if is_global:
        total_tps = (
            db.session.query(func.count(TpsLocation.id))
            .filter(TpsLocation.event_id == event_id, TpsLocation.is_active.is_(True))
            .scalar()
            or 0
        )
        sub_cnt_q = db.session.query(func.count(TpsBallotSubmission.id)).filter(
            TpsBallotSubmission.event_id == event_id,
            TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
        )
        pv_q = (
            db.session.query(TpsPartyVote.party_id, func.coalesce(func.sum(TpsPartyVote.jumlah_suara), 0))
            .join(TpsBallotSubmission, TpsPartyVote.submission_id == TpsBallotSubmission.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
        )
        cv_q = (
            db.session.query(TpsCandidateVote.party_id, func.coalesce(func.sum(TpsCandidateVote.jumlah_suara), 0))
            .join(TpsBallotSubmission, TpsCandidateVote.submission_id == TpsBallotSubmission.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
        )
        if lvl in ("DPR_RI", "DPRD_PROV", "DPRD_KABKOTA"):
            sub_cnt_q = sub_cnt_q.filter(TpsBallotSubmission.level == lvl)
            pv_q = pv_q.filter(TpsBallotSubmission.level == lvl)
            cv_q = cv_q.filter(TpsBallotSubmission.level == lvl)

        submitted_ballots = int(sub_cnt_q.scalar() or 0)
        for pid, total_val in pv_q.group_by(TpsPartyVote.party_id).all():
            party_only_map[pid] = int(total_val or 0)
        for pid, total_val in cv_q.group_by(TpsCandidateVote.party_id).all():
            cand_map[pid] = int(total_val or 0)
    else:
        scoped_tps = _load_scoped_tps_rows(claims, event_id)
        total_tps = len(scoped_tps)
        tps_id_set = {t.id for t in scoped_tps}

        sub_rows_q = db.session.query(TpsBallotSubmission.tps_id).filter(
            TpsBallotSubmission.event_id == event_id,
            TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
        )
        pv_q = (
            db.session.query(
                TpsPartyVote.party_id,
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsPartyVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsPartyVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
        )
        cv_q = (
            db.session.query(
                TpsCandidateVote.party_id,
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsCandidateVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsCandidateVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == event_id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
        )
        if lvl in ("DPR_RI", "DPRD_PROV", "DPRD_KABKOTA"):
            sub_rows_q = sub_rows_q.filter(TpsBallotSubmission.level == lvl)
            pv_q = pv_q.filter(TpsBallotSubmission.level == lvl)
            cv_q = cv_q.filter(TpsBallotSubmission.level == lvl)

        submitted_ballots = sum(1 for (tid,) in sub_rows_q.all() if tid in tps_id_set)
        for pid, g_dpd, g_dpc, g_dprt, val in pv_q.group_by(
            TpsPartyVote.party_id, TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt
        ).all():
            if ksn_in_scope(claims, g_dpd, g_dpc, g_dprt):
                party_only_map[pid] += int(val or 0)
        for pid, g_dpd, g_dpc, g_dprt, val in cv_q.group_by(
            TpsCandidateVote.party_id, TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt
        ).all():
            if ksn_in_scope(claims, g_dpd, g_dpc, g_dprt):
                cand_map[pid] += int(val or 0)

    items = []
    total_all = 0
    nasdem_total = 0
    for p in parties:
        po = party_only_map.get(p.id, 0)
        cv = cand_map.get(p.id, 0)
        tot = po + cv
        total_all += tot
        if p.is_nasdem:
            nasdem_total += tot
        items.append({
            "id": p.id,
            "nomorUrut": int(p.nomor_urut),
            "namaPartai": p.nama_partai,
            "singkatan": p.singkatan,
            "warnaHex": p.warna_hex or "#1A3282",
            "logoUrl": resolve_stored_image_url(p.logo_url) if p.logo_url else None,
            "isNasdem": bool(p.is_nasdem),
            "partyOnlyVotes": po,
            "candidateVotes": cv,
            "totalVotes": tot,
        })

    return {
        "level": lvl,
        "totalParties": len(items),
        "totalVotesAllParties": total_all,
        "nasdemTotalVotes": nasdem_total,
        "totalTps": int(total_tps),
        "submittedBallots": int(submitted_ballots),
        "parties": items,
    }


def build_dapil_ballot_sheet(claims: dict, dapil: ElectionDapil) -> dict:
    """Data Kertas Suara 1 Dapil via SQL GROUP BY: semua partai, daftar caleg, dan total suara."""
    is_global = _is_global_scope(claims)
    dpd_hint = dapil.dpd_induk if dapil.level == "DPRD_KABKOTA" else None
    v_stats = _aggregate_nasdem_and_stats_by_village(
        claims, dapil.event_id, dapil.level, dpd_filter=dpd_hint
    )

    area_match_cache: Dict[Tuple[str, str], bool] = {}

    def _area_matches(g_dpd: str, g_dpc: str) -> bool:
        k = (g_dpd, g_dpc)
        if k in area_match_cache:
            return area_match_cache[k]
        res = _dapil_covers_dpd_dpc(dapil, g_dpd, g_dpc)
        area_match_cache[k] = res
        return res

    total_tps = 0
    submitted_tps = 0
    for (g_dpd, g_dpc, _), st in v_stats.items():
        if _area_matches(g_dpd, g_dpc):
            total_tps += st["totalTps"]
            submitted_tps += st["submittedTps"]

    party_only_map: Dict[str, int] = defaultdict(int)
    cand_vote_map: Dict[str, int] = defaultdict(int)

    if is_global:
        for pid, v_sum in (
            db.session.query(TpsPartyVote.party_id, func.coalesce(func.sum(TpsPartyVote.jumlah_suara), 0))
            .join(TpsBallotSubmission, TpsPartyVote.submission_id == TpsBallotSubmission.id)
            .filter(
                TpsBallotSubmission.event_id == dapil.event_id,
                TpsBallotSubmission.level == dapil.level,
                TpsBallotSubmission.dapil_id == dapil.id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
            .group_by(TpsPartyVote.party_id)
            .all()
        ):
            party_only_map[pid] = int(v_sum or 0)

        for cid, v_sum in (
            db.session.query(TpsCandidateVote.candidate_id, func.coalesce(func.sum(TpsCandidateVote.jumlah_suara), 0))
            .join(TpsBallotSubmission, TpsCandidateVote.submission_id == TpsBallotSubmission.id)
            .filter(
                TpsBallotSubmission.event_id == dapil.event_id,
                TpsBallotSubmission.level == dapil.level,
                TpsBallotSubmission.dapil_id == dapil.id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
            .group_by(TpsCandidateVote.candidate_id)
            .all()
        ):
            cand_vote_map[cid] = int(v_sum or 0)
    else:
        for pid, g_dpd, g_dpc, g_dprt, v_sum in (
            db.session.query(
                TpsPartyVote.party_id,
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsPartyVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsPartyVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == dapil.event_id,
                TpsBallotSubmission.level == dapil.level,
                TpsBallotSubmission.dapil_id == dapil.id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
            .group_by(TpsPartyVote.party_id, TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
            .all()
        ):
            if ksn_in_scope(claims, g_dpd, g_dpc, g_dprt):
                party_only_map[pid] += int(v_sum or 0)

        for cid, g_dpd, g_dpc, g_dprt, v_sum in (
            db.session.query(
                TpsCandidateVote.candidate_id,
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                func.coalesce(func.sum(TpsCandidateVote.jumlah_suara), 0),
            )
            .join(TpsBallotSubmission, TpsCandidateVote.submission_id == TpsBallotSubmission.id)
            .join(TpsLocation, TpsBallotSubmission.tps_id == TpsLocation.id)
            .filter(
                TpsBallotSubmission.event_id == dapil.event_id,
                TpsBallotSubmission.level == dapil.level,
                TpsBallotSubmission.dapil_id == dapil.id,
                TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
            )
            .group_by(TpsCandidateVote.candidate_id, TpsLocation.dpd, TpsLocation.dpc, TpsLocation.dprt)
            .all()
        ):
            if ksn_in_scope(claims, g_dpd, g_dpc, g_dprt):
                cand_vote_map[cid] += int(v_sum or 0)

    parties = (
        ElectionParty.query.filter_by(event_id=dapil.event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    candidates = (
        ElectionCandidate.query.filter_by(event_id=dapil.event_id, dapil_id=dapil.id, is_active=True)
        .order_by(ElectionCandidate.nomor_urut.asc())
        .all()
    )
    cands_by_party: Dict[str, List[dict]] = defaultdict(list)
    for c in candidates:
        cands_by_party[c.party_id].append({
            "id": c.id,
            "nomorUrut": int(c.nomor_urut),
            "namaCaleg": c.nama_caleg,
            "jenisKelamin": c.jenis_kelamin or "L",
            "totalVotes": cand_vote_map.get(c.id, 0),
        })

    ballot_parties = []
    for p in parties:
        p_only = party_only_map.get(p.id, 0)
        p_cands = cands_by_party.get(p.id, [])
        p_tot = p_only + sum(c["totalVotes"] for c in p_cands)
        ballot_parties.append({
            "id": p.id,
            "nomorUrut": int(p.nomor_urut),
            "namaPartai": p.nama_partai,
            "singkatan": p.singkatan,
            "warnaHex": p.warna_hex or "#1A3282",
            "logoUrl": resolve_stored_image_url(p.logo_url) if p.logo_url else None,
            "isNasdem": bool(p.is_nasdem),
            "partyOnlyVotes": p_only,
            "totalVotes": p_tot,
            "candidates": p_cands,
        })

    return {
        "dapil": {
            "id": dapil.id,
            "eventId": dapil.event_id,
            "level": dapil.level,
            "namaDapil": dapil.nama_dapil,
            "dpdInduk": dapil.dpd_induk or "ALL",
            "kuotaKursi": int(dapil.kuota_kursi or 1),
            "areas": [{"dpd": a.dpd, "dpc": a.dpc} for a in (dapil.areas or [])],
        },
        "totalTps": total_tps,
        "submittedTps": submitted_tps,
        "parties": ballot_parties,
    }


def _dapil_covers_dpd_dpc(dapil: ElectionDapil, dpd: str, dpc: str) -> bool:
    if dapil.level == "DPR_RI" and (dapil.dpd_induk or "").strip().upper() == "ALL":
        return True
    c_dpd = clean_region_name(dpd)
    c_dpc = clean_region_name(dpc)
    for area in dapil.areas:
        raw_dpd = (area.dpd or "").strip()
        if raw_dpd.upper() == "ALL":
            return True
        if clean_region_name(raw_dpd) == c_dpd:
            raw_dpc = (area.dpc or "ALL").strip()
            if raw_dpc.upper() == "ALL" or clean_region_name(raw_dpc) == c_dpc:
                return True
    return False


def build_dapils_overview(claims: dict, event_id: str, level: str, dpd: Optional[str] = None) -> List[dict]:
    """Daftar kotak-kotak Dapil beserta ringkasan lokasi, jumlah TPS, foto C.Hasil, dan total suara (via SQL GROUP BY)."""
    dapils = (
        ElectionDapil.query.options(joinedload(ElectionDapil.areas))
        .filter_by(event_id=event_id, level=level)
        .order_by(ElectionDapil.urutan.asc(), ElectionDapil.nama_dapil.asc())
        .all()
    )
    if dpd:
        c_dpd = clean_region_name(dpd)
        dapils = [
            d for d in dapils
            if clean_region_name(d.dpd_induk or "") == c_dpd
            or any(clean_region_name(a.dpd) == c_dpd or (a.dpd or "").upper() == "ALL" for a in d.areas)
        ]

    v_stats = _aggregate_nasdem_and_stats_by_village(
        claims, event_id, level, dpd_filter=dpd if level == "DPRD_KABKOTA" else None
    )

    # Fold 1.839 village stats into max 171 (dpd, dpc) buckets once
    dpc_buckets: Dict[Tuple[str, str], dict] = {}
    for (g_dpd, g_dpc, _), st in v_stats.items():
        key = (clean_region_name(g_dpd), clean_region_name(g_dpc))
        b = dpc_buckets.get(key)
        if not b:
            b = {
                "dpd": key[0],
                "dpc": key[1],
                "totalTps": 0,
                "submittedTps": 0,
                "verifiedTps": 0,
                "photoCount": 0,
                "suaraSah": 0,
                "nasdemVotes": 0,
            }
            dpc_buckets[key] = b
        b["totalTps"] += st["totalTps"]
        b["submittedTps"] += st["submittedTps"]
        b["verifiedTps"] += st["verifiedTps"]
        b["photoCount"] += st["photoCount"]
        b["suaraSah"] += st["suaraSah"]
        b["nasdemVotes"] += st["nasdemVotes"]

    by_dpd_b: Dict[str, List[dict]] = defaultdict(list)
    for b in dpc_buckets.values():
        by_dpd_b[b["dpd"]].append(b)
    all_b = list(dpc_buckets.values())

    out = []
    for d in dapils:
        if d.level == "DPR_RI" and (d.dpd_induk or "").strip().upper() == "ALL":
            matched = all_b
        else:
            seen_keys = set()
            matched = []
            for a in d.areas:
                raw_dpd = (a.dpd or "").strip()
                if raw_dpd.upper() == "ALL":
                    matched = all_b
                    break
                c_dpd = clean_region_name(raw_dpd)
                raw_dpc = (a.dpc or "ALL").strip()
                if raw_dpc.upper() == "ALL":
                    for b in by_dpd_b.get(c_dpd, []):
                        bk = (b["dpd"], b["dpc"])
                        if bk not in seen_keys:
                            seen_keys.add(bk)
                            matched.append(b)
                else:
                    bk = (c_dpd, clean_region_name(raw_dpc))
                    if bk in dpc_buckets and bk not in seen_keys:
                        seen_keys.add(bk)
                        matched.append(dpc_buckets[bk])

        out.append({
            "id": d.id,
            "level": d.level,
            "namaDapil": d.nama_dapil,
            "dpdInduk": d.dpd_induk or "ALL",
            "kuotaKursi": int(d.kuota_kursi or 1),
            "areas": [{"dpd": a.dpd, "dpc": a.dpc} for a in (d.areas or [])],
            "totalTps": sum(x["totalTps"] for x in matched),
            "submittedTps": sum(x["submittedTps"] for x in matched),
            "verifiedTps": sum(x["verifiedTps"] for x in matched),
            "photoCount": sum(x["photoCount"] for x in matched),
            "suaraSah": sum(x["suaraSah"] for x in matched),
            "nasdemVotes": sum(x["nasdemVotes"] for x in matched),
        })
    return out


def build_dapil_tps_grouped(claims: dict, dapil: ElectionDapil) -> dict:
    """Daftar lokasi TPS di dalam 1 Dapil dikelompokkan per Kab/Kota > Kecamatan > Desa/Kelurahan."""
    all_tps = (
        TpsLocation.query.filter_by(event_id=dapil.event_id, is_active=True)
        .order_by(TpsLocation.dpd.asc(), TpsLocation.dpc.asc(), TpsLocation.dprt.asc(), TpsLocation.nomor_tps.asc())
        .all()
    )
    dapil_tps = [t for t in all_tps if tps_matches_dapil(t, dapil) and ksn_in_scope(claims, t.dpd, t.dpc, t.dprt)]
    tps_id_set = {t.id for t in dapil_tps}

    subs = [
        s
        for s in TpsBallotSubmission.query.filter_by(event_id=dapil.event_id, level=dapil.level).all()
        if s.tps_id in tps_id_set
    ] if tps_id_set else []
    sub_by_tps = {s.tps_id: s for s in subs}
    sub_ids = [s.id for s in subs]

    nasdem_party_ids = {
        p.id for p in ElectionParty.query.filter_by(event_id=dapil.event_id, is_nasdem=True).all()
    }
    nasdem_by_sub: Dict[str, int] = defaultdict(int)
    photo_by_sub: Dict[str, int] = defaultdict(int)
    if sub_ids:
        for pv in TpsPartyVote.query.filter(TpsPartyVote.submission_id.in_(sub_ids)).all():
            if pv.party_id in nasdem_party_ids:
                nasdem_by_sub[pv.submission_id] += int(pv.jumlah_suara or 0)
        for cv in TpsCandidateVote.query.filter(TpsCandidateVote.submission_id.in_(sub_ids)).all():
            if cv.party_id in nasdem_party_ids:
                nasdem_by_sub[cv.submission_id] += int(cv.jumlah_suara or 0)
        for ph in TpsEvidencePhoto.query.filter(TpsEvidencePhoto.submission_id.in_(sub_ids)).all():
            photo_by_sub[ph.submission_id] += 1

    # Group per (dpd, dpc, dprt)
    groups: Dict[Tuple[str, str, str], List[dict]] = defaultdict(list)
    for t in dapil_tps:
        s = sub_by_tps.get(t.id)
        is_sub = bool(s and s.status in ("SUBMITTED", "VERIFIED"))
        groups[(t.dpd, t.dpc, t.dprt)].append({
            "id": t.id,
            "nomorTps": t.nomor_tps,
            "jenisTps": t.jenis_tps,
            "jumlahDpt": int(t.jumlah_dpt or 0),
            "alamat": t.alamat or "",
            "dpd": t.dpd,
            "dpc": t.dpc,
            "dprt": t.dprt,
            "status": s.status if s else "KOSONG",
            "suaraSah": int(s.suara_sah or 0) if is_sub else 0,
            "suaraTidakSah": int(s.suara_tidak_sah or 0) if is_sub else 0,
            "nasdemVotes": nasdem_by_sub.get(s.id, 0) if (s and is_sub) else 0,
            "photoCount": photo_by_sub.get(s.id, 0) if s else 0,
        })

    villages = []
    for (g_dpd, g_dpc, g_dprt), tps_items in sorted(groups.items()):
        villages.append({
            "dpd": g_dpd,
            "dpc": g_dpc,
            "dprt": g_dprt,
            "totalTps": len(tps_items),
            "submittedTps": sum(1 for x in tps_items if x["status"] in ("SUBMITTED", "VERIFIED")),
            "suaraSah": sum(x["suaraSah"] for x in tps_items),
            "nasdemVotes": sum(x["nasdemVotes"] for x in tps_items),
            "photoCount": sum(x["photoCount"] for x in tps_items),
            "tpsList": tps_items,
        })

    return {
        "dapil": {
            "id": dapil.id,
            "level": dapil.level,
            "namaDapil": dapil.nama_dapil,
            "dpdInduk": dapil.dpd_induk or "ALL",
            "kuotaKursi": int(dapil.kuota_kursi or 1),
            "areas": [{"dpd": a.dpd, "dpc": a.dpc} for a in (dapil.areas or [])],
        },
        "totalTps": len(dapil_tps),
        "submittedTps": sum(v["submittedTps"] for v in villages),
        "suaraSah": sum(v["suaraSah"] for v in villages),
        "nasdemVotes": sum(v["nasdemVotes"] for v in villages),
        "villages": villages,
    }


def build_dapil_region_tree(claims: dict, dapil: ElectionDapil) -> dict:
    """Pohon hirarki wilayah (Kab/Kota -> Kecamatan -> Desa/Kelurahan) di dalam 1 Dapil via SQL GROUP BY."""
    dpd_hint = dapil.dpd_induk if dapil.level == "DPRD_KABKOTA" else None
    v_stats = _aggregate_nasdem_and_stats_by_village(
        claims, dapil.event_id, dapil.level, dpd_filter=dpd_hint
    )

    tree: Dict[str, Dict[str, Dict[str, dict]]] = {}
    area_match_cache: Dict[Tuple[str, str], bool] = {}
    total_tps_dapil = 0

    for (g_dpd, g_dpc, g_dprt), st in v_stats.items():
        k = (g_dpd, g_dpc)
        if k not in area_match_cache:
            area_match_cache[k] = _dapil_covers_dpd_dpc(dapil, g_dpd, g_dpc)
        if not area_match_cache[k]:
            continue

        total_tps_dapil += st["totalTps"]
        d_bucket = tree.setdefault(g_dpd, {})
        c_bucket = d_bucket.setdefault(g_dpc, {})
        c_bucket[g_dprt] = {
            "dprt": g_dprt,
            "totalTps": st["totalTps"],
            "submittedTps": st["submittedTps"],
            "suaraSah": st["suaraSah"],
            "nasdemVotes": st["nasdemVotes"],
            "photoCount": st["photoCount"],
        }

    dpd_list = []
    total_kec = 0
    total_desa = 0
    for dpd_name in sorted(tree.keys()):
        dpc_map = tree[dpd_name]
        subdistricts = []
        dpd_desa = 0
        dpd_tps = 0
        dpd_sub = 0
        dpd_sah = 0
        dpd_nasdem = 0
        dpd_photo = 0

        for dpc_name in sorted(dpc_map.keys()):
            v_map = dpc_map[dpc_name]
            villages = [v_map[v_name] for v_name in sorted(v_map.keys())]
            kec_tps = sum(v["totalTps"] for v in villages)
            kec_sub = sum(v["submittedTps"] for v in villages)
            kec_sah = sum(v["suaraSah"] for v in villages)
            kec_nasdem = sum(v["nasdemVotes"] for v in villages)
            kec_photo = sum(v["photoCount"] for v in villages)

            subdistricts.append({
                "dpc": dpc_name,
                "totalDesa": len(villages),
                "totalTps": kec_tps,
                "submittedTps": kec_sub,
                "suaraSah": kec_sah,
                "nasdemVotes": kec_nasdem,
                "photoCount": kec_photo,
                "villages": villages,
            })
            dpd_desa += len(villages)
            dpd_tps += kec_tps
            dpd_sub += kec_sub
            dpd_sah += kec_sah
            dpd_nasdem += kec_nasdem
            dpd_photo += kec_photo

        dpd_list.append({
            "dpd": dpd_name,
            "totalKecamatan": len(subdistricts),
            "totalDesa": dpd_desa,
            "totalTps": dpd_tps,
            "submittedTps": dpd_sub,
            "suaraSah": dpd_sah,
            "nasdemVotes": dpd_nasdem,
            "photoCount": dpd_photo,
            "subdistricts": subdistricts,
        })
        total_kec += len(subdistricts)
        total_desa += dpd_desa

    return {
        "dapil": {
            "id": dapil.id,
            "level": dapil.level,
            "namaDapil": dapil.nama_dapil,
            "dpdInduk": dapil.dpd_induk or "ALL",
            "kuotaKursi": int(dapil.kuota_kursi or 1),
            "areas": [{"dpd": a.dpd, "dpc": a.dpc} for a in (dapil.areas or [])],
        },
        "totalTps": total_tps_dapil,
        "submittedTps": sum(d["submittedTps"] for d in dpd_list),
        "suaraSah": sum(d["suaraSah"] for d in dpd_list),
        "nasdemVotes": sum(d["nasdemVotes"] for d in dpd_list),
        "totalKabKota": len(dpd_list),
        "totalKecamatan": total_kec,
        "totalDesa": total_desa,
        "dpdList": dpd_list,
    }


def build_dapil_village_tps(
    claims: dict,
    dapil: ElectionDapil,
    dpd: str,
    dpc: str,
    dprt: str,
) -> dict:
    """Mengambil daftar TPS spesifik pada 1 Desa/Kelurahan di dalam suatu Dapil (on-demand)."""
    if not ksn_in_scope(claims, dpd, dpc, dprt):
        return {"dpd": dpd, "dpc": dpc, "dprt": dprt, "tpsList": []}

    rows = (
        TpsLocation.query.filter_by(
            event_id=dapil.event_id,
            dpd=dpd,
            dpc=dpc,
            dprt=dprt,
            is_active=True,
        )
        .order_by(TpsLocation.nomor_tps.asc())
        .all()
    )
    if not rows:
        c_dpd = clean_region_name(dpd)
        c_dpc = clean_region_name(dpc)
        c_dprt = dprt.strip().lower()
        rows = [
            t
            for t in TpsLocation.query.filter_by(event_id=dapil.event_id, is_active=True)
            .order_by(TpsLocation.nomor_tps.asc())
            .all()
            if clean_region_name(t.dpd) == c_dpd
            and clean_region_name(t.dpc) == c_dpc
            and (t.dprt or "").strip().lower() == c_dprt
        ]

    dapil_tps = [t for t in rows if tps_matches_dapil(t, dapil)]
    tps_ids = [t.id for t in dapil_tps]
    subs = (
        TpsBallotSubmission.query.filter(
            TpsBallotSubmission.tps_id.in_(tps_ids),
            TpsBallotSubmission.level == dapil.level,
        ).all()
        if tps_ids
        else []
    )
    sub_by_tps = {s.tps_id: s for s in subs}
    sub_ids = [s.id for s in subs]

    nasdem_party_ids = {
        p.id for p in ElectionParty.query.filter_by(event_id=dapil.event_id, is_nasdem=True).all()
    }
    nasdem_by_sub: Dict[str, int] = defaultdict(int)
    photo_by_sub: Dict[str, int] = defaultdict(int)
    if sub_ids:
        for pv in TpsPartyVote.query.filter(TpsPartyVote.submission_id.in_(sub_ids)).all():
            if pv.party_id in nasdem_party_ids:
                nasdem_by_sub[pv.submission_id] += int(pv.jumlah_suara or 0)
        for cv in TpsCandidateVote.query.filter(TpsCandidateVote.submission_id.in_(sub_ids)).all():
            if cv.party_id in nasdem_party_ids:
                nasdem_by_sub[cv.submission_id] += int(cv.jumlah_suara or 0)
        for ph in TpsEvidencePhoto.query.filter(TpsEvidencePhoto.submission_id.in_(sub_ids)).all():
            photo_by_sub[ph.submission_id] += 1

    tps_list = []
    for t in dapil_tps:
        s = sub_by_tps.get(t.id)
        is_sub = bool(s and s.status in ("SUBMITTED", "VERIFIED"))
        tps_list.append({
            "id": t.id,
            "nomorTps": t.nomor_tps,
            "jenisTps": t.jenis_tps,
            "jumlahDpt": int(t.jumlah_dpt or 0),
            "alamat": t.alamat or "",
            "dpd": t.dpd,
            "dpc": t.dpc,
            "dprt": t.dprt,
            "status": s.status if s else "KOSONG",
            "suaraSah": int(s.suara_sah or 0) if is_sub else 0,
            "suaraTidakSah": int(s.suara_tidak_sah or 0) if is_sub else 0,
            "nasdemVotes": nasdem_by_sub.get(s.id, 0) if (s and is_sub) else 0,
            "photoCount": photo_by_sub.get(s.id, 0) if s else 0,
        })

    return {"dpd": dpd, "dpc": dpc, "dprt": dprt, "tpsList": tps_list}
