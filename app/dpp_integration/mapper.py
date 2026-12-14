"""Pemetaan (mapping) data kader sistem DPW ke format formulir createKTA Digital NasDem DPP."""
from difflib import SequenceMatcher
import re
from datetime import date, datetime
from typing import Dict, Iterable, Optional, Tuple

AGAMA_MAP = {
    "islam": "islam",
    "kristen": "kristen",
    "kristen protestan": "kristen",
    "protestan": "kristen",
    "katolik": "katholik",
    "katholik": "katholik",
    "hindu": "hindu",
    "buddha": "budha",
    "budha": "budha",
    "khonghucu": "kong hu cu",
    "konghucu": "kong hu cu",
    "kong hu cu": "kong hu cu",
    "aliran kepercayaan": "aliran kepercayaan",
}

STATUS_KAWIN_MAP = {
    "belum kawin": "B",
    "belum": "B",
    "b": "B",
    "kawin": "S",
    "sudah kawin": "S",
    "s": "S",
    "cerai hidup": "P",
    "cerai mati": "P",
    "pernah kawin": "P",
    "p": "P",
}

PENDIDIKAN_MAP = {
    "lain-lain": "0",
    "tidak/belum sekolah": "1",
    "sd": "2",
    "smp": "3",
    "sma": "4",
    "smu": "4",
    "slta": "4",
    "smk": "5",
    "d1": "6",
    "diploma i": "6",
    "d2": "7",
    "diploma ii": "7",
    "d3": "8",
    "diploma iii": "8",
    "d4": "9",
    "diploma iv": "9",
    "s1": "10",
    "sarjana": "10",
    "s2": "11",
    "pasca sarjana": "11",
    "s3": "12",
    "doktoral": "12",
}

