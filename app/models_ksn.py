"""Model database relasional untuk modul Komisi Saksi NasDem (KSN), Surat Suara Dinamis, Tweak Count, dan Tracking TPS."""
import uuid

from sqlalchemy import func

from app.extensions import db


def _uuid_str() -> str:
    return str(uuid.uuid4())


class ElectionEvent(db.Model):
    """Periode / Event Pemilu (mis. Pemilu Legislatif 2029, Pilkada, Simulasi)."""

    __tablename__ = "election_events"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    nama = db.Column(db.String(200), nullable=False)
    tahun = db.Column(db.Integer, nullable=False, default=2024, index=True)
    jenis = db.Column(db.String(50), nullable=False, default="PILEG")  # PILEG | PILKADA | SIMULASI
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    catatan = db.Column(db.Text)
    created_by = db.Column(db.String(150))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ElectionDapil(db.Model):
    """Master Daerah Pemilihan (Dapil) dinamis untuk DPR RI, DPRD Provinsi, dan DPRD Kab/Kota."""

    __tablename__ = "election_dapils"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    level = db.Column(db.String(30), nullable=False, index=True)  # DPR_RI | DPRD_PROV | DPRD_KABKOTA
    kode_dapil = db.Column(db.String(50))
    nama_dapil = db.Column(db.String(150), nullable=False)
    dpd_induk = db.Column(db.String(100), default="ALL", index=True)
    kuota_kursi = db.Column(db.Integer, nullable=False, default=1)
    urutan = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    areas = db.relationship(
        "ElectionDapilArea",
        back_populates="dapil",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="select",
    )


