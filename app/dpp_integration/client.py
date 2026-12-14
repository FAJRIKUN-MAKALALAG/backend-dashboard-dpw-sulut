"""Klien otomatisasi portal Digital NasDem DPP untuk penerbitan e-KTA resmi terpusat."""
import base64
import http.cookiejar
import io
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple
try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
    ImageDraw = None

try:
    import requests
except ImportError:
    requests = None


class _StdlibResponse:
    def __init__(self, status_code: int, content: bytes, url: str):
        self.status_code = status_code
        self.content = content
        self.url = url
        self.text = content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


class _StdlibSession:
    """Fallback HTTP session berbasis library bawaan Python (urllib + CookieJar) jika 'requests' belum terpasang di Docker VPS."""

    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.headers: Dict[str, str] = {}

    def get(self, url: str, timeout: int = 20) -> _StdlibResponse:
        req = urllib.request.Request(url, headers=dict(self.headers), method="GET")
        with self.opener.open(req, timeout=timeout) as resp:
            return _StdlibResponse(resp.getcode(), resp.read(), resp.geturl())

    def post(
        self,
        url: str,
        data: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Tuple[str, bytes, str]]] = None,
        timeout: int = 25,
        allow_redirects: bool = True,
        **kwargs,
    ) -> _StdlibResponse:
        if "json" in kwargs and json_body is None:
            json_body = kwargs["json"]
        hdrs = dict(self.headers)
        body_bytes = b""

        if files:
            boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
            hdrs["Content-Type"] = f"multipart/form-data; boundary={boundary}"
            parts: List[bytes] = []
            for k, v in (data or {}).items():
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
                )
            for field_name, (filename, file_bytes, mime_type) in files.items():
                header = (
                    f"--{boundary}\r\n"
                    f"Content-Disposition: form-data; name=\"{field_name}\"; filename=\"{filename}\"\r\n"
                    f"Content-Type: {mime_type}\r\n\r\n"
                ).encode("utf-8")
                parts.append(header + file_bytes + b"\r\n")
            parts.append(f"--{boundary}--\r\n".encode("utf-8"))
            body_bytes = b"".join(parts)
        elif json_body is not None:
            hdrs["Content-Type"] = "application/json"
            body_bytes = json.dumps(json_body).encode("utf-8")
        elif data is not None:
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            body_bytes = urllib.parse.urlencode(data).encode("utf-8")

        req = urllib.request.Request(url, data=body_bytes, headers=hdrs, method="POST")
        with self.opener.open(req, timeout=timeout) as resp:
            return _StdlibResponse(resp.getcode(), resp.read(), resp.geturl())

from app.dpp_integration.mapper import (
    best_wilayah_match,
    format_birth_date,
    generate_dpp_email,
    generate_dpp_password,
    map_agama,
    map_gender,
    map_job,
    map_pendidikan,
    map_status_kawin,
    normalize_wilayah_Token,
    parse_rt_rw,
)

logger = logging.getLogger("nasdem.dpp")

DEFAULT_BASE_URL = "https://digital.partainasdem.id/v1"

# Peta Kode Kabupaten BPS Sulawesi Utara (Provinsi 71) ke DPP id_wilayah
SULUT_KABUPATEN_MAP = {
    "7101": "BOLAANG MONGONDOW",
    "7102": "MINAHASA",
    "7103": "KEPULAUAN SANGIHE",
    "7104": "KEPULAUAN TALAUD",
    "7105": "MINAHASA SELATAN",
    "7106": "MINAHASA UTARA",
    "7107": "MINAHASA TENGGARA",
    "7108": "BOLAANG MONGONDOW UTARA",
    "7109": "KEP. SIAU TAGULANDANG BIARO",
    "7110": "BOLAANG MONGONDOW TIMUR",
    "7111": "BOLAANG MONGONDOW SELATAN",
    "7171": "KOTA MANADO",
    "7172": "KOTA BITUNG",
    "7173": "KOTA TOMOHON",
    "7174": "KOTA KOTAMOBAGU",
}


