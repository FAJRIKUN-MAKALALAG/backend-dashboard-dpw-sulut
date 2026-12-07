"""Layanan penyimpanan & kompresi berkas gambar fisik (Foto KTP & Profil).

Menghindarkan database PostgreSQL dari beban data Base64 raksasa (bloat)
dengan menyimpan berkas fisik terkompresi WebP di disk server, dan hanya
menyimpan URL link teks pendek di kolom database.
"""
import base64
import hashlib
import hmac
import io
import logging
import os
import re
import time
from typing import Optional, Tuple
from urllib.parse import urlparse
from flask import current_app, has_app_context
from PIL import Image

SENSITIVE_MEDIA_CATEGORIES = ("ktp", "finance", "ksn")
DEFAULT_MEDIA_URL_TTL_SECONDS = 43200  # 12 jam


def _get_media_signing_secret() -> bytes:
    """Mengambil kunci penandatangan URL media sensitif (HMAC-SHA256)."""
    secret = ""
    if has_app_context():
        secret = str(current_app.config.get("SECRET_KEY") or "")
    if not secret:
        secret = os.getenv("SECRET_KEY", "dev-secret-change-me")
    return secret.encode("utf-8")


def _extract_upload_cat_and_file(url: Optional[str]) -> Optional[Tuple[str, str]]:
    if not url or not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw or raw.startswith("data:"):
        return None
    path = urlparse(raw).path if "://" in raw else raw.split("?", 1)[0]
    prefix = "/api/uploads/"
    if not path.startswith(prefix):
        return None
    rel_path = path[len(prefix):]
    parts = rel_path.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0].lower().strip(), parts[1].strip()


def strip_media_signature(url: Optional[str]) -> Optional[str]:
    """Menghapus query ?exp=...&sig=... agar database hanya menyimpan path bersih."""
    if not url or not isinstance(url, str):
        return url
    parsed = _extract_upload_cat_and_file(url)
    if not parsed:
        return url
    cat, filename = parsed
    return f"/api/uploads/{cat}/{filename}"


def sign_media_url(url: Optional[str], ttl_seconds: Optional[int] = None) -> Optional[str]:
    """Menandatangani URL media sensitif (foto KTP / dokumen) dengan HMAC-SHA256 berbatas waktu."""
    if not url or not isinstance(url, str):
        return url
    parsed = _extract_upload_cat_and_file(url)
    if not parsed:
        return url
    cat, filename = parsed
    clean_url = f"/api/uploads/{cat}/{filename}"
    if cat not in SENSITIVE_MEDIA_CATEGORIES:
        return clean_url

    ttl = ttl_seconds if ttl_seconds is not None else int(os.getenv("MEDIA_URL_TTL_SECONDS", str(DEFAULT_MEDIA_URL_TTL_SECONDS)))
    exp = int(time.time()) + max(ttl, 60)
    payload = f"{cat}:{filename}:{exp}".encode("utf-8")
    sig = hmac.new(_get_media_signing_secret(), payload, hashlib.sha256).hexdigest()
    return f"{clean_url}?exp={exp}&sig={sig}"


