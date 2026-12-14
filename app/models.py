import uuid

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import UUID

from app.extensions import db


def _uuid():
    return uuid.uuid4()


class Member(db.Model):
    __tablename__ = "members"

    nik = db.Column(db.String(50), primary_key=True)
    nomor_ekta = db.Column(db.String(50), index=True)
    nama_lengkap = db.Column(db.String(255), nullable=False)
    nomor_hp = db.Column(db.String(50))
    email = db.Column(db.String(150))
    sosmed = db.Column(db.String(150))

    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(100), nullable=False, index=True)
    dprt = db.Column(db.String(100), nullable=False, index=True)

    is_pengurus = db.Column(db.Boolean, default=False, index=True)
    tingkat_kepengurusan = db.Column(db.String(30), default="Bukan Pengurus")
    wilayah_penugasan = db.Column(db.String(100))
    nomor_sk = db.Column(db.String(100))
    tanggal_sk = db.Column(db.Date)
    kode_referral = db.Column(db.String(50))

    jabatan = db.Column(db.String(150), default="Anggota Biasa")
    status = db.Column(db.String(50), default="Aktif", index=True)
    tanggal_bergabung = db.Column(db.Date, server_default=func.current_date(), index=True)
    catatan_mutasi = db.Column(db.Text)
    terakhir_diubah = db.Column(db.DateTime(timezone=True), server_default=func.now())
    diubah_oleh = db.Column(db.String(100))

    foto_profil_url = db.Column(db.Text)
    foto_ktp_url = db.Column(db.Text)
    jenis_kelamin = db.Column(db.String(20))
    tempat_lahir = db.Column(db.String(100))
    tanggal_lahir = db.Column(db.Date)
    alamat_lengkap = db.Column(db.Text)
    agama = db.Column(db.String(50))
    pekerjaan = db.Column(db.String(100))
    status_ktp_verified = db.Column(db.Boolean, default=True)

    kader_perekrut_kode_referral = db.Column(db.String(50), index=True)
    kader_perekrut_nama = db.Column(db.String(255), index=True)
    kader_perekrut_nik = db.Column(db.String(50), index=True)
    kader_perekrut_ekta = db.Column(db.String(50))
    kader_perekrut_jabatan = db.Column(db.String(150))

    # Atribusi Ketua Langsung Otomatis (Hierarkis berdasarkan struktur organisasi)
    ketua_langsung_nik = db.Column(db.String(50), index=True)
    ketua_langsung_nama = db.Column(db.String(255))
    ketua_langsung_jabatan = db.Column(db.String(150))
    ketua_langsung_tingkat = db.Column(db.String(50))

    # Urutan tampil di matriks struktur (mengikuti urutan baris Excel saat import)
    urutan = db.Column(db.Integer, index=True)

    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (db.Index("idx_members_wilayah", "dpd", "dpc", "dprt"),)

    # Kolom tingkat_kepengurusan/jabatan/wilayah_penugasan/nomor_sk/tanggal_sk/urutan di atas adalah
    # RINGKASAN jabatan utama (dihitung otomatis dari tabel positions). Sumber kebenaran jabatan = Position.
    positions = db.relationship(
        "Position",
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="select",
    )


class Position(db.Model):
    """Satu jabatan struktural milik satu orang pada satu badan organisasi (DPW/DPD/DPC/DPRt).

    Seorang kader (1 NIK) dapat memiliki banyak Position tanpa menggandakan data orangnya.
    id = hash(nik, tingkat, dpd, dpc, dprt, wilayah_penugasan) sehingga import ulang bersifat idempoten.
    """

    __tablename__ = "positions"

    id = db.Column(db.String(40), primary_key=True)
    member_nik = db.Column(
        db.String(50), db.ForeignKey("members.nik", ondelete="CASCADE"), nullable=False, index=True
    )
    tingkat_kepengurusan = db.Column(db.String(30), nullable=False, index=True)
    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(100), nullable=False, index=True)
    dprt = db.Column(db.String(100), nullable=False, index=True)
    wilayah_penugasan = db.Column(db.String(100))
    jabatan = db.Column(db.String(150))
    nomor_sk = db.Column(db.String(100))
    tanggal_sk = db.Column(db.Date)
    urutan = db.Column(db.Integer, index=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    member = db.relationship("Member", back_populates="positions")

    __table_args__ = (db.Index("idx_positions_wilayah", "dpd", "dpc", "dprt", "tingkat_kepengurusan"),)


class StructureSlot(db.Model):
    """Satu kursi jabatan (slot) resmi maupun tambahan di suatu wilayah (DPW/DPD/DPC/DPRt).

    Kursi ini tetap ada di database meskipun belum ada orang yang mengisinya (`member_nik = NULL`).
    Mendukung pengisian manual satu per satu, penambahan kursi baru (+ Baris), maupun import massal Excel,
    serta memungkinkan 1 orang (`member_nik`) menduduki lebih dari 1 kursi jabatan sekaligus.
    """

    __tablename__ = "structure_slots"

    id = db.Column(db.String(100), primary_key=True)
    tingkat_kepengurusan = db.Column(db.String(30), nullable=False, index=True)
    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(100), nullable=False, default="-", index=True)
    dprt = db.Column(db.String(100), nullable=False, default="-", index=True)
    wilayah_penugasan = db.Column(db.String(100), nullable=False, index=True)
    urutan = db.Column(db.Integer, nullable=False, default=1, index=True)
    jabatan = db.Column(db.String(150), nullable=False)
    is_baku = db.Column(db.Boolean, default=True, nullable=False)
    member_nik = db.Column(db.String(50), nullable=True, index=True)
    nomor_sk = db.Column(db.String(100))
    tanggal_sk = db.Column(db.Date)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        db.Index(
            "idx_structure_slots_territory",
            "tingkat_kepengurusan",
            "dpd",
            "dpc",
            "dprt",
        ),
    )


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    timestamp = db.Column(db.DateTime(timezone=True), server_default=func.now(), index=True)
    member_nik = db.Column(db.String(50), nullable=False)
    member_name = db.Column(db.String(255), nullable=False)
    action = db.Column(db.String(50), nullable=False, index=True)
    previous_status = db.Column(db.String(50))
    new_status = db.Column(db.String(50))
    reason = db.Column(db.Text, nullable=False)
    actor = db.Column(db.String(100), nullable=False)
    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(150))
    dprt = db.Column(db.String(150))
    tingkat = db.Column(db.String(50))
    details_json = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())


