"""Persistance versionnée des frais P8, justificatifs et liens futurs de traçabilité."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
                        ForeignKeyConstraint, Index, JSON, Numeric, String,
                        UniqueConstraint, Uuid, func, text)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class FraisImportModel(Base):
    __tablename__ = "p8_frais_import"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p8_frais_org_reference"),
        UniqueConstraint("id_frais", "organisation_id", "site_id", "dossier_id", name="uq_p8_frais_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_frais_idempotency"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"],
                             ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"],
                             name="fk_p8_frais_dossier_scope"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"],
                             ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"],
                             name="fk_p8_frais_supplier_scope"),
        ForeignKeyConstraint(["commande_id", "organisation_id"],
                             ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"],
                             name="fk_p8_frais_order_scope"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"],
                             ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"],
                             name="fk_p8_frais_order_line_scope"),
        ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"],
                             ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"],
                             name="fk_p8_frais_expedition_scope"),
        ForeignKeyConstraint(["cree_par", "organisation_id"],
                             ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_frais_creator_scope"),
        CheckConstraint("categorie IN ('TRANSPORT','ASSURANCE','DOUANE','TRANSIT','MANUTENTION','AUTRE')", name="ck_p8_frais_category"),
        CheckConstraint("classification IN ('SPECIFIQUE','COMMUN')", name="ck_p8_frais_classification"),
        CheckConstraint("(classification='SPECIFIQUE' AND commande_id IS NOT NULL AND ligne_commande_id IS NOT NULL AND expedition_id IS NULL AND portee_commune IS NULL AND base_ventilation IS NULL) OR (classification='COMMUN' AND ligne_commande_id IS NULL AND base_ventilation IN ('VALEUR_ACHAT','POIDS','VOLUME','QUANTITE','INCONNUE') AND ((portee_commune='DOSSIER' AND fournisseur_id IS NULL AND commande_id IS NULL AND expedition_id IS NULL) OR (portee_commune='FOURNISSEUR' AND fournisseur_id IS NOT NULL AND commande_id IS NULL AND expedition_id IS NULL) OR (portee_commune='COMMANDE' AND fournisseur_id IS NULL AND commande_id IS NOT NULL AND expedition_id IS NULL) OR (portee_commune='EXPEDITION' AND fournisseur_id IS NULL AND commande_id IS NULL AND expedition_id IS NOT NULL)))", name="ck_p8_frais_scope_kind"),
        CheckConstraint("portee_commune <> 'FOURNISSEUR' OR fournisseur_id IS NOT NULL", name="ck_p8_frais_supplier_scope"),
        CheckConstraint("portee_commune <> 'COMMANDE' OR commande_id IS NOT NULL", name="ck_p8_frais_order_scope"),
        CheckConstraint("portee_commune <> 'EXPEDITION' OR expedition_id IS NOT NULL", name="ck_p8_frais_expedition_scope"),
        Index("ix_p8_frais_scope", "organisation_id", "site_id", "dossier_id", "categorie"),
    )
    id_frais: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reference: Mapped[str] = mapped_column(String(80), nullable=False)
    categorie: Mapped[str] = mapped_column(String(20), nullable=False)
    classification: Mapped[str] = mapped_column(String(12), nullable=False)
    portee_commune: Mapped[str | None] = mapped_column(String(16))
    base_ventilation: Mapped[str | None] = mapped_column(String(20))
    fournisseur_id: Mapped[UUID | None] = mapped_column(Uuid)
    commande_id: Mapped[UUID | None] = mapped_column(Uuid)
    ligne_commande_id: Mapped[UUID | None] = mapped_column(Uuid)
    expedition_id: Mapped[UUID | None] = mapped_column(Uuid)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class VersionFraisImportModel(Base):
    __tablename__ = "p8_frais_import_versions"
    __table_args__ = (
        UniqueConstraint("id_version", "organisation_id", "site_id", "dossier_id", "frais_id", name="uq_p8_frais_version_scope"),
        UniqueConstraint("frais_id", "revision", name="uq_p8_frais_revision"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_frais_version_idempotency"),
        ForeignKeyConstraint(["frais_id", "organisation_id", "site_id", "dossier_id"],
                             ["p8_frais_import.id_frais", "p8_frais_import.organisation_id", "p8_frais_import.site_id", "p8_frais_import.dossier_id"],
                             name="fk_p8_frais_version_root_scope"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_frais_version_currency"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_version_actor_scope"),
        CheckConstraint("montant > 0", name="ck_p8_frais_version_positive_amount"),
        CheckConstraint("length(devise)=3 AND devise=upper(devise)", name="ck_p8_frais_version_currency"),
        CheckConstraint("statut IN ('ESTIME','ENGAGE','JUSTIFIE','ANNULE')", name="ck_p8_frais_version_status"),
        CheckConstraint("nature_version IN ('CREATION','TRANSITION','CORRECTION')", name="ck_p8_frais_version_kind"),
        CheckConstraint("revision > 0", name="ck_p8_frais_version_revision"),
        CheckConstraint("length(trim(beneficiaire_paiement)) > 0", name="ck_p8_frais_beneficiary"),
        CheckConstraint("motif IS NULL OR length(trim(motif)) > 0", name="ck_p8_frais_reason"),
        CheckConstraint("base_ventilation IS NULL OR base_ventilation IN ('VALEUR_ACHAT','POIDS','VOLUME','QUANTITE','INCONNUE')", name="ck_p8_frais_version_base"),
        Index("ix_p8_frais_version_latest", "organisation_id", "site_id", "dossier_id", "frais_id", "revision"),
        Index("ix_p8_frais_version_status", "organisation_id", "site_id", "dossier_id", "statut", "devise"),
    )
    id_version: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    frais_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    nature_version: Mapped[str] = mapped_column(String(12), nullable=False)
    montant: Mapped[object] = mapped_column(Numeric(20, 4), nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    date_frais: Mapped[object] = mapped_column(Date, nullable=False)
    beneficiaire_paiement: Mapped[str] = mapped_column(String(200), nullable=False)
    reference_document: Mapped[str | None] = mapped_column(String(200))
    statut: Mapped[str] = mapped_column(String(12), nullable=False)
    base_ventilation: Mapped[str | None] = mapped_column(String(20))
    provenance: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    motif: Mapped[str | None] = mapped_column(String(2000))
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class QualificationFraisImportModel(Base):
    """Décisions immuables liées à une version et à un périmètre de frais."""
    __tablename__ = "p8_qualifications_frais_import"
    __table_args__ = (
        UniqueConstraint("id_version", "cle_portee", "revision", name="uq_p8_fee_qualification_revision"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_fee_qualification_idempotency"),
        ForeignKeyConstraint(["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"],
                             ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"],
                             name="fk_p8_fee_qualification_version_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"],
                             ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p8_fee_qualification_actor_scope"),
        CheckConstraint("portee IN ('FRAIS','COMPOSANTE_FISCALE')", name="ck_p8_fee_qualification_scope"),
        CheckConstraint("decision IN ('INCORPORABLE','NON_INCORPORABLE','A_DETERMINER')", name="ck_p8_fee_qualification_decision"),
        CheckConstraint("traitement_fiscal IN ('NON_APPLICABLE','RECUPERABLE','NON_RECUPERABLE','INDETERMINEE')", name="ck_p8_fee_qualification_tax"),
        CheckConstraint("nature_decision IN ('DECISION','CORRECTION')", name="ck_p8_fee_qualification_kind"),
        CheckConstraint("revision > 0 AND length(trim(motif)) > 0", name="ck_p8_fee_qualification_revision_reason"),
        CheckConstraint("length(devise)=3 AND devise=upper(devise)", name="ck_p8_fee_qualification_currency"),
        CheckConstraint("(portee='FRAIS' AND cle_portee='FRAIS' AND reference_composante IS NULL AND montant_composante IS NULL) OR (portee='COMPOSANTE_FISCALE' AND cle_portee<>'FRAIS' AND length(trim(reference_composante))>0 AND montant_composante>0 AND traitement_fiscal<>'NON_APPLICABLE')", name="ck_p8_fee_qualification_component"),
        CheckConstraint("traitement_fiscal <> 'RECUPERABLE' OR decision='NON_INCORPORABLE'", name="ck_p8_fee_qualification_recoverable_excluded"),
        CheckConstraint("traitement_fiscal <> 'INDETERMINEE' OR decision<>'INCORPORABLE'", name="ck_p8_fee_qualification_undetermined_blocked"),
        Index("ix_p8_fee_qualification_current", "organisation_id", "site_id", "dossier_id", "frais_id", "id_version", "cle_portee", "revision"),
    )
    id_qualification: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    frais_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    id_version: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    portee: Mapped[str] = mapped_column(String(20), nullable=False)
    cle_portee: Mapped[str] = mapped_column(String(128), nullable=False)
    reference_composante: Mapped[str | None] = mapped_column(String(120))
    montant_composante: Mapped[object | None] = mapped_column(Numeric(20, 4))
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    traitement_fiscal: Mapped[str] = mapped_column(String(24), nullable=False)
    motif: Mapped[str] = mapped_column(String(2000), nullable=False)
    provenance_document: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    nature_decision: Mapped[str] = mapped_column(String(12), nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class JustificatifFraisImportModel(Base):
    __tablename__ = "p8_justificatifs_frais_import"
    __table_args__ = (
        UniqueConstraint("frais_id", "sha256", name="uq_p8_frais_evidence_hash"),
        ForeignKeyConstraint(["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"],
                             ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"],
                             name="fk_p8_frais_evidence_version_scope"),
        ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_evidence_actor_scope"),
        CheckConstraint("length(sha256)=64", name="ck_p8_frais_evidence_sha"),
        CheckConstraint("taille_octets>0 AND taille_octets<=20971520", name="ck_p8_frais_evidence_size"),
        CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p8_frais_evidence_media"),
        Index("ix_p8_frais_evidence_scope", "organisation_id", "site_id", "dossier_id", "frais_id"),
    )
    id_justificatif: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    frais_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    id_version: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(80), nullable=False)
    taille_octets: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cle_stockage_prive: Mapped[str] = mapped_column(String(500), nullable=False)
    depose_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    depose_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class ConversionFraisImportModel(Base):
    __tablename__ = "p8_conversions_frais_import"
    __table_args__ = (
        UniqueConstraint("id_version", name="uq_p8_frais_version_conversion_once"),
        ForeignKeyConstraint(["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"],
                             ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"],
                             name="fk_p8_frais_conversion_version_scope"),
        ForeignKeyConstraint(["snapshot_conversion_id"], ["p1_snapshots_conversion.id"], name="fk_p8_frais_conversion_p1_snapshot"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_conversion_actor_scope"),
        Index("ix_p8_frais_conversion_scope", "organisation_id", "site_id", "dossier_id", "frais_id"),
    )
    id_conversion: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    frais_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    id_version: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    snapshot_conversion_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class CibleVentilationFraisImportModel(Base):
    """Références de traçabilité prêtes pour un futur moteur; aucune quote-part ici."""
    __tablename__ = "p8_frais_import_cibles_ventilation"
    __table_args__ = (
        UniqueConstraint("id_cible", "organisation_id", "site_id", "dossier_id", name="uq_p8_frais_target_scope"),
        ForeignKeyConstraint(["frais_id", "organisation_id", "site_id", "dossier_id"],
                             ["p8_frais_import.id_frais", "p8_frais_import.organisation_id", "p8_frais_import.site_id", "p8_frais_import.dossier_id"],
                             name="fk_p8_frais_target_root_scope"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p8_frais_target_p6_line"),
        ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p8_frais_target_p7_line"),
        ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p8_frais_target_p3_layer"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_target_actor_scope"),
        CheckConstraint("(CASE WHEN ligne_commande_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN ligne_reception_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN couche_id IS NOT NULL THEN 1 ELSE 0 END) = 1", name="ck_p8_frais_target_one_reference"),
        CheckConstraint("(type_cible='P6' AND ligne_commande_id IS NOT NULL AND ligne_reception_id IS NULL AND bon_id IS NULL AND couche_id IS NULL) OR (type_cible='P7' AND ligne_commande_id IS NULL AND ligne_reception_id IS NOT NULL AND bon_id IS NOT NULL AND couche_id IS NULL) OR (type_cible='P3' AND ligne_commande_id IS NULL AND ligne_reception_id IS NULL AND bon_id IS NULL AND couche_id IS NOT NULL)", name="ck_p8_frais_target_type_reference"),
        Index("ix_p8_frais_target_fee", "organisation_id", "site_id", "dossier_id", "frais_id"),
        Index("uq_p8_frais_target_p6_once", "organisation_id", "frais_id", "ligne_commande_id",
              unique=True, postgresql_where=text("type_cible='P6'"), sqlite_where=text("type_cible='P6'")),
        Index("uq_p8_frais_target_p7_once", "organisation_id", "frais_id", "ligne_reception_id", "bon_id",
              unique=True, postgresql_where=text("type_cible='P7'"), sqlite_where=text("type_cible='P7'")),
        Index("uq_p8_frais_target_p3_once", "organisation_id", "frais_id", "couche_id",
              unique=True, postgresql_where=text("type_cible='P3'"), sqlite_where=text("type_cible='P3'")),
    )
    id_cible: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    frais_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    type_cible: Mapped[str] = mapped_column(String(16), nullable=False)
    ligne_commande_id: Mapped[UUID | None] = mapped_column(Uuid)
    ligne_reception_id: Mapped[UUID | None] = mapped_column(Uuid)
    bon_id: Mapped[UUID | None] = mapped_column(Uuid)
    couche_id: Mapped[UUID | None] = mapped_column(Uuid)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
