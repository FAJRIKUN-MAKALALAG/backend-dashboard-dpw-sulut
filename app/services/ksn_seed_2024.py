"""Seed idempoten Master Pemilu Legislatif 2024 Sulawesi Utara (PKPU 6/2023 & Hasil Resmi KPU 2024)."""
import json
import os
import uuid

from app.extensions import db
from app.models_ksn import (
    ElectionCandidate,
    ElectionDapil,
    ElectionDapilArea,
    ElectionEvent,
    ElectionParty,
    TpsLocation,
)

NATIONAL_PARTIES_2024 = [
    (1, "Partai Kebangkitan Bangsa", "PKB", "#059669", False),
    (2, "Partai Gerakan Indonesia Raya", "Gerindra", "#B91C1C", False),
    (3, "Partai Demokrasi Indonesia Perjuangan", "PDIP", "#DC2626", False),
    (4, "Partai Golongan Karya", "Golkar", "#EAB308", False),
    (5, "Partai NasDem", "NasDem", "#1A3282", True),
    (6, "Partai Buruh", "Buruh", "#EA580C", False),
    (7, "Partai Gelombang Rakyat Indonesia", "Gelora", "#0284C7", False),
    (8, "Partai Keadilan Sejahtera", "PKS", "#F97316", False),
    (9, "Partai Kebangkitan Nusantara", "PKN", "#E11D48", False),
    (10, "Partai Hati Nurani Rakyat", "Hanura", "#C2410C", False),
    (11, "Partai Garda Perubahan Indonesia", "Garuda", "#1D4ED8", False),
    (12, "Partai Amanat Nasional", "PAN", "#2563EB", False),
    (13, "Partai Bulan Bintang", "PBB", "#15803D", False),
    (14, "Partai Demokrat", "Demokrat", "#1E40AF", False),
    (15, "Partai Solidaritas Indonesia", "PSI", "#E11D48", False),
    (16, "Partai Persatuan Indonesia", "Perindo", "#1D4ED8", False),
    (17, "Partai Persatuan Pembangunan", "PPP", "#166534", False),
    (24, "Partai Ummat", "Ummat", "#1E293B", False),
]

SULUT_PROV_DAPILS_2024 = [
    ("Sulawesi Utara 1", 8, [("Kota Manado", "ALL")]),
    ("Sulawesi Utara 2", 8, [("Kabupaten Minahasa Utara", "ALL"), ("Kota Bitung", "ALL")]),
    (
        "Sulawesi Utara 3",
        5,
        [
            ("Kabupaten Kepulauan Sangihe", "ALL"),
            ("Kabupaten Kepulauan Talaud", "ALL"),
            ("Kabupaten Kepulauan Siau Tagulandang Biaro", "ALL"),
        ],
    ),
    (
        "Sulawesi Utara 4",
        10,
        [
            ("Kabupaten Bolaang Mongondow", "ALL"),
            ("Kabupaten Bolaang Mongondow Utara", "ALL"),
            ("Kabupaten Bolaang Mongondow Timur", "ALL"),
            ("Kabupaten Bolaang Mongondow Selatan", "ALL"),
            ("Kota Kotamobagu", "ALL"),
        ],
    ),
    ("Sulawesi Utara 5", 6, [("Kabupaten Minahasa Selatan", "ALL"), ("Kabupaten Minahasa Tenggara", "ALL")]),
    ("Sulawesi Utara 6", 8, [("Kabupaten Minahasa", "ALL"), ("Kota Tomohon", "ALL")]),
]

