"""Layanan Master Default & Simulasi Data Dummy Real-Time KSN (suara masuk bertahap per 5 detik)."""
from collections import defaultdict
import random
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models_ksn import (
    ElectionCandidate,
    ElectionDapil,
    ElectionEvent,
    ElectionParty,
    TpsBallotSubmission,
    TpsCandidateVote,
    TpsEvidencePhoto,
    TpsLocation,
    TpsPartyVote,
)
from app.services.ksn_seed_2024 import seed_default_sulut_structure
from app.utils import clean_region_name

# Nama-nama fiktif realistis Sulawesi Utara untuk simulasi caleg dummy
DUMMY_FIRST_NAMES_MALE = [
    "Andi", "Budi", "Christian", "Denny", "Edwin", "Ferry", "Gerry", "Hendra",
    "Irfan", "Jefry", "Kevin", "Lukman", "Mario", "Noldy", "Oscar", "Petrus",
    "Rudi", "Stenly", "Taufik", "Vicky", "Willy", "Yohan", "Zulkifli", "Reza",
]
DUMMY_FIRST_NAMES_FEMALE = [
    "Amelia", "Beatrix", "Cindy", "Dewi", "Elsa", "Fitri", "Grace", "Hanna",
    "Indah", "Jeane", "Kartika", "Lidia", "Meiske", "Nova", "Olivia", "Priscilla",
    "Rina", "Sari", "Tiara", "Viona", "Wulan", "Yuli", "Zahra", "Nadia",
]
DUMMY_SURNAMES = [
    "Kawengian", "Tangkere", "Mokoagow", "Mamahit", "Lengkong", "Runtuwene",
    "Mokodompit", "Walukow", "Kandoli", "Paputungan", "Makalalag", "Suoth",
    "Mandagi", "Kalesaran", "Sondakh", "Palit", "Lumempouw", "Pangalila",
    "Rorong", "Manoppo", "Binol", "Ponto", "Kansil", "Tampemawa", "Luntungan",
    "Sumual", "Worang", "Tumewu", "Paat", "Lombogia", "Damopolii", "Pratama",
]

# Bobot suara partai realistis di Sulawesi Utara untuk simulasi
PARTY_WEIGHT_BY_NO = {
    1: 4.5,    # PKB
    2: 10.5,   # Gerindra
    3: 26.0,   # PDIP
    4: 15.0,   # Golkar
    5: 19.5,   # NasDem
    6: 0.7,    # Buruh
    7: 1.2,    # Gelora
    8: 3.5,    # PKS
    9: 0.6,    # PKN
    10: 1.4,   # Hanura
    11: 0.5,   # Garuda
    12: 3.8,   # PAN
    13: 0.6,   # PBB
    14: 13.5,  # Demokrat
    15: 2.8,   # PSI
    16: 2.2,   # Perindo
    17: 1.4,   # PPP
    24: 0.4,   # Ummat
}


def _collect_existing_party_logos() -> Dict[int, str]:
    """Mengumpulkan URL logo partai yang sudah diunggah dari seluruh event agar tidak hilang."""
    logos: Dict[int, str] = {}
    rows = (
        ElectionParty.query.filter(ElectionParty.logo_url.isnot(None))
        .order_by(ElectionParty.updated_at.desc())
        .all()
    )
    for p in rows:
        url = (p.logo_url or "").strip()
        if url and p.nomor_urut not in logos:
            logos[int(p.nomor_urut)] = url
    return logos