class DeletionRequest(db.Model):
    __tablename__ = "deletion_requests"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    member_nik = db.Column(db.String(50), nullable=False)
    member_name = db.Column(db.String(255), nullable=False)
    dpd = db.Column(db.String(100), nullable=False)
    dpc = db.Column(db.String(100), nullable=False)
    dprt = db.Column(db.String(100), nullable=False)
    requested_by = db.Column(db.String(100), nullable=False)
    requested_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default="PENDING", index=True)
    reviewed_by = db.Column(db.String(100))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    review_notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())


class AppUser(db.Model):
    __tablename__ = "app_users"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    member_nik = db.Column(db.String(50), index=True)
    nomor_ekta = db.Column(db.String(50))
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default="ADMIN_DPD", index=True)
    dpd_access = db.Column(db.String(100), default="ALL")
    dpc_access = db.Column(db.String(100), default="ALL")
    dprt_access = db.Column(db.String(100), default="ALL")
    jabatan = db.Column(db.String(150))
    delegated_for_ketua_nik = db.Column(db.String(50), index=True)
    is_active = db.Column(db.Boolean, default=True)
    token_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    last_seen_at = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SupportMessage(db.Model):
    __tablename__ = "support_messages"

    id = db.Column(db.String(50), primary_key=True)
    thread_id = db.Column(db.String(160), nullable=False, index=True)
    sender_nik = db.Column(db.String(100), nullable=False, index=True)
    sender_name = db.Column(db.String(255), nullable=False)
    sender_role = db.Column(db.String(50), nullable=False)
    sender_dpd = db.Column(db.String(100))
    sender_dpc = db.Column(db.String(100))
    sender_dprt = db.Column(db.String(100))
    sender_jabatan = db.Column(db.String(150))
    recipient_role = db.Column(db.String(50), nullable=False, default="SUPER_ADMIN")
    recipient_nik = db.Column(db.String(100), index=True)
    recipient_name = db.Column(db.String(255))
    category = db.Column(db.String(50), default="UMUM")
    message = db.Column(db.Text, nullable=False)
    attachment_url = db.Column(db.Text)
    is_read = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), index=True)


class InventoryItem(db.Model):
    """Data inventaris aset & perlengkapan fisik Gedung Kantor DPW NasDem Sulut (Lantai 1 s/d Lantai 5)."""

    __tablename__ = "inventory_items"

    id = db.Column(db.String(50), primary_key=True)
    kode_barang = db.Column(db.String(50), nullable=False, index=True)
    nama_barang = db.Column(db.String(255), nullable=False, index=True)
    kategori = db.Column(db.String(100), nullable=False, default="Furnitur & Mebel", index=True)
    lantai = db.Column(db.Integer, nullable=False, default=1, index=True)
    ruangan = db.Column(db.String(150), nullable=False, default="Ruang Utama", index=True)
    jumlah = db.Column(db.Integer, nullable=False, default=1)
    jumlah_baik = db.Column(db.Integer, nullable=False, default=1)
    jumlah_perbaikan = db.Column(db.Integer, nullable=False, default=0)
    jumlah_rusak = db.Column(db.Integer, nullable=False, default=0)
    satuan = db.Column(db.String(50), nullable=False, default="Unit")
    kondisi = db.Column(db.String(50), nullable=False, default="Baik", index=True)
    merk_spesifikasi = db.Column(db.String(255))
    keterangan = db.Column(db.Text)
    penanggung_jawab = db.Column(db.String(150))
    foto_url = db.Column(db.Text)
    diubah_oleh = db.Column(db.String(150))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


class PushSubscription(db.Model):
    """Langganan Web Push (PWA) terikat per user & perangkat untuk notifikasi chat privat."""

    __tablename__ = "push_subscriptions"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_key = db.Column(db.String(120), nullable=False, index=True)
    user_id = db.Column(db.String(100), nullable=True, index=True)
    endpoint = db.Column(db.Text, nullable=False, unique=True)
    p256dh = db.Column(db.Text, nullable=False)
    auth = db.Column(db.String(255), nullable=False)
    user_agent = db.Column(db.String(255))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


from app.models_finance import (  # noqa: E402, F401
    FinanceAutodebetHistory,
    FinanceDppRemittance,
    FinanceDuesPayment,
    FinanceLegislator,
    FinanceTariffRule,
    FinanceTransaction,
)
from app.models_ksn import (  # noqa: E402, F401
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