# 60 Dapil DPRD Kabupaten/Kota se-Sulawesi Utara (PKPU No. 6 Tahun 2023)
SULUT_KABKOTA_DAPILS_2024 = [
    # Kota Manado (5 Dapil, 40 Kursi)
    ("Kota Manado", "Kota Manado 1", 8, ["Wenang", "Wanea"]),
    ("Kota Manado", "Kota Manado 2", 7, ["Sario", "Malalayang"]),
    ("Kota Manado", "Kota Manado 3", 8, ["Bunaken", "Tuminting", "Bunaken Kepulauan"]),
    ("Kota Manado", "Kota Manado 4", 10, ["Singkil", "Mapanget"]),
    ("Kota Manado", "Kota Manado 5", 7, ["Tikala", "Paal Dua"]),
    # Kota Bitung (4 Dapil, 30 Kursi)
    ("Kota Bitung", "Kota Bitung 1", 5, ["Maesa"]),
    ("Kota Bitung", "Kota Bitung 2", 10, ["Madidir", "Girian"]),
    ("Kota Bitung", "Kota Bitung 3", 8, ["Ranowulu", "Matuari"]),
    ("Kota Bitung", "Kota Bitung 4", 7, ["Lembeh Selatan", "Aertembaga", "Lembeh Utara"]),
    # Kota Tomohon (4 Dapil, 25 Kursi)
    ("Kota Tomohon", "Kota Tomohon 1", 8, ["Tomohon Tengah", "Tomohon Timur"]),
    ("Kota Tomohon", "Kota Tomohon 2", 6, ["Tomohon Selatan"]),
    ("Kota Tomohon", "Kota Tomohon 3", 4, ["Tomohon Barat"]),
    ("Kota Tomohon", "Kota Tomohon 4", 7, ["Tomohon Utara"]),
    # Kota Kotamobagu (4 Dapil, 25 Kursi)
    ("Kota Kotamobagu", "Kota Kotamobagu 1", 4, ["Kotamobagu Utara"]),
    ("Kota Kotamobagu", "Kota Kotamobagu 2", 6, ["Kotamobagu Timur"]),
    ("Kota Kotamobagu", "Kota Kotamobagu 3", 7, ["Kotamobagu Selatan"]),
    ("Kota Kotamobagu", "Kota Kotamobagu 4", 8, ["Kotamobagu Barat"]),
    # Kabupaten Minahasa (6 Dapil, 35 Kursi)
    ("Kabupaten Minahasa", "Minahasa 1", 7, ["Tondano Barat", "Tondano Timur", "Tondano Utara", "Tondano Selatan"]),
    ("Kabupaten Minahasa", "Minahasa 2", 7, ["Eris", "Kombi", "Lembean Timur", "Kakas", "Remboken", "Kakas Barat"]),
    ("Kabupaten Minahasa", "Minahasa 3", 5, ["Langowan Timur", "Langowan Barat", "Langowan Selatan", "Langowan Utara"]),
    ("Kabupaten Minahasa", "Minahasa 4", 6, ["Tompaso", "Sonder", "Kawangkoan", "Kawangkoan Utara", "Kawangkoan Barat", "Tompaso Barat"]),
    ("Kabupaten Minahasa", "Minahasa 5", 5, ["Tombariri", "Mandolang", "Tombariri Timur"]),
    ("Kabupaten Minahasa", "Minahasa 6", 5, ["Pineleng", "Tombulu"]),
    # Kabupaten Minahasa Utara (4 Dapil, 30 Kursi)
    ("Kabupaten Minahasa Utara", "Minahasa Utara 1", 8, ["Airmadidi", "Kalawat"]),
    ("Kabupaten Minahasa Utara", "Minahasa Utara 2", 8, ["Dimembe", "Talawaan", "Likupang Selatan"]),
    ("Kabupaten Minahasa Utara", "Minahasa Utara 3", 8, ["Wori", "Likupang Barat", "Likupang Timur"]),
    ("Kabupaten Minahasa Utara", "Minahasa Utara 4", 6, ["Kauditan", "Kema"]),
    # Kabupaten Minahasa Selatan (5 Dapil, 30 Kursi)
    ("Kabupaten Minahasa Selatan", "Minahasa Selatan 1", 7, ["Amurang", "Amurang Barat", "Amurang Timur"]),
    ("Kabupaten Minahasa Selatan", "Minahasa Selatan 2", 7, ["Tareran", "Tumpaan", "Tatapaan", "Suluun Tareran"]),
    ("Kabupaten Minahasa Selatan", "Minahasa Selatan 3", 5, ["Modoinding", "Tompaso Baru", "Maesaan"]),
    ("Kabupaten Minahasa Selatan", "Minahasa Selatan 4", 6, ["Motoling", "Motoling Timur", "Motoling Barat", "Ranoyapo", "Kumelembuai"]),
    ("Kabupaten Minahasa Selatan", "Minahasa Selatan 5", 5, ["Tenga", "Sinonsayang"]),
    # Kabupaten Minahasa Tenggara (4 Dapil, 25 Kursi)
    ("Kabupaten Minahasa Tenggara", "Minahasa Tenggara 1", 8, ["Ratahan", "Pusomaen", "Pasan", "Ratahan Timur"]),
    ("Kabupaten Minahasa Tenggara", "Minahasa Tenggara 2", 7, ["Belang", "Ratatotok"]),
    ("Kabupaten Minahasa Tenggara", "Minahasa Tenggara 3", 6, ["Tombatu", "Tombatu Timur", "Tombatu Utara"]),
    ("Kabupaten Minahasa Tenggara", "Minahasa Tenggara 4", 4, ["Touluaan", "Touluaan Selatan", "Silian Raya"]),
    # Kabupaten Bolaang Mongondow (6 Dapil, 30 Kursi)
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 1", 6, ["Lolak", "Sangtombolang"]),
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 2", 5, ["Bolaang", "Bolaang Timur", "Poigar"]),
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 3", 4, ["Passi Barat", "Passi Timur", "Bilalang"]),
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 4", 3, ["Lolayan"]),
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 5", 7, ["Dumoga", "Dumoga Timur", "Dumoga Tenggara"]),
    ("Kabupaten Bolaang Mongondow", "Bolaang Mongondow 6", 5, ["Dumoga Barat", "Dumoga Utara", "Dumoga Tengah"]),
    # Kabupaten Bolaang Mongondow Utara (3 Dapil, 20 Kursi)
    ("Kabupaten Bolaang Mongondow Utara", "Bolaang Mongondow Utara 1", 6, ["Kaidipang", "Pinogaluman"]),
    ("Kabupaten Bolaang Mongondow Utara", "Bolaang Mongondow Utara 2", 8, ["Bolangitang Barat", "Bolangitang Timur"]),
    ("Kabupaten Bolaang Mongondow Utara", "Bolaang Mongondow Utara 3", 6, ["Bintauna", "Sangkub"]),
    # Kabupaten Bolaang Mongondow Timur (3 Dapil, 20 Kursi)
    ("Kabupaten Bolaang Mongondow Timur", "Bolaang Mongondow Timur 1", 7, ["Tutuyan", "Kotabunan"]),
    ("Kabupaten Bolaang Mongondow Timur", "Bolaang Mongondow Timur 2", 4, ["Nuangan", "Motongkad"]),
    ("Kabupaten Bolaang Mongondow Timur", "Bolaang Mongondow Timur 3", 9, ["Modayag", "Modayag Barat", "Mooat"]),
    # Kabupaten Bolaang Mongondow Selatan (3 Dapil, 20 Kursi)
    ("Kabupaten Bolaang Mongondow Selatan", "Bolaang Mongondow Selatan 1", 7, ["Bolaang Uki", "Helumo"]),
    ("Kabupaten Bolaang Mongondow Selatan", "Bolaang Mongondow Selatan 2", 7, ["Pinolosian", "Pinolosian Tengah", "Pinolosian Timur"]),
    ("Kabupaten Bolaang Mongondow Selatan", "Bolaang Mongondow Selatan 3", 6, ["Posigadan", "Tomini"]),
    # Kabupaten Kepulauan Sangihe (3 Dapil, 25 Kursi)
    ("Kabupaten Kepulauan Sangihe", "Kepulauan Sangihe 1", 9, ["Tahuna", "Tahuna Barat", "Tahuna Timur", "Manganitu"]),
    ("Kabupaten Kepulauan Sangihe", "Kepulauan Sangihe 2", 7, ["Tabukan Utara", "Tabukan Tengah", "Nusa Tabukan", "Kendahe", "Kepulauan Marore"]),
    ("Kabupaten Kepulauan Sangihe", "Kepulauan Sangihe 3", 9, ["Tamako", "Manganitu Selatan", "Tatoareng", "Tabukan Selatan", "Tabukan Selatan Tengah", "Tabukan Selatan Tenggara"]),
    # Kabupaten Kepulauan Talaud (3 Dapil, 25 Kursi)
    ("Kabupaten Kepulauan Talaud", "Kepulauan Talaud 1", 10, ["Beo", "Beo Utara", "Beo Selatan", "Melonguane", "Melonguane Timur", "Pulutan", "Rainis"]),
    ("Kabupaten Kepulauan Talaud", "Kepulauan Talaud 2", 7, ["Essang", "Essang Selatan", "Gemeh", "Nanusa", "Miangas", "Tampan' Amma"]),
    ("Kabupaten Kepulauan Talaud", "Kepulauan Talaud 3", 8, ["Salibabu", "Lirung", "Kalongan", "Kabaruan", "Damau", "Moronge"]),
    # Kabupaten Sitaro (3 Dapil, 20 Kursi)
    ("Kabupaten Kepulauan Siau Tagulandang Biaro", "Kepulauan Sitaro 1", 6, ["Siau Barat", "Siau Barat Selatan", "Siau Barat Utara", "Siau Tengah"]),
    ("Kabupaten Kepulauan Siau Tagulandang Biaro", "Kepulauan Sitaro 2", 7, ["Siau Timur", "Siau Timur Selatan"]),
    ("Kabupaten Kepulauan Siau Tagulandang Biaro", "Kepulauan Sitaro 3", 7, ["Tagulandang", "Tagulandang Selatan", "Tagulandang Utara", "Biaro"]),
]