JOB_MAP = {
    "belum/tidak bekerja": "Belum/Tidak Bekerja",
    "belum / tidak bekerja": "Belum/Tidak Bekerja",
    "tidak bekerja": "Belum/Tidak Bekerja",
    "karyawan swasta": "SWASTA",
    "swasta": "SWASTA",
    "wiraswasta": "Wiraswasta",
    "wirausaha": "Wiraswasta",
    "pengusaha": "PENGUSAHA",
    "pegawai negeri sipil": "PNS",
    "pegawai negeri sipil (pns)": "PNS",
    "pns": "PNS",
    "asn": "PNS",
    "tni": "TNI",
    "polri": "POLRI",
    "kepolisian ri": "POLRI",
    "petani": "PETANI",
    "petani/pekebun": "Petani / Pekebun",
    "petani / pekebun": "Petani / Pekebun",
    "pekebun": "Petani / Pekebun",
    "peternak": "Peternak",
    "nelayan": "NELAYAN",
    "nelayan/perikanan": "Nelayan / Perikanan",
    "nelayan / perikanan": "Nelayan / Perikanan",
    "mengurus rumah tangga": "RT",
    "ibu rumah tangga": "RT",
    "irt": "RT",
    "rt": "RT",
    "pelajar/mahasiswa": "PELAJAR",
    "pelajar / mahasiswa": "PELAJAR",
    "pelajar": "PELAJAR",
    "mahasiswa": "PELAJAR",
    "pensiunan": "Pensiunan",
    "pedagang": "Pedagang",
    "perdagangan": "Perdagangan",
    "industri": "Industri",
    "konstruksi": "Konstruksi",
    "transportasi": "Transportasi",
    "karyawan bumn": "Karyawan BUMN",
    "pegawai bumn": "Karyawan BUMN",
    "pegawai bumn / bumd": "Karyawan BUMN",
    "karyawan bumd": "Karyawan BUMD",
    "karyawan honorer": "Karyawan Honorer",
    "honorer": "Karyawan Honorer",
    "buruh harian lepas": "Buruh Harian Lepas",
    "buruh tani": "Buruh Tani / Perkebunan",
    "buruh tani/perkebunan": "Buruh Tani / Perkebunan",
    "buruh tani / perkebunan": "Buruh Tani / Perkebunan",
    "buruh nelayan": "Buruh Nelayan / Perikanan",
    "buruh nelayan/perikanan": "Buruh Nelayan / Perikanan",
    "buruh nelayan / perikanan": "Buruh Nelayan / Perikanan",
    "buruh peternakan": "Buruh Peternakan",
    "pembantu rumah tangga": "Pembantu Rumah Tangga",
    "tukang cukur": "Tukang Cukur",
    "tukang listrik": "Tukang Listrik",
    "tukang batu": "Tukang Batu",
    "tukang kayu": "Tukang Kayu",
    "tukang sol sepatu": "Tukang Sol Sepatu",
    "tukang las / pandai besi": "Tukang Las / Pandai Besi",
    "tukang las/pandai besi": "Tukang Las / Pandai Besi",
    "tukang jahit": "Tukang Jahit",
    "penata rambut": "Penata Rambut",
    "penata rias": "Penata Rias",
    "penata busana": "Penata Busana",
    "mekanik": "Mekanik",
    "tukang gigi": "Tukang Gigi",
    "seniman": "Seniman",
    "tabib": "Tabib",
    "paraji": "Paraji",
    "perancang busana": "Perancang Busana",
    "penterjemah": "Penterjemah",
    "penerjemah": "Penterjemah",
    "imam masjid": "Imam Masjid",
    "pendeta": "Pendeta",
    "pastor": "Pastur",
    "pastur": "Pastur",
    "wartawan": "Wartawan",
    "ustadz/mubaligh": "Ustadz / Mubaligh",
    "ustadz / mubaligh": "Ustadz / Mubaligh",
    "juru masak": "Juru Masak",
    "promotor acara": "Promotor Acara",
    "anggota dpr-ri": "Anggota DPR-RI",
    "anggota dpd": "Anggota DPD",
    "anggota bpk": "Anggota BPK",
    "anggota mahkamah konstitusi": "Anggota Mahkamah Konstitusi",
    "anggota kabinet / kementerian": "Anggota Kabinet / Kementerian",
    "duta besar": "Duta Besar",
    "gubernur": "Gubernur",
    "wakil gubernur": "Wakil Gubernur",
    "bupati": "Bupati",
    "wakil bupati": "Wakil Bupati",
    "walikota": "Walikota",
    "wakil walikota": "Wakil Walikota",
    "anggota dprd propinsi": "Anggota DPRD Propinsi",
    "anggota dprd provinsi": "Anggota DPRD Propinsi",
    "anggota dprd kabupaten / kota": "Anggota DPRD Kabupaten / Kota",
    "anggota dprd kabupaten/kota": "Anggota DPRD Kabupaten / Kota",
    "dosen": "Dosen",
    "guru": "Guru",
    "guru / dosen": "Guru",
    "pilot": "Pilot",
    "pengacara": "Pengacara",
    "notaris": "Notaris",
    "arsitek": "Arsitek",
    "akuntan": "Akuntan",
    "konsultan": "Konsultan",
    "dokter": "Dokter",
    "bidan": "Bidan",
    "perawat": "Perawat",
    "tenaga kesehatan": "Perawat",
    "apoteker": "Apoteker",
    "psikiater / psikolog": "Psikiater / Psikolog",
    "psikolog": "Psikiater / Psikolog",
    "penyiar televisi": "Penyiar Televisi",
    "penyiar radio": "Penyiar Radio",
    "pelaut": "Pelaut",
    "peneliti": "Peneliti",
    "sopir": "Sopir",
    "sopir / transportasi": "Sopir",
    "pialang": "Pialang",
    "paranoid": "Paranoid",
    "perangkat desa": "Perangkat Desa",
    "kepala desa": "Kepala Desa",
    "biarawati": "Biarawati",
    "lain-lain": "LAIN-LAIN",
    "lainnya": "LAIN-LAIN",
}

ROMAN_AND_NUM_TO_WORD = [
    (r"\bVIII\b", "DELAPAN"),
    (r"\bVII\b", "TUJUH"),
    (r"\bVI\b", "ENAM"),
    (r"\bIV\b", "EMPAT"),
    (r"\bIX\b", "SEMBILAN"),
    (r"\bIII\b", "TIGA"),
    (r"\bII\b", "DUA"),
    (r"\bI\b", "SATU"),
    (r"\bV\b", "LIMA"),
    (r"\bX\b", "SEPULUH"),
    (r"\b10\b", "SEPULUH"),
    (r"\b9\b", "SEMBILAN"),
    (r"\b8\b", "DELAPAN"),
    (r"\b7\b", "TUJUH"),
    (r"\b6\b", "ENAM"),
    (r"\b5\b", "LIMA"),
    (r"\b4\b", "EMPAT"),
    (r"\b3\b", "TIGA"),
    (r"\b2\b", "DUA"),
    (r"\b1\b", "SATU"),
]