def verify_media_signature(
    category: str,
    filename: str,
    exp_raw: Optional[str],
    sig_raw: Optional[str],
) -> bool:
    """Memverifikasi tanda tangan HMAC-SHA256 serta masa berlaku URL media sensitif."""
    if not category or not filename or not exp_raw or not sig_raw:
        return False
    try:
        exp = int(str(exp_raw).strip())
    except (TypeError, ValueError):
        return False
    if exp < int(time.time()):
        return False
    payload = f"{category.lower().strip()}:{filename}:{exp}".encode("utf-8")
    expected = hmac.new(_get_media_signing_secret(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(sig_raw).strip())

logger = logging.getLogger("nasdem.storage")

# Direktori penyimpanan lokal di server
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
PROFILE_DIR = os.path.join(UPLOADS_DIR, "profile")
KTP_DIR = os.path.join(UPLOADS_DIR, "ktp")
INVENTORY_DIR = os.path.join(UPLOADS_DIR, "inventory")
FINANCE_DIR = os.path.join(UPLOADS_DIR, "finance")
KSN_DIR = os.path.join(UPLOADS_DIR, "ksn")
KSN_LOGO_DIR = os.path.join(UPLOADS_DIR, "ksn_logo")

os.makedirs(PROFILE_DIR, exist_ok=True)
os.makedirs(KTP_DIR, exist_ok=True)
os.makedirs(INVENTORY_DIR, exist_ok=True)
os.makedirs(FINANCE_DIR, exist_ok=True)
os.makedirs(KSN_DIR, exist_ok=True)
os.makedirs(KSN_LOGO_DIR, exist_ok=True)


def get_category_dir(category: str) -> Tuple[str, str]:
    cat = (category or "").lower().strip()
    if cat in ("ktp", "idcard", "foto_ktp"):
        return KTP_DIR, "ktp"
    if cat in ("inventory", "inventaris", "barang", "aset"):
        return INVENTORY_DIR, "inventory"
    if cat in ("finance", "keuangan", "proof", "bukti", "nota"):
        return FINANCE_DIR, "finance"
    if cat in ("ksn", "c_hasil", "chasl", "plano", "ksn_evidence"):
        return KSN_DIR, "ksn"
    if cat in ("ksn_logo", "party_logo"):
        return KSN_LOGO_DIR, "ksn_logo"
    return PROFILE_DIR, "profile"


def _clean_identifier(identifier: Optional[str]) -> str:
    if not identifier:
        return f"kader_{int(time.time())}"
    return re.sub(r"[^a-zA-Z0-9_-]", "", str(identifier).strip()) or "kader"


def is_base64_data_uri(val: str) -> bool:
    if not isinstance(val, str):
        return False
    val = val.strip()
    return val.startswith("data:image/") and ";base64," in val


def decode_base64_image(base64_str: str) -> Tuple[bytes, str]:
    """Mengekstrak binary bytes dan ekstensi asli dari string Data URI base64."""
    if ";base64," in base64_str:
        header, encoded = base64_str.split(";base64,", 1)
        mime = header.split("data:image/")[-1].lower()
    else:
        mime = "jpeg"
        encoded = base64_str

    img_bytes = base64.b64decode(encoded)
    return img_bytes, mime


def optimize_and_save_image(
    image_source,
    category: str = "profile",
    identifier: Optional[str] = None,
    max_dimension: Optional[int] = None,
    quality: int = 82,
) -> str:
    """Mengompresi dan menyimpan gambar ke disk server dalam format WebP modern.

    :param image_source: Binary bytes, FileStorage objek Flask, atau string Base64
    :param category: 'profile' atau 'ktp'
    :param identifier: NIK kader atau ID unik
    :return: URL relatif yang disimpan di database, contoh: '/api/uploads/profile/7105_1729000.webp'
    """
    target_dir, cat_name = get_category_dir(category)
    clean_id = _clean_identifier(identifier)

    # 1. Dapatkan bytes gambar
    if isinstance(image_source, str):
        if is_base64_data_uri(image_source) or len(image_source) > 500:
            img_bytes, _ = decode_base64_image(image_source)
        else:
            # Jika sudah berupa URL, kembalikan apa adanya
            return image_source
    elif hasattr(image_source, "read"):
        img_bytes = image_source.read()
    elif isinstance(image_source, bytes):
        img_bytes = image_source
    else:
        raise ValueError("Format data gambar tidak didukung")

    if not img_bytes:
        raise ValueError("Data gambar kosong")

    # 2. Buka gambar dengan PIL
    img = Image.open(io.BytesIO(img_bytes))

    # Konversi color mode jika diperlukan
    if img.mode in ("RGBA", "LA") and cat_name == "ktp":
        # KTP lebih baik background putih jika ada transparansi
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        img = background
    elif img.mode != "RGB" and img.mode != "RGBA":
        img = img.convert("RGB")

    # 3. Resize cerdas proporsional
    default_max = 900 if cat_name == "profile" else 1400
    limit = max_dimension or default_max

    w, h = img.size
    if max(w, h) > limit:
        if w > h:
            new_w = limit
            new_h = int(h * (limit / w))
        else:
            new_h = limit
            new_w = int(w * (limit / h))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    # 4. Buat nama berkas unik
    content_hash = hashlib.md5(img_bytes[:2048]).hexdigest()[:8]
    filename = f"{clean_id}_{cat_name}_{content_hash}.webp"
    file_path = os.path.join(target_dir, filename)

    # 5. Simpan sebagai WebP terkompresi
    img.save(file_path, "WEBP", quality=quality, method=6)

    # Bersihkan berkas lama dengan prefix NIK & kategori yang sama agar tidak menumpuk hash lama
    prefix = f"{clean_id}_{cat_name}_"
    try:
        for existing_file in os.listdir(target_dir):
            if existing_file != filename and existing_file.startswith(prefix) and existing_file.endswith(".webp"):
                old_path = os.path.join(target_dir, existing_file)
                if os.path.isfile(old_path):
                    os.remove(old_path)
    except OSError:
        pass

    # 6. Hitung ukuran dan catat log sukses
    file_size_kb = os.path.getsize(file_path) / 1024
    url = f"/api/uploads/{cat_name}/{filename}"
    logger.info(
        f"[STORAGE-SAVED] Berhasil menyimpan berkas fisik Foto {cat_name.upper()} di disk server: "
        f"{filename} ({w}x{h} px, {file_size_kb:.1f} KB) | Path: {file_path} -> URL: {url} | ID: {clean_id}"
    )

    # 7. Kembalikan URL publik API
    return url


def intercept_and_store_member_photos(values: dict, default_nik: Optional[str] = None) -> dict:
    """Memeriksa apakah ada fotoProfilUrl atau fotoKtpUrl berupa Base64 di payload.

    Jika ada, otomatis simpan ke disk server sebagai file fisik WebP,
    lalu gantikan nilainya dengan URL singkat sebelum disimpan ke database.
    """
    nik = values.get("nik") or default_nik or "kader"

    # Proses foto profil
    foto_profil = values.get("foto_profil_url")
    if foto_profil and isinstance(foto_profil, str) and (is_base64_data_uri(foto_profil) or len(foto_profil) > 600):
        try:
            logger.info(f"[IMAGE-PROCESS] Mendeteksi data Foto Profil untuk NIK {nik}, memulai kompresi & penyimpanan fisik...")
            url = optimize_and_save_image(foto_profil, category="profile", identifier=nik)
            values["foto_profil_url"] = url
            logger.info(f"[IMAGE-SUCCESS] Foto Profil untuk NIK {nik} berhasil disimpan di server dan URL siap dicatat di DB: {url}")
        except Exception as e:
            logger.error(f"[IMAGE-ERROR] Gagal memproses berkas Foto Profil untuk NIK {nik}: {e}", exc_info=True)
    elif foto_profil and isinstance(foto_profil, str):
        values["foto_profil_url"] = strip_media_signature(foto_profil)

    # Proses foto KTP
    foto_ktp = values.get("foto_ktp_url")
    if foto_ktp and isinstance(foto_ktp, str) and (is_base64_data_uri(foto_ktp) or len(foto_ktp) > 600):
        try:
            logger.info(f"[IMAGE-PROCESS] Mendeteksi data Foto KTP untuk NIK {nik}, memulai kompresi & penyimpanan fisik...")
            url = optimize_and_save_image(foto_ktp, category="ktp", identifier=nik)
            values["foto_ktp_url"] = url
            logger.info(f"[IMAGE-SUCCESS] Foto KTP untuk NIK {nik} berhasil disimpan di server dan URL siap dicatat di DB: {url}")
        except Exception as e:
            logger.error(f"[IMAGE-ERROR] Gagal memproses berkas Foto KTP untuk NIK {nik}: {e}", exc_info=True)
    elif foto_ktp and isinstance(foto_ktp, str):
        values["foto_ktp_url"] = strip_media_signature(foto_ktp)

    return values


def delete_physical_image(url: Optional[str]) -> bool:
    """Menghapus berkas fisik foto dari disk server jika URL menunjuk ke /api/uploads/."""
    if not url or not isinstance(url, str):
        return False
    clean_url = url.split("?")[0].strip()
    prefix = "/api/uploads/"
    if not clean_url.startswith(prefix):
        return False
    rel_path = clean_url[len(prefix):]
    full_path = os.path.join(UPLOADS_DIR, rel_path)
    if os.path.exists(full_path) and os.path.isfile(full_path):
        try:
            os.remove(full_path)
            logger.info(f"[STORAGE-DELETED] Berkas fisik foto dihapus dari disk: {full_path}")
            return True
        except Exception as e:
            logger.warning(f"[STORAGE-DELETE-FAILED] Gagal menghapus berkas fisik {full_path}: {e}")
    return False


def resolve_stored_image_url(url: Optional[str]) -> Optional[str]:
    """Memvalidasi dan menyelaraskan URL /api/uploads/ dengan berkas fisik di disk.

    - Jika berkas persis ada di disk -> kembalikan URL apa adanya.
    - Jika hash berubah namun berkas dengan prefix {nik}_{cat}_ tersedia -> kembalikan URL berkas yang tersedia.
    - Jika menunjuk ke /api/uploads/ namun berkas fisik tidak ada sama sekali -> kembalikan None agar frontend tidak memicu 404.
    """
    if not url or not isinstance(url, str):
        return None
    clean_url = url.split("?")[0].strip()
    if not clean_url:
        return None
    prefix = "/api/uploads/"
    if not clean_url.startswith(prefix):
        return url

    rel_path = clean_url[len(prefix):]
    parts = rel_path.split("/", 1)
    if len(parts) != 2:
        return None
    cat, filename = parts[0], parts[1]
    target_dir = os.path.join(UPLOADS_DIR, cat)
    full_path = os.path.join(target_dir, filename)
    if os.path.isfile(full_path):
        clean_resolved = f"/api/uploads/{cat}/{filename}"
        return sign_media_url(clean_resolved) if cat in SENSITIVE_MEDIA_CATEGORIES else clean_resolved

    marker = f"_{cat}_"
    if marker in filename and os.path.isdir(target_dir):
        file_prefix = filename.split(marker)[0] + marker
        try:
            candidates = [
                f
                for f in os.listdir(target_dir)
                if f.startswith(file_prefix)
                and f.endswith(".webp")
                and os.path.isfile(os.path.join(target_dir, f))
            ]
            if candidates:
                candidates.sort(
                    key=lambda f: os.path.getmtime(os.path.join(target_dir, f)),
                    reverse=True,
                )
                clean_resolved = f"/api/uploads/{cat}/{candidates[0]}"
                return sign_media_url(clean_resolved) if cat in SENSITIVE_MEDIA_CATEGORIES else clean_resolved
        except OSError:
            pass
    return None