# DCT NasDem DPR RI 2024 + Caleg Terpilih DPR RI Dapil Sulawesi Utara
DPR_RI_CANDIDATES_2024 = [
    # NasDem (6 caleg DCT)
    ("NasDem", 1, "Ir. Hj. Tatong Bara", "P"),
    ("NasDem", 2, "Dr. G. S. Vicky Lumentut, S.H., M.Si.", "L"),
    ("NasDem", 3, "Maximiliaan Jonas Lomban", "L"),
    ("NasDem", 4, "Dr. H. Hamim Pou, S.Sos., M.H.", "L"),
    ("NasDem", 5, "Felly Estelita Runtuwene, S.E.", "P"),
    ("NasDem", 6, "Andreas Makarame Andaria", "L"),
    # Terpilih partai lain DPR RI 2024
    ("PDIP", 1, "Rio A.J. Dondokambey, B.Sc.", "L"),
    ("PDIP", 2, "Dra. Yasti Soepredjo Mokoagow", "P"),
    ("Demokrat", 1, "Hillary Brigitta Lasut, S.H.", "P"),
    ("Golkar", 1, "Christiany Eugenia Paruntu", "P"),
    ("Gerindra", 1, "dr. Christovel Liempepas", "L"),
]

# 45 Caleg Terpilih DPRD Provinsi Sulut 2024 per Dapil
DPRD_PROV_ELECTED_2024 = {
    "Sulawesi Utara 1": [
        ("PDIP", 1, "Irene Golda Pinontoan", "P"),
        ("PDIP", 2, "Dr. Ir. Royke Octavian Roring, M.Si.", "L"),
        ("PDIP", 3, "Jeane Laluyan", "P"),
        ("Demokrat", 1, "Royke Reynald Anter", "L"),
        ("Golkar", 1, "Yongki Limen", "L"),
        ("PKS", 1, "H. Amir Liputo, S.H.", "L"),
        ("Gerindra", 1, "Louis Carl Schramm, S.H., M.H.", "L"),
        ("NasDem", 1, "Dr. Julyeta Paulina Amelia Runtuwene", "P"),
    ],
    "Sulawesi Utara 2": [
        ("PDIP", 1, "Eugenie Nonarine Mantiri", "P"),
        ("PDIP", 2, "Berty Kapojos", "L"),
        ("PDIP", 3, "Ruslan Abdul Gani", "L"),
        ("Golkar", 1, "Priscilla Cindy Wurangian", "P"),
        ("Gerindra", 1, "Julitje Margareta Maringka", "P"),
        ("PSI", 1, "Melky Jakhin Pangemanan", "L"),
        ("NasDem", 1, "Nick Adicipta Lomban", "L"),
        ("Demokrat", 1, "Henry Walukow", "L"),
    ],
    "Sulawesi Utara 3": [
        ("PDIP", 1, "dr. Fransiscus Andi Silangen, Sp.B-KBD", "L"),
        ("PDIP", 2, "Dr. Toni Supit, S.E., M.M.", "L"),
        ("Demokrat", 1, "Ronald Sampel", "L"),
        ("Golkar", 1, "Vionita Kuera", "P"),
        ("Perindo", 1, "Normans Luntungan", "L"),
    ],
    "Sulawesi Utara 4": [
        ("PDIP", 1, "Rocky Wowor", "L"),
        ("PDIP", 2, "Feramitha Mokodompit", "P"),
        ("PDIP", 3, "Harry Porung", "L"),
        ("PDIP", 4, "Muslimah Mongilong", "P"),
        ("NasDem", 1, "Seska Budiman", "P"),
        ("NasDem", 2, "Haslindah Rotinsulu", "P"),
        ("PKB", 1, "Yusra Alhabsyi", "L"),
        ("Golkar", 1, "I Ketut Sukadi", "L"),
        ("Demokrat", 1, "Angelina Wenas", "P"),
        ("Gerindra", 1, "Dhea Lumenta", "P"),
    ],
    "Sulawesi Utara 5": [
        ("PDIP", 1, "Eldo Wongkar", "L"),
        ("PDIP", 2, "Remly Kandoli", "L"),
        ("PDIP", 3, "Prycilia Rondo", "P"),
        ("Golkar", 1, "Michaela Elsiana Paruntu", "P"),
        ("Demokrat", 1, "Billy Lombok", "L"),
        ("NasDem", 1, "Stella Marlina Runtuwene", "P"),
    ],
    "Sulawesi Utara 6": [
        ("PDIP", 1, "Robby Dondokambey", "L"),
        ("PDIP", 2, "Vonny Paat", "P"),
        ("PDIP", 3, "Rhesa Waworuntu", "L"),
        ("PDIP", 4, "Pierre Makisanti", "L"),
        ("Golkar", 1, "Inggried Sondakh", "P"),
        ("Gerindra", 1, "Gracia Oroh", "P"),
        ("NasDem", 1, "Braein Waworuntu", "L"),
        ("Demokrat", 1, "Frangky Mamesah", "L"),
    ],
}