_ADMIN_PREFIXES = (
    "DPRT ",
    "KABUPATEN ",
    "KAB ",
    "KOTA ",
    "KECAMATAN ",
    "KEC ",
    "KELURAHAN ",
    "KEL ",
    "DESA ",
    "DES ",
)

_ABBREV_RULES = [
    (r"\bKEP\b", "KEPULAUAN"),
    (r"\bSEL\b", "SELATAN"),
    (r"\bUT\b", "UTARA"),
    (r"\bTIM\b", "TIMUR"),
    (r"\bBAR\b", "BARAT"),
    (r"\bTENG\b", "TENGAH"),
    (r"\bTG\b", "TENGGARA"),
    (r"\bBOLMONG\b", "BOLAANG MONGONDOW"),
]

_QUALIFIER_TOKENS = frozenset({
    "BARAT", "TIMUR", "UTARA", "SELATAN", "TENGAH", "TENGGARA",
    "SATU", "DUA", "TIGA", "EMPAT", "LIMA", "ENAM", "TUJUH", "DELAPAN", "SEMBILAN", "SEPULUH",
    "ATAS", "BAWAH", "INDUK", "PANTAI", "RAYA", "JAYA", "BARU", "LAMA",
})


def normalize_wilayah_Token(name: str) -> str:
    """Normalisasi nama wilayah, singkatan administratif, dan angka Romawi/Arab ke bentuk kanonik."""
    s = re.sub(r"[^A-Z0-9\s]", " ", (name or "").upper()).strip()
    s = re.sub(r"\s+", " ", s)
    changed = True
    while changed and s:
        changed = False
        for prefix in _ADMIN_PREFIXES:
            if s.startswith(prefix):
                s = s[len(prefix):].strip()
                changed = True
                break
    for pat, repl in _ABBREV_RULES:
        s = re.sub(pat, repl, s)
    for pat, repl in ROMAN_AND_NUM_TO_WORD:
        s = re.sub(pat, repl, s)
    return re.sub(r"\s+", " ", s).strip()


def best_wilayah_match(
    target_name: str,
    candidates: Iterable[Dict[str, str]],
    *,
    id_key: str = "id_wilayah",
    name_key: str = "name",
) -> Tuple[str, str]:
    """Mencocokkan nama wilayah secara akurat (exact -> tanpa spasi -> kemiripan tertinggi tanpa konflik arah/nomor)."""
    cand_list = list(candidates or [])
    norm_target = normalize_wilayah_Token(target_name)
    if not norm_target or not cand_list:
        return "", ""

    target_compact = norm_target.replace(" ", "")
    target_tokens = norm_target.split()
    target_token_set = set(target_tokens)
    target_qualifiers = target_token_set & _QUALIFIER_TOKENS

    normalized_cands = []
    for item in cand_list:
        cid = str(item.get(id_key) or "").strip()
        cname = str(item.get(name_key) or "").strip()
        if not cid or not cname:
            continue
        cnorm = normalize_wilayah_Token(cname)
        normalized_cands.append((cid, cname, cnorm, cnorm.replace(" ", ""), cnorm.split()))

    # 1. Exact normalized match
    for cid, cname, cnorm, _, _ in normalized_cands:
        if cnorm == norm_target:
            return cid, cname

    # 2. Space-collapsed match (mis. RANOTANA WERU == RANOTANAWERU)
    for cid, cname, _, ccompact, _ in normalized_cands:
        if ccompact == target_compact:
            return cid, cname

    # 3. Exact token-set match (urutan kata berbeda, mis. KEPULAUAN BUNAKEN == BUNAKEN KEPULAUAN)
    for cid, cname, _, _, ctokens in normalized_cands:
        if set(ctokens) == target_token_set:
            return cid, cname

    # 4. Scored match terbaik (cegah Amurang Barat nyasar ke Amurang, atau Uwuran Satu ke Uwuran)
    best_cid = ""
    best_cname = ""
    best_score = 0.0
    for cid, cname, cnorm, ccompact, ctokens in normalized_cands:
        cand_qualifiers = set(ctokens) & _QUALIFIER_TOKENS
        # Jika salah satu punya penanda arah/nomor yang berbeda (mis. BARAT vs kosong/TIMUR, SATU vs DUA), lewati
        if target_qualifiers != cand_qualifiers:
            continue

        ratio = SequenceMatcher(None, norm_target, cnorm).ratio()
        compact_ratio = SequenceMatcher(None, target_compact, ccompact).ratio()
        overlap = len(target_token_set & set(ctokens)) / max(len(target_token_set | set(ctokens)), 1)
        score = max(ratio, compact_ratio) * 0.65 + overlap * 0.35

        if score > best_score:
            best_score = score
            best_cid = cid
            best_cname = cname

    if best_score >= 0.78:
        return best_cid, best_cname
    return "", ""