def _seed_dummy_candidates_for_event(event_id: str) -> int:
    """Mengisi nama-nama caleg fiktif (dummy) pada seluruh 67 Dapil (DPR RI, DPRD Prov, DPRD Kab/Kota)."""
    parties = (
        ElectionParty.query.filter_by(event_id=event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    dapils = (
        ElectionDapil.query.filter_by(event_id=event_id)
        .order_by(ElectionDapil.level.asc(), ElectionDapil.urutan.asc())
        .all()
    )
    existing_keys = set(
        db.session.query(
            ElectionCandidate.dapil_id,
            ElectionCandidate.party_id,
            ElectionCandidate.nomor_urut,
        )
        .filter_by(event_id=event_id)
        .all()
    )

    major_nos = {1, 2, 3, 4, 5, 14}
    new_cands: List[ElectionCandidate] = []
    name_idx = 0

    for d_idx, d in enumerate(dapils):
        kursi = max(3, int(d.kuota_kursi or 6))
        for p in parties:
            no = int(p.nomor_urut)
            if d.level == "DPR_RI":
                count = 6
            elif d.level == "DPRD_PROV":
                count = min(kursi, 6) if no in major_nos else 3
            else:
                if no == 5:
                    count = min(kursi, 5)
                elif no in major_nos:
                    count = 3
                else:
                    count = 2

            for pos in range(1, count + 1):
                key = (d.id, p.id, pos)
                if key in existing_keys:
                    continue
                existing_keys.add(key)

                is_female = (pos % 3 == 0)
                if is_female:
                    first = DUMMY_FIRST_NAMES_FEMALE[(name_idx + pos + d_idx) % len(DUMMY_FIRST_NAMES_FEMALE)]
                    gender = "P"
                else:
                    first = DUMMY_FIRST_NAMES_MALE[(name_idx + pos + d_idx) % len(DUMMY_FIRST_NAMES_MALE)]
                    gender = "L"
                last = DUMMY_SURNAMES[(name_idx * 7 + no * 3 + pos + d_idx) % len(DUMMY_SURNAMES)]
                name_idx += 1

                new_cands.append(
                    ElectionCandidate(
                        id=str(uuid.uuid4()),
                        event_id=event_id,
                        dapil_id=d.id,
                        party_id=p.id,
                        nomor_urut=pos,
                        nama_caleg=f"{first} {last}",
                        jenis_kelamin=gender,
                        is_active=True,
                    )
                )

    if new_cands:
        for start in range(0, len(new_cands), 1000):
            db.session.bulk_save_objects(new_cands[start : start + 1000])
    db.session.flush()
    return len(new_cands)


def setup_default_and_dummy_events(actor_name: str = "System") -> dict:
    """Menyembunyikan Pemilu 2024, menyimpan template Master Default (8.240 TPS & logo), dan menyiapkan periode [DATA DUMMY]."""
    logo_map = _collect_existing_party_logos()

    # 1. Sembunyikan periode Pemilu 2024 lama (tanpa menghapus aset/logo fisiknya)
    hidden_count = 0
    old_2024_events = ElectionEvent.query.filter_by(tahun=2024, jenis="PILEG").all()
    for ev24 in old_2024_events:
        if ev24.is_active:
            ev24.is_active = False
            hidden_count += 1

    # 2. Pastikan Master Default Pemilu Sulut (kosong suara, 18 partai + logo + 67 Dapil + 8.240 TPS)
    default_ev = ElectionEvent.query.filter_by(jenis="DEFAULT").first()
    if not default_ev:
        default_ev = ElectionEvent(
            id=str(uuid.uuid4()),
            nama="Master Default Pemilu Sulut",
            tahun=2029,
            jenis="DEFAULT",
            is_active=True,
            catatan="Template permanen default: 18 Partai (+ logo), 67 Dapil PKPU 6/2023, dan 8.240 TPS se-Sulawesi Utara.",
            created_by=actor_name,
        )
        db.session.add(default_ev)
        db.session.flush()
    seed_default_sulut_structure(default_ev.id, logo_by_nomor_urut=logo_map)

    # 3. Pastikan Periode Simulasi [DATA DUMMY]
    dummy_ev = ElectionEvent.query.filter_by(jenis="DUMMY").first()
    if not dummy_ev:
        dummy_ev = ElectionEvent(
            id=str(uuid.uuid4()),
            nama="[DATA DUMMY] Simulasi Pemilu Sulut",
            tahun=2029,
            jenis="DUMMY",
            is_active=True,
            catatan="DATA DUMMY SIMULASI: Seluruh angka suara dan nama caleg pada periode ini adalah simulasi bertahap.",
            created_by=actor_name,
        )
        db.session.add(dummy_ev)
        db.session.flush()
    else:
        dummy_ev.is_active = True
        if "[DATA DUMMY]" not in (dummy_ev.nama or "").upper():
            dummy_ev.nama = "[DATA DUMMY] Simulasi Pemilu Sulut"

    base_dummy = seed_default_sulut_structure(dummy_ev.id, logo_by_nomor_urut=logo_map)
    cands_added = _seed_dummy_candidates_for_event(dummy_ev.id)
    db.session.commit()

    total_tps = TpsLocation.query.filter_by(event_id=dummy_ev.id, is_active=True).count()
    return {
        "dummyEventId": dummy_ev.id,
        "dummyEventName": dummy_ev.nama,
        "defaultEventId": default_ev.id,
        "defaultEventName": default_ev.nama,
        "hidden2024Count": hidden_count,
        "tpsAdded": base_dummy["tpsAdded"],
        "totalTps": total_tps,
        "candidatesAdded": cands_added,
    }


def get_dummy_simulation_status(event_id: str) -> dict:
    """Mengembalikan progres jumlah TPS yang sudah masuk pada simulasi data dummy."""
    total_tps = TpsLocation.query.filter_by(event_id=event_id, is_active=True).count()
    submitted_tps = (
        db.session.query(TpsBallotSubmission.tps_id)
        .filter(
            TpsBallotSubmission.event_id == event_id,
            TpsBallotSubmission.level == "DPR_RI",
            TpsBallotSubmission.status.in_(("SUBMITTED", "VERIFIED")),
        )
        .count()
    )
    percent = round((submitted_tps / total_tps) * 100, 1) if total_tps > 0 else 0.0
    return {
        "eventId": event_id,
        "totalTps": total_tps,
        "submittedTps": submitted_tps,
        "percent": min(100.0, percent),
        "done": total_tps > 0 and submitted_tps >= total_tps,
    }


def _build_dapil_lookup(event_id: str) -> Tuple[str, Dict[str, str], Dict[Tuple[str, str], str]]:
    """Membuat peta cepat (dpd, dpc) -> dapil_id untuk DPR_RI, DPRD_PROV, dan DPRD_KABKOTA."""
    dapils = (
        ElectionDapil.query.options(joinedload(ElectionDapil.areas))
        .filter_by(event_id=event_id)
        .all()
    )
    dpr_ri_id = ""
    prov_by_dpd: Dict[str, str] = {}
    kab_by_dpd_dpc: Dict[Tuple[str, str], str] = {}

    for d in dapils:
        if d.level == "DPR_RI":
            dpr_ri_id = d.id
        elif d.level == "DPRD_PROV":
            for a in d.areas:
                prov_by_dpd[clean_region_name(a.dpd)] = d.id
        elif d.level == "DPRD_KABKOTA":
            for a in d.areas:
                kab_by_dpd_dpc[(clean_region_name(a.dpd), clean_region_name(a.dpc))] = d.id

    return dpr_ri_id, prov_by_dpd, kab_by_dpd_dpc


def _distribute_int(total: int, weights: List[float]) -> List[int]:
    """Membagi integer `total` secara proporsional sesuai `weights` dengan jumlah tepat == `total`."""
    if total <= 0 or not weights:
        return [0] * len(weights)
    w_sum = sum(weights)
    if w_sum <= 0:
        return [0] * len(weights)
    raw = [(total * w) / w_sum for w in weights]
    floored = [int(x) for x in raw]
    rem = total - sum(floored)
    if rem > 0:
        remainders = sorted(
            range(len(weights)),
            key=lambda i: raw[i] - floored[i],
            reverse=True,
        )
        for idx in remainders[:rem]:
            floored[idx] += 1
    return floored


def run_dummy_simulation_tick(event_id: str, batch_size: int = 120) -> dict:
    """Memasukkan suara dummy untuk `batch_size` TPS berikutnya (sekaligus DPR RI, DPRD Prov, DPRD Kab/Kota)."""
    ev = db.session.get(ElectionEvent, event_id)
    if not ev:
        raise ValueError("Periode pemilu tidak ditemukan.")
    if ev.jenis != "DUMMY":
        raise ValueError("Simulasi otomatis hanya dapat dijalankan pada periode bertanda DATA DUMMY.")

    batch = max(10, min(500, int(batch_size or 120)))

    all_tps = (
        db.session.query(
            TpsLocation.id,
            TpsLocation.dpd,
            TpsLocation.dpc,
            TpsLocation.dprt,
            TpsLocation.nomor_tps,
            TpsLocation.jumlah_dpt,
        )
        .filter_by(event_id=event_id, is_active=True)
        .order_by(TpsLocation.dpd.asc(), TpsLocation.dpc.asc(), TpsLocation.dprt.asc(), TpsLocation.nomor_tps.asc())
        .all()
    )
    total_tps = len(all_tps)

    existing_sub_rows = (
        db.session.query(TpsBallotSubmission.tps_id, TpsBallotSubmission.level)
        .filter_by(event_id=event_id)
        .all()
    )
    existing_pairs = {(r[0], r[1]) for r in existing_sub_rows}
    submitted_dpr_tps = {r[0] for r in existing_sub_rows if r[1] == "DPR_RI"}

    # Round-robin per Kabupaten/Kota supaya semua daerah & Dapil naik bersamaan tiap 5 detik
    pending_by_dpd: Dict[str, list] = defaultdict(list)
    for t in all_tps:
        if t.id not in submitted_dpr_tps:
            pending_by_dpd[t.dpd].append(t)

    selected_tps = []
    dpd_queues = list(pending_by_dpd.values())
    idx_per_q = [0] * len(dpd_queues)
    while len(selected_tps) < batch:
        progressed = False
        for q_i, q in enumerate(dpd_queues):
            pos = idx_per_q[q_i]
            if pos < len(q):
                selected_tps.append(q[pos])
                idx_per_q[q_i] = pos + 1
                progressed = True
                if len(selected_tps) >= batch:
                    break
        if not progressed:
            break

    if not selected_tps:
        return {
            "processedTps": 0,
            "totalSubmittedTps": len(submitted_dpr_tps),
            "totalTps": total_tps,
            "percent": 100.0 if total_tps > 0 else 0.0,
            "done": True,
            "recentLocations": [],
        }

    parties = (
        ElectionParty.query.filter_by(event_id=event_id, is_active=True)
        .order_by(ElectionParty.nomor_urut.asc())
        .all()
    )
    base_weights = [PARTY_WEIGHT_BY_NO.get(int(p.nomor_urut), 1.0) for p in parties]

    cands_rows = (
        db.session.query(ElectionCandidate.id, ElectionCandidate.dapil_id, ElectionCandidate.party_id)
        .filter_by(event_id=event_id, is_active=True)
        .order_by(ElectionCandidate.nomor_urut.asc())
        .all()
    )
    cands_map: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for cid, dapil_id, party_id in cands_rows:
        cands_map[(dapil_id, party_id)].append(cid)

    dpr_ri_id, prov_by_dpd, kab_by_dpd_dpc = _build_dapil_lookup(event_id)
    now_dt = datetime.now(timezone.utc)

    sub_inserts: List[dict] = []
    pv_inserts: List[dict] = []
    cv_inserts: List[dict] = []
    recent_locs: List[str] = []
    seen_locs = set()

    for t in selected_tps:
        c_dpd = clean_region_name(t.dpd)
        c_dpc = clean_region_name(t.dpc)
        d_prov = prov_by_dpd.get(c_dpd)
        d_kab = kab_by_dpd_dpc.get((c_dpd, c_dpc))

        loc_label = f"TPS {t.nomor_tps} {t.dprt} ({t.dpd})"
        if loc_label not in seen_locs and len(recent_locs) < 4:
            seen_locs.add(loc_label)
            recent_locs.append(loc_label)

        dpt = max(120, int(t.jumlah_dpt or 240))
        turnout = max(60, int(round(dpt * random.uniform(0.74, 0.88))))

        level_targets = [
            ("DPR_RI", dpr_ri_id),
            ("DPRD_PROV", d_prov),
            ("DPRD_KABKOTA", d_kab),
        ]

        for lvl_name, dapil_id in level_targets:
            if not dapil_id or (t.id, lvl_name) in existing_pairs:
                continue

            invalid_votes = max(1, int(round(turnout * random.uniform(0.01, 0.04))))
            valid_votes = max(30, turnout - invalid_votes)

            jittered_weights = [w * random.uniform(0.68, 1.38) for w in base_weights]
            party_totals = _distribute_int(valid_votes, jittered_weights)

            sub_id = str(uuid.uuid4())
            sub_inserts.append({
                "id": sub_id,
                "event_id": event_id,
                "tps_id": t.id,
                "dapil_id": dapil_id,
                "level": lvl_name,
                "pengguna_hak_pilih": valid_votes + invalid_votes,
                "suara_sah": valid_votes,
                "suara_tidak_sah": invalid_votes,
                "catatan": "Simulasi data dummy bertahap",
                "status": "SUBMITTED",
                "submitted_by_nik": "DUMMY_BOT",
                "submitted_by_name": "Simulasi KSN",
                "created_at": now_dt,
                "updated_at": now_dt,
            })

            for p_obj, p_tot in zip(parties, party_totals):
                if p_tot <= 0:
                    continue
                cand_ids = cands_map.get((dapil_id, p_obj.id), [])
                if not cand_ids:
                    pv_inserts.append({
                        "id": str(uuid.uuid4()),
                        "submission_id": sub_id,
                        "party_id": p_obj.id,
                        "jumlah_suara": p_tot,
                    })
                    continue

                # ~28%-42% coblos Partai, sisanya tersebar ke Caleg (lebih besar ke no urut atas)
                party_only = int(round(p_tot * random.uniform(0.26, 0.42)))
                cand_pool = p_tot - party_only
                if party_only > 0:
                    pv_inserts.append({
                        "id": str(uuid.uuid4()),
                        "submission_id": sub_id,
                        "party_id": p_obj.id,
                        "jumlah_suara": party_only,
                    })

                if cand_pool > 0:
                    c_weights = [
                        max(0.25, (len(cand_ids) - i) * random.uniform(0.6, 1.5))
                        for i in range(len(cand_ids))
                    ]
                    c_alloc = _distribute_int(cand_pool, c_weights)
                    for cid, c_val in zip(cand_ids, c_alloc):
                        if c_val > 0:
                            cv_inserts.append({
                                "id": str(uuid.uuid4()),
                                "submission_id": sub_id,
                                "party_id": p_obj.id,
                                "candidate_id": cid,
                                "jumlah_suara": c_val,
                            })

    if sub_inserts:
        for i in range(0, len(sub_inserts), 1000):
            db.session.execute(TpsBallotSubmission.__table__.insert(), sub_inserts[i : i + 1000])
    if pv_inserts:
        for i in range(0, len(pv_inserts), 1500):
            db.session.execute(TpsPartyVote.__table__.insert(), pv_inserts[i : i + 1500])
    if cv_inserts:
        for i in range(0, len(cv_inserts), 1500):
            db.session.execute(TpsCandidateVote.__table__.insert(), cv_inserts[i : i + 1500])

    db.session.commit()

    total_submitted_after = len(submitted_dpr_tps) + len(selected_tps)
    percent = round((total_submitted_after / total_tps) * 100, 1) if total_tps > 0 else 100.0
    return {
        "processedTps": len(selected_tps),
        "totalSubmittedTps": total_submitted_after,
        "totalTps": total_tps,
        "percent": min(100.0, percent),
        "done": total_submitted_after >= total_tps,
        "recentLocations": recent_locs,
    }


def reset_dummy_simulation_votes(event_id: str) -> dict:
    """Mereset seluruh perolehan suara pada periode DATA DUMMY kembali ke 0 (tanpa menghapus partai, logo, caleg, atau TPS)."""
    ev = db.session.get(ElectionEvent, event_id)
    if not ev:
        raise ValueError("Periode pemilu tidak ditemukan.")
    if ev.jenis != "DUMMY":
        raise ValueError("Reset simulasi hanya berlaku untuk periode DATA DUMMY.")

    sub_q = db.session.query(TpsBallotSubmission.id).filter(TpsBallotSubmission.event_id == event_id)
    TpsCandidateVote.query.filter(TpsCandidateVote.submission_id.in_(sub_q)).delete(synchronize_session=False)
    TpsPartyVote.query.filter(TpsPartyVote.submission_id.in_(sub_q)).delete(synchronize_session=False)
    TpsEvidencePhoto.query.filter(TpsEvidencePhoto.submission_id.in_(sub_q)).delete(synchronize_session=False)
    deleted_subs = TpsBallotSubmission.query.filter(
        TpsBallotSubmission.event_id == event_id
    ).delete(synchronize_session=False)
    db.session.commit()

    total_tps = TpsLocation.query.filter_by(event_id=event_id, is_active=True).count()
    return {
        "eventId": event_id,
        "deletedSubmissions": int(deleted_subs or 0),
        "totalTps": total_tps,
        "submittedTps": 0,
        "percent": 0.0,
        "done": False,
    }