OFFICIAL_PILEG_2024_BENCHMARK = {
    "eventTitle": "Pemilu Legislatif Tahun 2024 — Provinsi Sulawesi Utara",
    "totalTpsSulut2024": 8240,
    "totalDptSulut2024": 1969603,
    "dprRiSeats": [
        {"partai": "PDI Perjuangan", "singkatan": "PDIP", "suaraSah": 511270, "kursi": 2, "calegTerpilih": ["Rio A.J. Dondokambey, B.Sc. (194.209)", "Dra. Yasti Soepredjo Mokoagow (85.091)"]},
        {"partai": "Partai Demokrat", "singkatan": "Demokrat", "suaraSah": 327386, "kursi": 1, "calegTerpilih": ["Hillary Brigitta Lasut, S.H. (310.780)"]},
        {"partai": "Partai Golkar", "singkatan": "Golkar", "suaraSah": 203548, "kursi": 1, "calegTerpilih": ["Christiany Eugenia Paruntu (88.520)"]},
        {"partai": "Partai NasDem", "singkatan": "NasDem", "suaraSah": 174555, "kursi": 1, "calegTerpilih": ["Felly Estelita Runtuwene, S.E. (52.889)"]},
        {"partai": "Partai Gerindra", "singkatan": "Gerindra", "suaraSah": 116781, "kursi": 1, "calegTerpilih": ["dr. Christovel Liempepas (33.258)"]},
    ],
    "dprdProvSeats": [
        {"singkatan": "PDIP", "kursi": 19},
        {"singkatan": "Golkar", "kursi": 6},
        {"singkatan": "Demokrat", "kursi": 6},
        {"singkatan": "NasDem", "kursi": 6},
        {"singkatan": "Gerindra", "kursi": 4},
        {"singkatan": "PSI", "kursi": 1},
        {"singkatan": "PKS", "kursi": 1},
        {"singkatan": "PKB", "kursi": 1},
        {"singkatan": "Perindo", "kursi": 1},
    ],
}