class ElectionDapilArea(db.Model):
    """Pemetaan cakupan Kab/Kota (DPD) dan Kecamatan (DPC) ke suatu Dapil."""

    __tablename__ = "election_dapil_areas"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    dapil_id = db.Column(
        db.String(50),
        db.ForeignKey("election_dapils.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(100), nullable=False, default="ALL", index=True)

    dapil = db.relationship("ElectionDapil", back_populates="areas")


class TpsLocation(db.Model):
    """Master TPS dinamis per Desa/Kelurahan (DPRt) pada suatu periode pemilu."""

    __tablename__ = "tps_locations"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dpd = db.Column(db.String(100), nullable=False, index=True)
    dpc = db.Column(db.String(100), nullable=False, index=True)
    dprt = db.Column(db.String(100), nullable=False, index=True)
    nomor_tps = db.Column(db.String(20), nullable=False)
    jenis_tps = db.Column(db.String(30), nullable=False, default="REGULER")  # REGULER | LOKSUS
    jumlah_dpt = db.Column(db.Integer, nullable=False, default=300)
    alamat = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        db.UniqueConstraint("event_id", "dpd", "dpc", "dprt", "nomor_tps", name="uq_tps_event_wilayah_no"),
        db.Index("idx_tps_wilayah", "event_id", "dpd", "dpc", "dprt"),
    )


class KsnWitnessAssignment(db.Model):
    """Penugasan pengurus Komisi Saksi NasDem (KSN) & Saksi TPS."""

    __tablename__ = "ksn_witness_assignments"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tps_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_locations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    member_nik = db.Column(db.String(50), nullable=True, index=True)
    nama_lengkap = db.Column(db.String(255), nullable=False)
    nomor_hp = db.Column(db.String(50))
    dpd = db.Column(db.String(100), nullable=False, default="ALL", index=True)
    dpc = db.Column(db.String(100), nullable=False, default="ALL", index=True)
    dprt = db.Column(db.String(100), nullable=False, default="ALL", index=True)
    tingkat_ksn = db.Column(db.String(30), nullable=False, default="TPS")  # DPW | DPD | DPC | DPRT | TPS
    jabatan_ksn = db.Column(db.String(100), nullable=False, default="Saksi TPS")
    nomor_mandat = db.Column(db.String(100))
    status_bimtek = db.Column(db.String(40), nullable=False, default="Belum Bimtek")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ElectionParty(db.Model):
    """Master Partai Politik peserta surat suara."""

    __tablename__ = "election_parties"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    nomor_urut = db.Column(db.Integer, nullable=False)
    nama_partai = db.Column(db.String(200), nullable=False)
    singkatan = db.Column(db.String(50), nullable=False)
    warna_hex = db.Column(db.String(20), nullable=False, default="#1A3282")
    logo_url = db.Column(db.Text)
    is_nasdem = db.Column(db.Boolean, nullable=False, default=False, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ElectionCandidate(db.Model):
    """Daftar Caleg dinamis per Partai Politik & Dapil (jumlah caleg bebas diatur per Dapil)."""

    __tablename__ = "election_candidates"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dapil_id = db.Column(
        db.String(50),
        db.ForeignKey("election_dapils.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    party_id = db.Column(
        db.String(50),
        db.ForeignKey("election_parties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    nomor_urut = db.Column(db.Integer, nullable=False)
    nama_caleg = db.Column(db.String(255), nullable=False)
    jenis_kelamin = db.Column(db.String(20), nullable=False, default="L")
    member_nik = db.Column(db.String(50), nullable=True, index=True)
    foto_url = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TpsBallotSubmission(db.Model):
    """Header hasil rekapitulasi suara 1 TPS untuk 1 Tingkatan Surat Suara (DPR RI / DPRD Prov / DPRD Kab-Kota)."""

    __tablename__ = "tps_ballot_submissions"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    event_id = db.Column(
        db.String(50),
        db.ForeignKey("election_events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tps_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_locations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dapil_id = db.Column(
        db.String(50),
        db.ForeignKey("election_dapils.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    level = db.Column(db.String(30), nullable=False, index=True)  # DPR_RI | DPRD_PROV | DPRD_KABKOTA
    pengguna_hak_pilih = db.Column(db.Integer, nullable=False, default=0)
    suara_sah = db.Column(db.Integer, nullable=False, default=0)
    suara_tidak_sah = db.Column(db.Integer, nullable=False, default=0)
    catatan = db.Column(db.Text)
    status = db.Column(db.String(30), nullable=False, default="SUBMITTED", index=True)  # DRAFT | SUBMITTED | VERIFIED
    submitted_by_nik = db.Column(db.String(50))
    submitted_by_name = db.Column(db.String(150))
    verified_by_nik = db.Column(db.String(50))
    verified_by_name = db.Column(db.String(150))
    verified_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        db.UniqueConstraint("tps_id", "level", name="uq_submission_tps_level"),
    )


class TpsPartyVote(db.Model):
    """Perolehan suara coblos Partai saja di satu TPS."""

    __tablename__ = "tps_party_votes"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    submission_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_ballot_submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    party_id = db.Column(
        db.String(50),
        db.ForeignKey("election_parties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    jumlah_suara = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint("submission_id", "party_id", name="uq_sub_party_vote"),
    )


class TpsCandidateVote(db.Model):
    """Perolehan suara masing-masing Caleg di satu TPS."""

    __tablename__ = "tps_candidate_votes"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    submission_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_ballot_submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    party_id = db.Column(
        db.String(50),
        db.ForeignKey("election_parties.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    candidate_id = db.Column(
        db.String(50),
        db.ForeignKey("election_candidates.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    jumlah_suara = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint("submission_id", "candidate_id", name="uq_sub_candidate_vote"),
    )


class TpsEvidencePhoto(db.Model):
    """Dokumentasi foto C.Hasil / C1 Plano / BA hasil suara TPS yang diupload pengurus KSN."""

    __tablename__ = "tps_evidence_photos"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    submission_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_ballot_submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tps_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_locations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    level = db.Column(db.String(30), nullable=False)
    tipe_dokumen = db.Column(db.String(50), nullable=False, default="C_HASIL_PLANO")
    halaman_ke = db.Column(db.Integer, nullable=False, default=1)
    image_url = db.Column(db.Text, nullable=False)
    catatan = db.Column(db.Text)
    uploaded_by_nik = db.Column(db.String(50))
    uploaded_by_name = db.Column(db.String(150))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())


class KsnVoteAuditLog(db.Model):
    """Riwayat tweak/perubahan suara TPS agar koreksi angka transparan dan dapat diaudit."""

    __tablename__ = "ksn_vote_audit_logs"

    id = db.Column(db.String(50), primary_key=True, default=_uuid_str)
    submission_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_ballot_submissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tps_id = db.Column(
        db.String(50),
        db.ForeignKey("tps_locations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_type = db.Column(db.String(30), nullable=False)  # PARTAI | CALEG | REKAP | STATUS
    target_label = db.Column(db.String(200), nullable=False)
    old_value = db.Column(db.String(100))
    new_value = db.Column(db.String(100))
    reason = db.Column(db.Text)
    actor_nik = db.Column(db.String(50))
    actor_name = db.Column(db.String(150))
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now(), index=True)