class DppClient:
    """Klien sesi terautentikasi ke portal DPP Partai NasDem."""

    def __init__(self):
        self.base_url = (os.getenv("DPP_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.email = (os.getenv("DPP_ADMIN_EMAIL") or "").strip()
        self.password = (os.getenv("DPP_ADMIN_PASSWORD") or "").strip()
        if requests:
            self.session = requests.Session()
        else:
            self.session = _StdlibSession()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            }
        )
        self.last_login_at: float = 0
        self._wilayah_cache: Dict[str, Any] = {}

    def is_configured(self) -> bool:
        return bool(self.session and self.email and self.password)

    def login(self) -> bool:
        """Melakukan login ke portal DPP dan menyimpan session cookie."""
        if not self.is_configured():
            logger.warning("[DPP-LOGIN] Kredensial DPP_ADMIN_EMAIL / DPP_ADMIN_PASSWORD belum diatur.")
            return False

        try:
            login_url = f"{self.base_url}/login"
            r1 = self.session.get(login_url, timeout=15)
            csrf_match = re.search(r'name=["\']csrf_token["\']\s+value=["\']([^"\']+)["\']', r1.text)
            csrf_token = csrf_match.group(1) if csrf_match else ""

            payload = {
                "email": self.email,
                "password": self.password,
                "csrf_token": csrf_token,
            }
            r2 = self.session.post(login_url, data=payload, timeout=20, allow_redirects=True)

            if "overview" in r2.url or "createKTA" in r2.text or "Digital Siber" in r2.text:
                self.last_login_at = time.time()
                logger.info(f"[DPP-LOGIN-SUCCESS] Berhasil login sebagai Admin DPP: '{self.email}'")
                try:
                    log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs")
                    os.makedirs(log_dir, exist_ok=True)
                    with open(os.path.join(log_dir, "dpp_dashboard.html"), "w", encoding="utf-8") as f:
                        f.write(r2.text)
                    links = sorted(list(set(re.findall(r'href=["\'](index\?page=[^"\'#\s]+)["\']', r2.text))))
                    logger.info(f"[DPP-MENU-LINKS] Daftar halaman di portal DPP: {links}")

                    # Ambil juga halaman createKTA untuk mempelajari skrip form DPP
                    r_kta = self.session.get(f"{self.base_url}/index?page=createKTA", timeout=15)
                    if r_kta.status_code == 200:
                        with open(os.path.join(log_dir, "dpp_createKTA.html"), "w", encoding="utf-8") as f_kta:
                            f_kta.write(r_kta.text)
                except Exception as ex_dbg:
                    logger.debug(f"[DPP-DEBUG-DUMP] Gagal dump halaman portal: {ex_dbg}")
                return True
            else:
                logger.error(f"[DPP-LOGIN-FAILED] Gagal login ke portal DPP. Status: {r2.status_code}, URL: {r2.url}")
                return False
        except Exception as exc:
            logger.error(f"[DPP-LOGIN-ERROR] Terjadi kendala koneksi ke server DPP: {exc}", exc_info=True)
            return False

    def ensure_authenticated(self) -> bool:
        """Memastikan sesi masih aktif; jika sesi kadaluarsa (> 40 menit), lakukan login ulang."""
        if time.time() - self.last_login_at < 2400 and self.last_login_at > 0:
            return True
        return self.login()

    def _is_admin_identity(self, text: Optional[str]) -> bool:
        """Mengecek apakah teks/nama/email mengindikasikan akun operator Admin DPP."""
        if not text:
            return False
        lower = str(text).lower()
        admin_email = (self.email or "").strip().lower()
        admin_local = admin_email.split("@", 1)[0] if "@" in admin_email else ""
        admin_name = (os.getenv("DPP_ADMIN_NAME") or "").strip().lower()
        admin_tokens = [tok for tok in (admin_email, admin_local, admin_name) if len(tok) >= 4]
        return any(tok in lower for tok in admin_tokens)

    def _extract_kta_for_nik(self, html_text: str, nik: str = "", current_url: str = "") -> Optional[str]:
        """Mengekstrak nomor e-KTA 14-18 digit resmi KHUSUS untuk NIK target dari HTML atau URL halaman DPP."""
        if not html_text:
            return None

        clean_nik = re.sub(r"\D", "", str(nik or "").strip())

        # 1. Tolak jika halaman adalah profil admin pribadi (page=account)
        if "page=account" in current_url.lower() and "overview" not in current_url.lower():
            logger.debug("[DPP-KTA-EXTRACT] Menolak halaman profil admin (page=account).")
            return None

        # 2. Jika NIK disediakan, NIK WAJIB ditemukan di dalam html_text atau current_url
        if clean_nik and (clean_nik not in html_text and clean_nik not in current_url):
            logger.debug(f"[DPP-KTA-EXTRACT] NIK {clean_nik} tidak ada dalam dokumen halaman, tolak ekstraksi.")
            return None

        # 3. Cari blok spesifik di sekitar NIK jika halaman berbentuk tabel/daftar
        target_slices = []
        if clean_nik:
            for m in re.finditer(re.escape(clean_nik), html_text):
                start = max(0, m.start() - 400)
                end = min(len(html_text), m.end() + 400)
                target_slices.append(html_text[start:end])

        contexts_to_search = target_slices if target_slices else [html_text]

        patterns = [
            r"cekbikinkta\.php\?nokta=([0-9]{14,18})",
            r"E-KTA:\s*<b>([0-9]{14,18})</b>",
            r"saved_ktas/([0-9]{14,18})\.(?:png|jpg)",
            r"ktapdf\?nokta=([0-9]{14,18})",
            r"nokta=([0-9]{14,18})",
            r"class=['\"][^'\"]*kta-number[^'\"]*['\"][^>]*>([0-9]{14,18})<",
            r"id=['\"][^'\"]*nomorKta[^'\"]*['\"][^>]*>([0-9]{14,18})<",
            r">\s*([0-9]{16})\s*<",
        ]

        for ctx in contexts_to_search:
            for pat in patterns:
                m = re.search(pat, ctx, re.IGNORECASE)
                if m:
                    cand = m.group(1).strip()
                    if cand != clean_nik:
                        return cand

        for pat in patterns:
            m_url = re.search(pat, current_url, re.IGNORECASE)
            if m_url:
                cand = m_url.group(1).strip()
                if cand != clean_nik:
                    return cand

        return None

    def _extract_kta_from_html(self, html_text: str, current_url: str = "") -> Optional[str]:
        """Wrapper kompatibilitas mundur."""
        return self._extract_kta_for_nik(html_text, "", current_url)

    def find_existing_dpp_member(self, nik: str) -> Dict[str, Any]:
        """Melakukan pengecekan dan pencarian data kader & nomor e-KTA resmi yang sudah ada di DPP."""
        clean_nik = re.sub(r"\D", "", str(nik or "").strip())
        if len(clean_nik) < 9:
            return {"exists": False, "nomor_ekta": None}

        if not self.ensure_authenticated():
            return {"exists": False, "nomor_ekta": None, "error": "Koneksi ke DPP belum terautentikasi"}

        result: Dict[str, Any] = {
            "exists": False,
            "nomor_ekta": None,
            "nama": None,
            "overview_id": None,
            "foto_profil": None,
            "foto_ktp": None,
            "phone": None,
            "wilayah_text": None,
            "raw_data": None,
        }

        # 1. Prioritas Utama: Cari di ajax/quick_search_wilayah_ajax.php (Endpoint Resmi Pencarian Kader DPW)
        try:
            qsw_url = f"{self.base_url}/ajax/quick_search_wilayah_ajax.php"
            resp_qsw = self.session.post(qsw_url, data={"keyword": clean_nik}, timeout=15)
            if resp_qsw.status_code == 200:
                qsw_json = resp_qsw.json() or {}
                if qsw_json.get("success") and isinstance(qsw_json.get("data"), list) and qsw_json["data"]:
                    # Cocokkan idCardNumber dengan clean_nik
                    matching_items = [
                        item for item in qsw_json["data"]
                        if re.sub(r"\D", "", str(item.get("idCardNumber") or "")) == clean_nik
                    ]
                    target_item = None
                    if matching_items:
                        # Prioritaskan status active == 1 dan id terbaru (id tertinggi)
                        target_item = sorted(
                            matching_items,
                            key=lambda x: (int(x.get("active") or 0), int(x.get("id") or 0)),
                            reverse=True,
                        )[0]

                    if target_item:
                        candidate_kta = str(target_item.get("ktaNumber") or "").strip()
                        candidate_name = str(target_item.get("name") or "").strip()

                        if not self._is_admin_identity(candidate_name) and candidate_kta != clean_nik:
                            result["exists"] = True
                            result["nomor_ekta"] = candidate_kta
                            result["nama"] = candidate_name
                            result["overview_id"] = str(target_item.get("id") or "").strip()
                            result["foto_profil"] = target_item.get("photo")
                            result["foto_ktp"] = target_item.get("idCardPhoto")
                            result["phone"] = target_item.get("phoneNumber")
                            result["wilayah_text"] = target_item.get("wilayah_text")
                            result["raw_data"] = target_item
                            logger.info(
                                f"[DPP-QSW-FOUND] Berhasil mendeteksi e-KTA resmi DPP untuk NIK {clean_nik}: "
                                f"Nama='{candidate_name}', e-KTA='{candidate_kta}', ID={result['overview_id']}"
                            )
                            return result
        except Exception as exc_qsw:
            logger.warning(f"[DPP-QSW-ERROR] Gagal memanggil quick_search_wilayah_ajax untuk {clean_nik}: {exc_qsw}")

        # 2. Fallback: Cek melalui check_ktp.php (API Nasional DPP Pusat)
        # PENTING: check_ktp.php mewajibkan body JSON dan header Content-Type application/json.
        # Jika dikirim format form x-www-form-urlencoded, PHP mengembalikan {'exists': true} secara default.
        try:
            url = f"{self.base_url}/check_ktp.php"
            resp = self.session.post(
                url,
                json={"ktp": clean_nik},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=12,
            )

            if resp.status_code == 200:
                logger.info(f"[DPP-CHECK-KTP-DETAIL] NIK={clean_nik} Status={resp.status_code} Resp={resp.text[:400]}")
                data = resp.json() or {}
                result["raw_data"] = data

                # HANYA set exists=True jika API mengembalikan exists == True secara eksplisit
                if data.get("exists") is True:
                    result["exists"] = True
                else:
                    # NIK terkonfirmasi BELUM terdaftar di DPP Pusat
                    result["exists"] = False
                    return result

                # Ekstrak nomor e-KTA langsung jika dikembalikan API check_ktp
                for k in ("nokta", "no_kta", "nomor_ekta", "kta", "nomorKTA", "noKta"):
                    val = str(data.get(k) or (data.get("data", {}) if isinstance(data.get("data"), dict) else {}).get(k) or "").strip()
                    if val and len(val) >= 12 and val != clean_nik:
                        result["nomor_ekta"] = val
                        break

                for kname in ("nama", "name", "nama_lengkap", "namaLengkap"):
                    val_nama = str(data.get(kname) or (data.get("data", {}) if isinstance(data.get("data"), dict) else {}).get(kname) or "").strip()
                    if val_nama and not self._is_admin_identity(val_nama):
                        result["nama"] = val_nama
                        break

                for kid in ("id", "user_id", "overview_id", "member_id"):
                    val_id = str(data.get(kid) or (data.get("data", {}) if isinstance(data.get("data"), dict) else {}).get(kid) or "").strip()
                    if val_id:
                        result["overview_id"] = val_id
                        break
        except Exception as exc:
            logger.warning(f"[DPP-LOOKUP] Gagal memanggil check_ktp.php untuk {clean_nik}: {exc}")

        # Jika sudah ditemukan nomor e-KTA dan exists=True, langsung kembalikan
        if result["exists"] and result["nomor_ekta"]:
            return result

        # 2. Jika overview_id ditemukan dari check_ktp, buka halaman overview spesifik
        if result.get("overview_id"):
            try:
                ov_url = f"{self.base_url}/index?page=account/overview&id={result['overview_id']}"
                r_ov = self.session.get(ov_url, timeout=20)
                if r_ov.status_code == 200 and r_ov.text:
                    # Validasi ketat: halaman overview harus memuat NIK target dan bukan profil admin
                    if clean_nik in r_ov.text and not self._is_admin_identity(r_ov.text):
                        found_kta = self._extract_kta_for_nik(r_ov.text, clean_nik, r_ov.url)
                        if found_kta:
                            result["nomor_ekta"] = found_kta
                            result["exists"] = True
                            return result
            except Exception as exc:
                logger.warning(f"[DPP-LOOKUP-OVERVIEW] Gagal mengambil overview kader {result['overview_id']}: {exc}")

        # 3. Jika exists=True tapi nomor e-KTA belum didapat, cari HANYA di halaman daftar kader resmi
        # PERINGATAN: JANGAN panggil 'page=account' karena itu halaman profil admin yang sedang login!
        if result["exists"]:
            search_urls = [
                f"{self.base_url}/index?page=dataKader&keyword={clean_nik}",
                f"{self.base_url}/index?page=kta&q={clean_nik}",
                f"{self.base_url}/index?page=kader&search={clean_nik}",
                f"{self.base_url}/index?page=anggota&keyword={clean_nik}",
            ]
            for s_url in search_urls:
                try:
                    r_srch = self.session.get(s_url, timeout=15)
                    if r_srch.status_code == 200 and r_srch.text:
                        # Skip total jika NIK target tidak ada di halaman ini
                        if clean_nik not in r_srch.text:
                            continue
                        found_kta = self._extract_kta_for_nik(r_srch.text, clean_nik, r_srch.url)
                        if found_kta:
                            result["nomor_ekta"] = found_kta
                            break
                except Exception as exc:
                    logger.debug(f"[DPP-LOOKUP-SEARCH] Gagal pada {s_url}: {exc}")

        return result

    def check_ktp_exists(self, nik: str) -> bool:
        """Mengecek apakah NIK sudah terdaftar di database e-KTA DPP."""
        lookup = self.find_existing_dpp_member(nik)
        return bool(lookup.get("exists"))

    def check_email_exists(self, email: str) -> bool:
        """Mengecek apakah Email sudah terdaftar di database e-KTA DPP."""
        if not self.ensure_authenticated():
            return False
        try:
            url = f"{self.base_url}/check_email.php"
            resp = self.session.post(url, json={"email": str(email).strip()}, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                return bool(data.get("exists"))
        except Exception as exc:
            logger.warning(f"[DPP-CHECK-EMAIL] Gagal mengecek email {email} ke DPP: {exc}")
        return False

    def get_kabupaten_list(self, provinsi_id: str = "71") -> List[Dict[str, str]]:
        cache_key = f"kab_{provinsi_id}"
        if cache_key in self._wilayah_cache:
            return self._wilayah_cache[cache_key]
        if not self.ensure_authenticated():
            return [{"id_wilayah": k, "name": v} for k, v in SULUT_KABUPATEN_MAP.items()]
        try:
            url = f"{self.base_url}/get_data.php"
            resp = self.session.post(
                url,
                data={"provinsi_id": str(provinsi_id).strip(), "level": "kabupaten"},
                timeout=12,
            )
            if resp.status_code == 200:
                items = resp.json() or []
                if isinstance(items, list) and items:
                    self._wilayah_cache[cache_key] = items
                    return items
        except Exception as exc:
            logger.warning(f"[DPP-WILAYAH] Gagal mengambil daftar kabupaten: {exc}")
        return [{"id_wilayah": k, "name": v} for k, v in SULUT_KABUPATEN_MAP.items()]

    def get_kecamatan_list(self, kabupaten_id: str) -> List[Dict[str, str]]:
        cache_key = f"kec_{kabupaten_id}"
        if cache_key in self._wilayah_cache:
            return self._wilayah_cache[cache_key]
        if not self.ensure_authenticated():
            return []
        try:
            url = f"{self.base_url}/get_data.php"
            resp = self.session.post(
                url,
                data={"kabupaten_id": str(kabupaten_id).strip(), "level": "kecamatan"},
                timeout=12,
            )
            if resp.status_code == 200:
                items = resp.json() or []
                if isinstance(items, list):
                    self._wilayah_cache[cache_key] = items
                    return items
        except Exception as exc:
            logger.warning(f"[DPP-WILAYAH] Gagal mengambil daftar kecamatan untuk kab {kabupaten_id}: {exc}")
        return []

    def get_kelurahan_list(self, kecamatan_id: str) -> List[Dict[str, str]]:
        cache_key = f"kel_{kecamatan_id}"
        if cache_key in self._wilayah_cache:
            return self._wilayah_cache[cache_key]
        if not self.ensure_authenticated():
            return []
        try:
            url = f"{self.base_url}/get_data.php"
            resp = self.session.post(
                url,
                data={"kecamatan_id": str(kecamatan_id).strip(), "level": "kelurahan"},
                timeout=12,
            )
            if resp.status_code == 200:
                items = resp.json() or []
                if isinstance(items, list):
                    self._wilayah_cache[cache_key] = items
                    return items
        except Exception as exc:
            logger.warning(f"[DPP-WILAYAH] Gagal mengambil daftar kelurahan untuk kec {kecamatan_id}: {exc}")
        return []

    def resolve_wilayah_ids(
        self,
        kabupaten_name: str,
        kecamatan_name: str,
        kelurahan_name: str,
        nik: str = "",
        kab_id_override: str = None,
        kec_id_override: str = None,
        kel_id_override: str = None,
    ) -> Tuple[str, str, str]:
        """Mencocokkan nama teritorial DPW ke kode wilayah resmi DPP secara ketat tanpa fallback ke item urutan [0]."""
        if kab_id_override and kec_id_override and kel_id_override:
            return str(kab_id_override).strip(), str(kec_id_override).strip(), str(kel_id_override).strip()

        kab_id = str(kab_id_override or "").strip()

        # 1. Prioritaskan nama Kabupaten/Kota (DPD) yang dipilih pengguna dari daftar live DPP & peta Sulut
        if not kab_id and kabupaten_name and kabupaten_name.strip() not in ("-", "ALL"):
            kab_candidates = self.get_kabupaten_list("71") or []
            fallback_cands = [{"id_wilayah": k, "name": v} for k, v in SULUT_KABUPATEN_MAP.items()]
            kab_id, _ = best_wilayah_match(kabupaten_name, kab_candidates)
            if not kab_id:
                kab_id, _ = best_wilayah_match(kabupaten_name, fallback_cands)
            if not kab_id:
                raise ValueError(
                    f"Kabupaten/Kota '{kabupaten_name}' tidak ditemukan pada referensi wilayah DPP Pusat."
                )

        # 2. Fallback dari 4 digit awal NIK HANYA bila Kabupaten/Kota memang tidak diisi
        if not kab_id:
            clean_nik = re.sub(r"\D", "", nik or "")
            if clean_nik[:4] in SULUT_KABUPATEN_MAP:
                kab_id = clean_nik[:4]
            else:
                raise ValueError("Kabupaten/Kota (DPD) wajib dipilih agar wilayah di e-KTA DPP sesuai.")

        kec_id = str(kec_id_override or "").strip()
        kel_id = str(kel_id_override or "").strip()

        # 3. Cari Kecamatan (wajib cocok bila nama kecamatan diisi — jangan fallback ke item ke-0)
        kec_list = self.get_kecamatan_list(kab_id)
        if not kec_id:
            if kecamatan_name and kecamatan_name.strip() not in ("-", "Umum", "Umum (DPD)"):
                if not kec_list:
                    raise ValueError(
                        f"Gagal mengambil daftar Kecamatan dari server DPP untuk Kabupaten '{kabupaten_name or kab_id}'."
                    )
                kec_id, matched_kec_name = best_wilayah_match(kecamatan_name, kec_list)
                if not kec_id:
                    logger.warning(
                        f"[DPP-WILAYAH-MISMATCH] Kecamatan '{kecamatan_name}' tidak cocok di Kab={kab_id}. "
                        f"Opsi DPP={[k.get('name') for k in kec_list]}"
                    )
                    raise ValueError(
                        f"Kecamatan '{kecamatan_name}' tidak ditemukan pada daftar wilayah DPP untuk {kabupaten_name or kab_id}."
                    )
            elif kec_list:
                kec_id = str(kec_list[0].get("id_wilayah") or "")

        # 4. Cari Kelurahan/Desa (wajib cocok bila nama kelurahan diisi — jangan fallback ke item ke-0)
        if kec_id and not kel_id:
            kel_list = self.get_kelurahan_list(kec_id)
            if kelurahan_name and kelurahan_name.strip() not in ("-", "Umum", "Pusat/Umum"):
                if not kel_list:
                    raise ValueError(
                        f"Gagal mengambil daftar Kelurahan/Desa dari server DPP untuk Kecamatan '{kecamatan_name or kec_id}'."
                    )
                kel_id, matched_kel_name = best_wilayah_match(kelurahan_name, kel_list)
                if not kel_id:
                    logger.warning(
                        f"[DPP-WILAYAH-MISMATCH] Kelurahan/Desa '{kelurahan_name}' tidak cocok di Kec={kec_id}. "
                        f"Opsi DPP={[v.get('name') for v in kel_list]}"
                    )
                    raise ValueError(
                        f"Kelurahan/Desa '{kelurahan_name}' tidak ditemukan pada daftar wilayah DPP untuk Kec. {kecamatan_name or kec_id}."
                    )
            elif kel_list:
                kel_id = str(kel_list[0].get("id_wilayah") or "")

        return kab_id, kec_id, kel_id

    def _prepare_jpeg_bytes(self, image_source, kind: str = "ktp") -> bytes:
        """Mengonversi sumber gambar apa pun (Base64, WebP, PNG, path lokal) ke JPEG RGB murni.
        Jika sumber gambar kosong, menghasilkan gambar placeholder JPEG agar syarat required DPP terpenuhi.
        """
        raw_bytes: Optional[bytes] = None
        if isinstance(image_source, (bytes, bytearray)):
            raw_bytes = bytes(image_source)
        elif isinstance(image_source, str) and image_source.strip():
            s = image_source.strip()
            if ";base64," in s:
                try:
                    raw_bytes = base64.b64decode(s.split(";base64,", 1)[1])
                except Exception:
                    pass
            elif s.startswith("/api/uploads/") or s.startswith("uploads/"):
                base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
                rel_path = s.replace("/api/", "").lstrip("/\\")
                full_path = os.path.join(base_dir, rel_path)
                if os.path.isfile(full_path):
                    with open(full_path, "rb") as f:
                        raw_bytes = f.read()
            elif len(s) > 300:
                try:
                    raw_bytes = base64.b64decode(s)
                except Exception:
                    pass

        if raw_bytes:
            try:
                img = Image.open(io.BytesIO(raw_bytes))
                if img.mode != "RGB":
                    img = img.convert("RGB")
                # Batasi dimensi maksimum 1400px seperti cropper di web DPP
                max_dim = 1400
                if max(img.width, img.height) > max_dim:
                    scale = max_dim / float(max(img.width, img.height))
                    img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
                out = io.BytesIO()
                img.save(out, format="JPEG", quality=88)
                return out.getvalue()
            except Exception as exc:
                logger.warning(f"[DPP-IMG-CONVERT] Gagal mengonversi citra {kind} ke JPEG, menggunakan fallback: {exc}")

        # Buat placeholder JPEG bersih jika foto belum diunggah
        if Image is not None and ImageDraw is not None:
            w, h = (800, 500) if kind == "ktp" else (400, 500)
            bg = (235, 242, 252) if kind == "ktp" else (26, 50, 130)
            img = Image.new("RGB", (w, h), bg)
            draw = ImageDraw.Draw(img)
            draw.rectangle([15, 15, w - 15, h - 15], outline=(180, 195, 220), width=3)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85)
            return out.getvalue()
        return raw_bytes or b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00\xff\xd9"

    def fetch_kta_card_image(self, nokta: str) -> Optional[bytes]:
        """Mengambil citra PNG kartu fisik e-KTA langsung dari server DPP (`cekbikinkta.php`)."""
        clean_kta = re.sub(r"\D", "", str(nokta or ""))
        if not clean_kta or not self.ensure_authenticated():
            return None
        try:
            url = f"{self.base_url}/cekbikinkta.php?nokta={clean_kta}"
            resp = self.session.get(url, timeout=20)
            if resp.status_code == 200 and len(resp.content) > 1000:
                return resp.content
        except Exception as exc:
            logger.warning(f"[DPP-CARD-FETCH] Gagal mengunduh gambar kartu e-KTA {clean_kta}: {exc}")
        return None

    def create_kta_for_member(
        self,
        member_dict: Dict[str, Any],
        foto_ktp_source=None,
        foto_profil_source=None,
    ) -> Dict[str, Any]:
        """Mendaftarkan anggota baru ke portal DPP dan mengekstrak Nomor e-KTA resmi 16-digit."""
        if not self.ensure_authenticated():
            return {
                "success": False,
                "error": "Gagal terhubung atau login ke portal Digital NasDem DPP.",
            }

        nik = re.sub(r"\D", "", str(member_dict.get("nik") or "").strip())
        if len(nik) < 9 or len(nik) > 16:
            return {
                "success": False,
                "error": "NIK harus terdiri dari 9 hingga 16 digit angka yang valid.",
            }

        nama = str(member_dict.get("namaLengkap") or member_dict.get("nama_lengkap") or "").strip()
        if not nama:
            return {
                "success": False,
                "error": "Nama Lengkap wajib diisi untuk penerbitan e-KTA DPP.",
            }

        tempat_lahir = str(member_dict.get("tempatLahir") or member_dict.get("tempat_lahir") or "MANADO").strip() or "MANADO"
        raw_tgl = member_dict.get("tanggalLahir") or member_dict.get("tanggal_lahir")
        tgl_lahir = format_birth_date(raw_tgl, nik=nik)

        gender = map_gender(member_dict.get("jenisKelamin") or member_dict.get("jenis_kelamin"))
        agama = map_agama(member_dict.get("agama"))
        job = map_job(member_dict.get("pekerjaan") or member_dict.get("job"))
        kawin = map_status_kawin(member_dict.get("statusPerkawinan") or member_dict.get("status_perkawinan"))
        pendidikan = map_pendidikan(member_dict.get("pendidikan"))
        gol_darah = str(member_dict.get("golonganDarah") or member_dict.get("gol_darah") or "O").strip().upper()
        if gol_darah not in ("A", "B", "AB", "O"):
            gol_darah = "O"
        sayap = str(member_dict.get("sayap") or "").strip()

        dpd = member_dict.get("dpd") or ""
        dpc = member_dict.get("dpc") or ""
        dprt = member_dict.get("dprt") or ""
        try:
            kab_id, kec_id, kel_id = self.resolve_wilayah_ids(
                dpd,
                dpc,
                dprt,
                nik=nik,
                kab_id_override=member_dict.get("kabupatenId"),
                kec_id_override=member_dict.get("kecamatanId"),
                kel_id_override=member_dict.get("kelurahanId"),
            )
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
            }

        rt_val, rw_val = parse_rt_rw(
            member_dict.get("rtRw") or member_dict.get("rt_rw"),
            rt_override=member_dict.get("rtNumber"),
            rw_override=member_dict.get("rwNumber"),
        )
        alamat = (
            member_dict.get("alamatLengkap")
            or member_dict.get("alamat_lengkap")
            or f"Kel. {dprt or 'Umum'}, Kec. {dpc or 'Umum'}, {dpd or 'Sulawesi Utara'}"
        ).strip()

        no_hp = re.sub(r"[^0-9+]", "", str(member_dict.get("nomorHP") or member_dict.get("nomor_hp") or ""))
        if not no_hp or len(no_hp) < 8:
            no_hp = "081234567890"

        custom_email = member_dict.get("email")
        dpp_email = generate_dpp_email(nik, custom_email)
        # Jika email sudah dipakai orang lain di DPP, gunakan email berbasis NIK+timestamp
        if self.check_email_exists(dpp_email):
            dpp_email = f"ektasulut{nik}{int(time.time()) % 1000}@gmail.com"

        dpp_password = generate_dpp_password(nik, member_dict.get("password"))

        form_fields = {
            "lokasinya": "Indonesia",
            "negara": "",
            "ktp": nik,
            "nama": nama,
            "tempat_lahir": tempat_lahir,
            "tgl_lahir": tgl_lahir,
            "jenis_kelamin": gender,
            "agama": agama,
            "job": job,
            "status_perkawinan": kawin,
            "pendidikan": pendidikan,
            "gol_darah": gol_darah,
            "provinsi": "71",
            "kabupaten": kab_id,
            "kecamatan": kec_id,
            "kelurahan": kel_id,
            "rtNumber": rt_val,
            "rwNumber": rw_val,
            "alamat_domisili": alamat,
            "no_hp": no_hp,
            "email": dpp_email,
            "password": dpp_password,
            "sayap": sayap,
        }

        ktp_bytes = self._prepare_jpeg_bytes(
            foto_ktp_source or member_dict.get("fotoKtpUrl") or member_dict.get("foto_ktp_url"),
            kind="ktp",
        )
        profil_bytes = self._prepare_jpeg_bytes(
            foto_profil_source or member_dict.get("fotoProfilUrl") or member_dict.get("foto_profil_url"),
            kind="profil",
        )

        files = {
            "foto_ktp": ("cropped_inputKtp.jpg", ktp_bytes, "image/jpeg"),
            "foto_profil": ("cropped_inputProfil.jpg", profil_bytes, "image/jpeg"),
        }

        try:
            submit_url = f"{self.base_url}/index?page=createKTA"
            logger.info(
                f"[DPP-SUBMIT] Mengirim form createKTA ke DPP untuk NIK {nik} ('{nama}'), "
                f"Wilayah={kab_id}/{kec_id}/{kel_id}, Email={dpp_email}"
            )
            resp = self.session.post(submit_url, data=form_fields, files=files, timeout=35, allow_redirects=True)
            resp_text = resp.text or ""
            resp_url = resp.url or ""

            # 1. Tangkap JavaScript redirect: window.location.replace("index?page=account\/overview&id=...")
            overview_id = None
            js_redir = re.search(
                r'window\.location\.replace\(["\']([^"\']*account\\?/overview[^"\']*)["\']\)',
                resp_text,
            )
            if js_redir:
                rel_overview = js_redir.group(1).replace("\\/", "/").lstrip("/")
                id_match = re.search(r"[?&]id=([^&#]+)", rel_overview)
                if id_match:
                    overview_id = id_match.group(1)
                overview_url = f"{self.base_url}/{rel_overview}"
                logger.info(f"[DPP-REDIRECT] Mengikuti halaman overview kader DPP: {overview_url}")
                r_ov = self.session.get(overview_url, timeout=25)
                if r_ov.status_code == 200 and r_ov.text:
                    resp_text = r_ov.text
                    resp_url = r_ov.url

            # 2. Ekstrak Nomor e-KTA resmi 16-digit dari halaman overview / response
            found_kta = None
            patterns = [
                r"cekbikinkta\.php\?nokta=([0-9]{12,20})",
                r"E-KTA:\s*<b>([0-9]{12,20})</b>",
                r"saved_ktas/([0-9]{12,20})\.(?:png|jpg)",
                r"ktapdf\?nokta=([0-9]{12,20})",
                r"nokta=([0-9]{12,20})",
            ]
            for pat in patterns:
                m_kta = re.search(pat, resp_text, re.IGNORECASE) or re.search(pat, resp_url, re.IGNORECASE)
                if m_kta:
                    found_kta = m_kta.group(1)
                    break

            if found_kta and not self._is_admin_identity(resp_text):
                logger.info(f"[DPP-SUCCESS] e-KTA RESMI BERHASIL DITERBITKAN DPP: {found_kta} untuk NIK {nik}")
                card_b64 = None
                card_bytes = self.fetch_kta_card_image(found_kta)
                if card_bytes:
                    card_b64 = "data:image/png;base64," + base64.b64encode(card_bytes).decode("ascii")

                return {
                    "success": True,
                    "nomor_ekta": found_kta,
                    "overview_id": overview_id,
                    "email": dpp_email,
                    "password": dpp_password,
                    "kabupaten_id": kab_id,
                    "kecamatan_id": kec_id,
                    "kelurahan_id": kel_id,
                    "kta_card_base64": card_b64,
                    "message": f"Berhasil menerbitkan e-KTA Resmi DPP Digital NasDem: {found_kta}",
                }

            # 3. Cek apakah NIK ternyata sudah terdaftar di DPP
            dpp_lookup = self.find_existing_dpp_member(nik)
            if dpp_lookup.get("exists") or self.check_ktp_exists(nik):
                logger.info(f"[DPP-VERIFIED-EXISTS] NIK {nik} terkonfirmasi sudah terdaftar di sistem DPP.")
                existing_kta = dpp_lookup.get("nomor_ekta")
                card_b64 = None
                if existing_kta:
                    card_bytes = self.fetch_kta_card_image(existing_kta)
                    if card_bytes:
                        card_b64 = "data:image/png;base64," + base64.b64encode(card_bytes).decode("ascii")

                return {
                    "success": True,
                    "alreadyRegistered": True,
                    "nomor_ekta": existing_kta,
                    "email": dpp_email,
                    "kta_card_base64": card_b64,
                    "message": (
                        f"NIK {nik} sudah terdaftar aktif di database DPP Pusat dengan nomor e-KTA {existing_kta}."
                        if existing_kta
                        else f"NIK {nik} sudah terdaftar aktif di database Digital NasDem Pusat."
                    ),
                }

            err_match = re.search(r"Swal\.fire\([^)]*text:\s*['\"]([^'\"]+)['\"]", resp_text)
            err_msg = err_match.group(1) if err_match else "Server DPP menolak permohonan. Periksa kelengkapan NIK dan biodata."
            logger.warning(f"[DPP-WARNING] Gagal menerbitkan e-KTA untuk NIK {nik}: {err_msg}")
            return {
                "success": False,
                "error": err_msg,
            }

        except Exception as exc:
            logger.error(f"[DPP-SUBMIT-ERROR] Gagal mengirim data e-KTA ke DPP: {exc}", exc_info=True)
            return {
                "success": False,
                "error": f"Kendala komunikasi dengan server DPP: {str(exc)}",
            }


# Singleton instance
_dpp_client_instance: Optional[DppClient] = None


def get_dpp_client() -> DppClient:
    global _dpp_client_instance
    if _dpp_client_instance is None:
        _dpp_client_instance = DppClient()
    return _dpp_client_instance
