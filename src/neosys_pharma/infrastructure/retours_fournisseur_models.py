"""Journal additif des retours fournisseur P7 et de leurs régularisations."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
                        Index, JSON, Numeric, String, Text, UniqueConstraint, Uuid, func, text)
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class RetourFournisseurModel(Base):
    __tablename__ = "p7_retours_fournisseur"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p7_return_reference"),
        UniqueConstraint("id_retour", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_return_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_idempotency"),
        ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p7_return_order_scope"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_return_site_scope"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p7_return_supplier_scope"),
        ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p7_return_import_scope"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_creator_scope"),
        CheckConstraint("statut IN ('BROUILLON','VALIDE','EXPEDIE','CONFIRME_PHYSIQUEMENT','ACCEPTE','REFUSE','CLOTURE','ANNULE')", name="ck_p7_return_status"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p7_return_supply_mode"),
        CheckConstraint("revision > 0 AND length(trim(reference)) > 0", name="ck_p7_return_revision_reference"),
        Index("ix_p7_return_org_site_status", "organisation_id", "site_id", "statut"),
        Index("ix_p7_return_order", "organisation_id", "commande_id"),
    )
    id_retour: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    dossier_id: Mapped[UUID | None] = mapped_column(Uuid)
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False)
    reference: Mapped[str] = mapped_column(String(80), nullable=False)
    statut: Mapped[str] = mapped_column(String(32), nullable=False, default="BROUILLON", server_default="BROUILLON")
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    motif_general: Mapped[str | None] = mapped_column(Text)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())


class LigneRetourFournisseurModel(Base):
    __tablename__ = "p7_lignes_retour_fournisseur"
    __table_args__ = (
        UniqueConstraint("id_ligne_retour", "retour_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_return_line_scope"),
        UniqueConstraint("retour_id", "detail_reception_id", name="uq_p7_return_detail_once"),
        ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_line_header_scope"),
        ForeignKeyConstraint(["detail_reception_id", "organisation_id", "bon_reception_id"], ["p7_details_lots_reception.id_detail", "p7_details_lots_reception.organisation_id", "p7_details_lots_reception.bon_id"], name="fk_p7_return_line_confirmed_receipt_detail"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p7_return_line_p6_scope"),
        ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p7_return_line_lot_scope"),
        CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_stock > 0 AND quantite_payante + quantite_gratuite > 0", name="ck_p7_return_line_quantities"),
        CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_return_line_conversion"),
        CheckConstraint("motif IN ('ERREUR_LIVRAISON','ENDOMMAGE','NON_CONFORMITE','PEREMPTION','AUTRE')", name="ck_p7_return_line_reason"),
        CheckConstraint("motif <> 'AUTRE' OR length(trim(coalesce(motif_detail,''))) > 0", name="ck_p7_return_line_other_reason"),
        Index("ix_p7_return_line_source", "organisation_id", "bon_reception_id", "detail_reception_id"),
    )
    id_ligne_retour: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    bon_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    detail_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    lot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite_payante: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_stock: Mapped[int] = mapped_column(BigInteger, nullable=False)
    facteur_numerateur: Mapped[int] = mapped_column(BigInteger, nullable=False)
    facteur_denominateur: Mapped[int] = mapped_column(BigInteger, nullable=False)
    motif: Mapped[str] = mapped_column(String(32), nullable=False)
    motif_detail: Mapped[str | None] = mapped_column(Text)


class EvenementRetourFournisseurModel(Base):
    __tablename__ = "p7_evenements_retour_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_event_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_event_actor_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_event_idempotency"),
        CheckConstraint("action IN ('CREATION','VALIDATION','EXPEDITION','CONFIRMATION_PHYSIQUE','DECISION_FOURNISSEUR','CLOTURE','ANNULATION','REGULARISATION','JUSTIFICATIF_AJOUTE')", name="ck_p7_return_event_action"),
        Index("ix_p7_return_event_history", "organisation_id", "site_id", "retour_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    avant: Mapped[str | None] = mapped_column(String(32))
    apres: Mapped[str] = mapped_column(String(32), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class MouvementRetourFournisseurModel(Base):
    __tablename__ = "p7_mouvements_retour_fournisseur"
    __table_args__ = (
        UniqueConstraint("ligne_retour_id", name="uq_p7_return_line_stock_movement_once"),
        UniqueConstraint("mouvement_id", name="uq_p7_return_stock_movement_once"),
        ForeignKeyConstraint(["ligne_retour_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_lignes_retour_fournisseur.id_ligne_retour", "p7_lignes_retour_fournisseur.retour_id", "p7_lignes_retour_fournisseur.organisation_id", "p7_lignes_retour_fournisseur.site_id", "p7_lignes_retour_fournisseur.fournisseur_id"], name="fk_p7_return_movement_line_scope"),
        ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p7_return_stock_movement"),
    )
    id_liaison: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    ligne_retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    mouvement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class JustificatifRetourFournisseurModel(Base):
    __tablename__ = "p7_justificatifs_retour_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_evidence_scope"),
        ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_evidence_actor"),
        UniqueConstraint("retour_id", "sha256", name="uq_p7_return_evidence_hash"),
        CheckConstraint("length(sha256)=64 AND taille_octets > 0 AND taille_octets <= 20971520", name="ck_p7_return_evidence_integrity_size"),
        CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p7_return_evidence_media"),
        CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_p7_return_evidence_storage_key"),
        Index("ix_p7_return_evidence_scope", "organisation_id", "site_id", "retour_id"),
    )
    id_justificatif: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(80), nullable=False)
    taille_octets: Mapped[int] = mapped_column(BigInteger, nullable=False)
    nom_fichier: Mapped[str] = mapped_column(String(255), nullable=False)
    cle_stockage_prive: Mapped[str] = mapped_column(String(500), nullable=False)
    ajoute_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ajoute_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class RegularisationRetourFournisseurModel(Base):
    """Append-only commercial outcomes; never writes or fakes a P8 payment."""
    __tablename__ = "p7_regularisations_retour_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_settlement_scope"),
        ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p7_return_settlement_invoice_scope"),
        ForeignKeyConstraint(["regularisation_origine_id"], ["p7_regularisations_retour_fournisseur.id_regularisation"], name="fk_p7_return_settlement_reversal"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_return_settlement_currency"),
        ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_settlement_actor_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_settlement_idempotency"),
        UniqueConstraint("regularisation_origine_id", name="uq_p7_return_settlement_reversal_once"),
        CheckConstraint("type_regularisation IN ('AVOIR','REMBOURSEMENT_DECLARE','REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE','ACCORD_COMMERCIAL','ANNULATION_REGULARISATION')", name="ck_p7_return_settlement_type"),
        CheckConstraint("(montant IS NULL AND devise IS NULL) OR (montant > 0 AND length(devise)=3 AND devise=upper(devise))", name="ck_p7_return_settlement_amount_currency"),
        CheckConstraint("type_regularisation NOT IN ('AVOIR','REMBOURSEMENT_DECLARE') OR montant IS NOT NULL", name="ck_p7_return_settlement_amount_required"),
        CheckConstraint("(type_regularisation='ANNULATION_REGULARISATION' AND regularisation_origine_id IS NOT NULL AND montant IS NULL AND facture_id IS NULL) OR (type_regularisation<>'ANNULATION_REGULARISATION' AND regularisation_origine_id IS NULL)", name="ck_p7_return_settlement_reversal_shape"),
        CheckConstraint("length(trim(motif)) > 0", name="ck_p7_return_settlement_reason"),
        Index("ix_p7_return_settlement_scope", "organisation_id", "site_id", "retour_id", "cree_le"),
        UniqueConstraint("id_regularisation", "retour_id", "organisation_id", "site_id", "fournisseur_id",
                         name="uq_p7_return_settlement_full_scope"),
    )
    id_regularisation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    type_regularisation: Mapped[str] = mapped_column(String(32), nullable=False)
    facture_id: Mapped[UUID | None] = mapped_column(Uuid)
    regularisation_origine_id: Mapped[UUID | None] = mapped_column(Uuid)
    reference_document: Mapped[str | None] = mapped_column(String(160))
    montant: Mapped[object | None] = mapped_column(Numeric(20, 4))
    devise: Mapped[str | None] = mapped_column(String(3))
    motif: Mapped[str] = mapped_column(Text, nullable=False)
    justificatif: Mapped[dict | None] = mapped_column(JSON)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    cree_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


class AffectationRegularisationRetourModel(Base):
    """Append-only allocation/cancellation ledger from a P7 settlement to return lines."""
    __tablename__ = "p7_affectations_regularisation_retour"
    __table_args__ = (
        UniqueConstraint("id_affectation", "retour_id", "organisation_id", "site_id", "fournisseur_id",
                         name="uq_p7_return_settlement_allocation_scope"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_settlement_allocation_idem"),
        UniqueConstraint("affectation_origine_id", name="uq_p7_return_settlement_allocation_reversal_once"),
        ForeignKeyConstraint(["regularisation_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"],
                             ["p7_regularisations_retour_fournisseur.id_regularisation", "p7_regularisations_retour_fournisseur.retour_id", "p7_regularisations_retour_fournisseur.organisation_id", "p7_regularisations_retour_fournisseur.site_id", "p7_regularisations_retour_fournisseur.fournisseur_id"],
                             name="fk_p7_return_allocation_origin_scope"),
        ForeignKeyConstraint(["ligne_retour_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"],
                             ["p7_lignes_retour_fournisseur.id_ligne_retour", "p7_lignes_retour_fournisseur.retour_id", "p7_lignes_retour_fournisseur.organisation_id", "p7_lignes_retour_fournisseur.site_id", "p7_lignes_retour_fournisseur.fournisseur_id"],
                             name="fk_p7_return_allocation_line_scope"),
        ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"],
                             ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"],
                             name="fk_p7_return_allocation_invoice_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p7_return_allocation_actor_scope"),
        ForeignKeyConstraint(["affectation_origine_id"], ["p7_affectations_regularisation_retour.id_affectation"],
                             name="fk_p7_return_allocation_reversal"),
        ForeignKeyConstraint(["justificatif_id"], ["p7_justificatifs_retour_fournisseur.id_justificatif"],
                             name="fk_p7_return_allocation_evidence"),
        ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_return_allocation_currency"),
        CheckConstraint("type_evenement IN ('AFFECTATION','ANNULATION')", name="ck_p7_return_allocation_event"),
        CheckConstraint("nature_snapshot IN ('AVOIR','REMBOURSEMENT_DECLARE','REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE','ACCORD_COMMERCIAL')", name="ck_p7_return_allocation_nature"),
        CheckConstraint("(montant IS NULL AND devise IS NULL) OR (montant > 0 AND length(devise)=3 AND devise=upper(devise))", name="ck_p7_return_allocation_amount_currency"),
        CheckConstraint("(quantite_payante IS NULL AND quantite_gratuite IS NULL) OR (quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_payante + quantite_gratuite > 0)", name="ck_p7_return_allocation_quantities"),
        CheckConstraint("(type_evenement='AFFECTATION' AND affectation_origine_id IS NULL AND length(trim(motif))>0 AND (montant IS NOT NULL OR quantite_payante IS NOT NULL OR quantite_gratuite IS NOT NULL)) OR (type_evenement='ANNULATION' AND affectation_origine_id IS NOT NULL AND montant IS NULL AND devise IS NULL AND quantite_payante IS NULL AND quantite_gratuite IS NULL AND length(trim(motif))>0)", name="ck_p7_return_allocation_event_shape"),
        CheckConstraint("(nature_snapshot NOT IN ('AVOIR','REMBOURSEMENT_DECLARE') OR (montant IS NOT NULL AND quantite_payante IS NULL AND quantite_gratuite IS NULL)) AND (nature_snapshot NOT IN ('REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE') OR (montant IS NULL AND (quantite_payante IS NOT NULL OR quantite_gratuite IS NOT NULL)))", name="ck_p7_return_allocation_nature_shape"),
        Index("ix_p7_return_allocation_line", "organisation_id", "retour_id", "ligne_retour_id"),
        Index("ix_p7_return_allocation_origin", "organisation_id", "regularisation_id"),
    )
    id_affectation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    ligne_retour_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    regularisation_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    type_evenement: Mapped[str] = mapped_column(String(16), nullable=False)
    nature_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    affectation_origine_id: Mapped[UUID | None] = mapped_column(Uuid)
    montant: Mapped[object | None] = mapped_column(Numeric(20, 4))
    devise: Mapped[str | None] = mapped_column(String(3))
    quantite_payante: Mapped[int | None] = mapped_column(BigInteger)
    quantite_gratuite: Mapped[int | None] = mapped_column(BigInteger)
    facture_id: Mapped[UUID | None] = mapped_column(Uuid)
    justificatif_id: Mapped[UUID | None] = mapped_column(Uuid)
    reference_document: Mapped[str | None] = mapped_column(String(160))
    chevauchement_justifie: Mapped[bool] = mapped_column(default=False, server_default="false", nullable=False)
    motif: Mapped[str] = mapped_column(Text, nullable=False)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