def map_gender(val: str) -> str:
    v = (val or "").strip().upper()
    if v.startswith("P") or "WANITA" in v or "PEREMPUAN" in v:
        return "P"
    return "L"


def map_agama(val: str) -> str:
    v = (val or "").strip().lower()
    return AGAMA_MAP.get(v, "kristen")


def map_status_kawin(val: str) -> str:
    v = (val or "").strip().lower()
    return STATUS_KAWIN_MAP.get(v, "B")


def map_pendidikan(val: str) -> str:
    v = (val or "").strip().lower()
    if v in ("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"):
        return v
    return PENDIDIKAN_MAP.get(v, "4")


def map_job(val: str) -> str:
    if not val or not str(val).strip():
        return "Wiraswasta"
    raw = re.sub(r"\s+", " ", str(val).strip())
    low = raw.lower()
    if low in JOB_MAP:
        return JOB_MAP[low]
    low_slash = re.sub(r"\s*/\s*", " / ", low)
    if low_slash in JOB_MAP:
        return JOB_MAP[low_slash]
    low_compact_slash = re.sub(r"\s*/\s*", "/", low)
    if low_compact_slash in JOB_MAP:
        return JOB_MAP[low_compact_slash]
    # Cocokkan substring/kata kunci agar profesi seperti 'Guru Honor' atau 'Petani Kelapa' tidak jatuh ke Wiraswasta
    for k, target in JOB_MAP.items():
        if k in low_slash or low_slash in k:
            return target
    return "LAIN-LAIN"


def format_birth_date(val, nik: str = "") -> str:
    """Format tanggal lahir ke format d-m-Y yang diminta DPP (misal: 30-03-2005)."""
    if val:
        if isinstance(val, (date, datetime)):
            return val.strftime("%d-%m-%Y")
        s = str(val).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            parts = s.split("-")
            return f"{parts[2]}-{parts[1]}-{parts[0]}"
        m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$", s)
        if m:
            return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}-{m.group(3)}"

    # Fallback cerdas ekstrak dari 16 digit NIK jika tanggal lahir kosong
    clean_nik = re.sub(r"\D", "", str(nik or ""))
    if len(clean_nik) == 16:
        try:
            dd = int(clean_nik[6:8])
            mm = int(clean_nik[8:10])
            yy = int(clean_nik[10:12])
            if dd > 40:
                dd -= 40
            year = 2000 + yy if yy <= 25 else 1900 + yy
            if 1 <= dd <= 31 and 1 <= mm <= 12:
                return f"{dd:02d}-{mm:02d}-{year}"
        except Exception:
            pass
    return "01-01-1990"


def parse_rt_rw(val: str, rt_override: str = None, rw_override: str = None) -> Tuple[str, str]:
    """Ekstrak nilai RT dan RW sesuai pilihan dropdown DPP ('0'..'999')."""
    if rt_override is not None and rw_override is not None:
        try:
            return str(max(0, int(rt_override))), str(max(0, int(rw_override)))
        except ValueError:
            pass
    s = str(val or "").strip()
    m = re.search(r"(\d{1,3})\s*[/|-]\s*(\d{1,3})", s)
    if m:
        rt = int(m.group(1))
        rw = int(m.group(2))
        return str(rt if rt > 0 else 1), str(rw if rw > 0 else 1)
    return "1", "1"


def generate_dpp_email(nik: str, custom_email: str = None) -> str:
    """Hasilkan email valid tanpa karakter '+' agar lolos validasi ketat portal DPP."""
    if custom_email and "@" in custom_email and "." in custom_email:
        clean = custom_email.strip().lower().replace("+", "")
        if not clean.endswith("@example.com") and len(clean) > 5:
            return clean
    clean_nik = re.sub(r"\D", "", str(nik or "")) or "kader"
    return f"ektasulut{clean_nik}@gmail.com"


def generate_dpp_password(nik: str, custom_password: str = None) -> str:
    """Password default kader baru di portal DPP (minimal 8 karakter): NasDem@{6digit}."""
    if custom_password and len(str(custom_password).strip()) >= 8:
        return str(custom_password).strip()
    clean_nik = re.sub(r"\D", "", str(nik or ""))
    suffix = clean_nik[-6:] if len(clean_nik) >= 6 else "2029"
    return f"NasDem@{suffix}"