def seed_default_sulut_structure(
    event_id: str,
    logo_by_nomor_urut: dict | None = None,
) -> dict:
    """Mengisi struktur default 18 Partai, 67 Dapil PKPU 6/2023, dan 8.240 TPS se-Sulut ke suatu event secara idempoten."""
    logo_map = logo_by_nomor_urut or {}

    # 1. Seed 18 Partai Nasional (dan salin logo yang sudah pernah diunggah bila ada)
    existing_parties = {p.nomor_urut: p for p in ElectionParty.query.filter_by(event_id=event_id).all()}
    party_by_short = {p.singkatan: p for p in existing_parties.values()}
    parties_added = 0
    for no_urut, nama, singkatan, warna, is_nasdem in NATIONAL_PARTIES_2024:
        copied_logo = logo_map.get(no_urut)
        if no_urut not in existing_parties:
            p = ElectionParty(
                id=str(uuid.uuid4()),
                event_id=event_id,
                nomor_urut=no_urut,
                nama_partai=nama,
                singkatan=singkatan,
                warna_hex=warna,
                logo_url=copied_logo or None,
                is_nasdem=is_nasdem,
                is_active=True,
            )
            db.session.add(p)
            existing_parties[no_urut] = p
            party_by_short[singkatan] = p
            parties_added += 1
        elif copied_logo and not existing_parties[no_urut].logo_url:
            existing_parties[no_urut].logo_url = copied_logo
    db.session.flush()

    # 2. Seed Dapil (1 DPR RI + 6 DPRD Prov + 60 DPRD Kab/Kota = 67 Dapil)
    existing_dapils = {
        (d.level, d.nama_dapil): d for d in ElectionDapil.query.filter_by(event_id=event_id).all()
    }
    dapils_added = 0

    def _ensure_dapil(level: str, nama: str, kursi: int, dpd_induk: str, urutan: int, areas: list):
        nonlocal dapils_added
        key = (level, nama)
        if key in existing_dapils:
            return existing_dapils[key]
        d = ElectionDapil(
            id=str(uuid.uuid4()),
            event_id=event_id,
            level=level,
            nama_dapil=nama,
            dpd_induk=dpd_induk,
            kuota_kursi=kursi,
            urutan=urutan,
        )
        db.session.add(d)
        db.session.flush()
        for a_dpd, a_dpc in areas:
            db.session.add(ElectionDapilArea(id=str(uuid.uuid4()), dapil_id=d.id, dpd=a_dpd, dpc=a_dpc))
        existing_dapils[key] = d
        dapils_added += 1
        return d

    dapil_dpr_ri = _ensure_dapil("DPR_RI", "Sulawesi Utara", 6, "ALL", 1, [("ALL", "ALL")])

    prov_dapil_objs = {}
    for idx, (nama, kursi, areas) in enumerate(SULUT_PROV_DAPILS_2024, start=1):
        prov_dapil_objs[nama] = _ensure_dapil("DPRD_PROV", nama, kursi, "Sulawesi Utara", idx, areas)

    for idx, (dpd_induk, nama, kursi, dpc_list) in enumerate(SULUT_KABKOTA_DAPILS_2024, start=1):
        areas = [(dpd_induk, dpc_name) for dpc_name in dpc_list]
        _ensure_dapil("DPRD_KABKOTA", nama, kursi, dpd_induk, idx, areas)

    db.session.flush()

    # 3. Seed 8.240 TPS di seluruh 15 Kab/Kota, 171 Kec, 1.839 Desa/Kelurahan
    regions_json_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "data", "sulut_regions_2024.json")
    )
    tps_added = 0
    if os.path.isfile(regions_json_path):
        with open(regions_json_path, "r", encoding="utf-8") as fh:
            regions_data = json.load(fh)

        existing_tps_keys = set(
            db.session.query(
                TpsLocation.dpd,
                TpsLocation.dpc,
                TpsLocation.dprt,
                TpsLocation.nomor_tps,
            )
            .filter_by(event_id=event_id)
            .all()
        )

        new_tps_objects = []
        for reg in regions_data:
            dpd_name = reg["dpd"]
            target_tps = int(reg.get("targetTps") or 0)
            target_dpt = int(reg.get("targetDpt") or 0)

            flat_villages = []
            for sd in reg.get("subdistricts", []):
                dpc_name = sd["dpc"]
                for vil_name in sd.get("villages", []):
                    flat_villages.append((dpc_name, vil_name))

            v_count = len(flat_villages)
            if v_count == 0 or target_tps <= 0:
                continue

            base_tps = max(1, target_tps // v_count)
            rem_tps = max(0, target_tps - base_tps * v_count)
            avg_dpt = max(150, round(target_dpt / target_tps)) if target_dpt > 0 else 250

            for idx_v, (dpc_name, vil_name) in enumerate(flat_villages):
                tps_for_vil = base_tps + (1 if idx_v < rem_tps else 0)
                for no_idx in range(1, tps_for_vil + 1):
                    no_str = str(no_idx).zfill(3)
                    key = (dpd_name, dpc_name, vil_name, no_str)
                    if key in existing_tps_keys:
                        continue
                    existing_tps_keys.add(key)
                    new_tps_objects.append(
                        TpsLocation(
                            id=str(uuid.uuid4()),
                            event_id=event_id,
                            dpd=dpd_name,
                            dpc=dpc_name,
                            dprt=vil_name,
                            nomor_tps=no_str,
                            jenis_tps="REGULER",
                            jumlah_dpt=avg_dpt,
                            alamat=f"{vil_name}, Kec. {dpc_name}",
                            is_active=True,
                        )
                    )
                    tps_added += 1

        if new_tps_objects:
            chunk_size = 1000
            for start in range(0, len(new_tps_objects), chunk_size):
                db.session.bulk_save_objects(new_tps_objects[start : start + chunk_size])

    db.session.flush()
    return {
        "partiesAdded": parties_added,
        "dapilsAdded": dapils_added,
        "tpsAdded": tps_added,
        "partyByShort": party_by_short,
        "dapilDprRi": dapil_dpr_ri,
        "provDapilObjs": prov_dapil_objs,
    }


def seed_pemilu_2024_sulut(actor_name: str = "System") -> dict:
    """Mengisi template resmi Pemilu Legislatif 2024 Sulut secara idempoten (aman dipanggil berulang)."""
    ev = ElectionEvent.query.filter_by(tahun=2024, jenis="PILEG").first()
    created_event = False
    if not ev:
        ev = ElectionEvent(
            id=str(uuid.uuid4()),
            nama="Pemilu Legislatif 2024",
            tahun=2024,
            jenis="PILEG",
            is_active=True,
            catatan="Template resmi PKPU 6/2023 & Hasil Penetapan KPU RI/Sulut Pemilu 2024 (1 DPR RI, 6 DPRD Prov, 60 DPRD Kab/Kota, 18 Partai Nasional).",
            created_by=actor_name,
        )
        db.session.add(ev)
        db.session.flush()
        created_event = True

    base = seed_default_sulut_structure(ev.id)
    party_by_short = base["partyByShort"]
    dapil_dpr_ri = base["dapilDprRi"]
    prov_dapil_objs = base["provDapilObjs"]

    # Seed Caleg DPR RI & 45 Caleg Terpilih DPRD Provinsi 2024
    cands_added = 0

    def _ensure_candidate(dapil_id: str, party_short: str, no_urut: int, nama: str, gender: str):
        nonlocal cands_added
        party = party_by_short.get(party_short)
        if not party:
            return
        exists = ElectionCandidate.query.filter_by(
            event_id=ev.id, dapil_id=dapil_id, party_id=party.id, nomor_urut=no_urut
        ).first()
        if exists:
            return
        db.session.add(
            ElectionCandidate(
                id=str(uuid.uuid4()),
                event_id=ev.id,
                dapil_id=dapil_id,
                party_id=party.id,
                nomor_urut=no_urut,
                nama_caleg=nama,
                jenis_kelamin=gender,
                is_active=True,
            )
        )
        cands_added += 1

    for party_short, no_urut, nama, gender in DPR_RI_CANDIDATES_2024:
        _ensure_candidate(dapil_dpr_ri.id, party_short, no_urut, nama, gender)

    for dapil_name, cand_list in DPRD_PROV_ELECTED_2024.items():
        d_obj = prov_dapil_objs.get(dapil_name)
        if not d_obj:
            continue
        for party_short, no_urut, nama, gender in cand_list:
            _ensure_candidate(d_obj.id, party_short, no_urut, nama, gender)

    db.session.commit()
    total_tps = TpsLocation.query.filter_by(event_id=ev.id, is_active=True).count()
    return {
        "eventId": ev.id,
        "eventName": ev.nama,
        "createdEvent": created_event,
        "partiesAdded": base["partiesAdded"],
        "dapilsAdded": base["dapilsAdded"],
        "candidatesAdded": cands_added,
        "tpsAdded": base["tpsAdded"],
        "totalTps": total_tps,
    }
