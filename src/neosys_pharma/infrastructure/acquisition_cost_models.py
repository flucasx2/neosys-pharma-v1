"""Couche de coût d'acquisition issue exclusivement des réceptions P7 confirmées."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, JSON, Numeric, SmallInteger, String, UniqueConstraint, Uuid, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class CoucheAcquisitionModel(Base):
    __tablename__ = "p3_couches_acquisition"
    __table_args__ = (
        UniqueConstraint("id_couche", "organisation_id", name="uq_p3_couche_org"),
        UniqueConstraint("ligne_reception_id", "organisation_id", name="uq_p3_couche_reception_line"),
        ForeignKeyConstraint(
            ["ligne_reception_id", "organisation_id", "bon_id"],
            ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"],
            name="fk_p3_couche_reception_line_scope",
        ),
        ForeignKeyConstraint(
            ["bon_id", "organisation_id", "site_id"],
            ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"],
            name="fk_p3_couche_bon_site_scope",
        ),
        ForeignKeyConstraint(
            ["ligne_commande_id", "organisation_id"],
            ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"],
            name="fk_p3_couche_p6_line_scope",
        ),
        ForeignKeyConstraint(
            ["produit_id", "organisation_id"],
            ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"],
            name="fk_p3_couche_product_scope",
        ),
        ForeignKeyConstraint(
            ["conditionnement_id", "produit_id", "organisation_id"],
            ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"],
            name="fk_p3_couche_pack_product_scope",
        ),
        CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_stock > 0 AND facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p3_couche_quantities"),
        CheckConstraint("statut_cout IN ('CONNU','INCONNU')", name="ck_p3_couche_cost_status"),
        CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p3_couche_price_basis"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p3_couche_supply_mode"),
        CheckConstraint("prix_unitaire_source IS NULL OR prix_unitaire_source >= 0", name="ck_p3_couche_source_price"),
        CheckConstraint("(statut_cout = 'CONNU') = (prix_unitaire_source IS NOT NULL AND devise IS NOT NULL)", name="ck_p3_couche_known_cost_complete"),
        Index("ix_p3_couche_org_site_product", "organisation_id", "site_id", "produit_id"),
        Index("ix_p3_couche_p6_line", "organisation_id", "ligne_commande_id"),
    )

    id_couche: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    ligne_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    ligne_commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    # Quantités d'achat en conditionnement P6; quantite_stock correspond aux unités P3.
    quantite_payante: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    quantite_stock: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unite_stock: Mapped[str] = mapped_column(String(40), nullable=False)
    facteur_numerateur: Mapped[int] = mapped_column(BigInteger, nullable=False)
    facteur_denominateur: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prix_unitaire_source: Mapped[object | None] = mapped_column(Numeric(16, 4), nullable=True)
    devise: Mapped[str | None] = mapped_column(String(3), nullable=True)
    base_prix: Mapped[str] = mapped_column(String(16), nullable=False, server_default="NON_PRECISEE")
    statut_cout: Mapped[str] = mapped_column(String(12), nullable=False)
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False)
    provenance: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict, server_default=text("'{}'"))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))


class CoucheAcquisitionMouvementModel(Base):
    __tablename__ = "p3_couches_acquisition_mouvements"
    __table_args__ = (
        UniqueConstraint("detail_reception_id", "organisation_id", name="uq_p3_couche_movement_detail"),
        UniqueConstraint("mouvement_id", "organisation_id", name="uq_p3_couche_movement_stock_movement"),
        ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p3_couche_movement_layer_scope"),
        ForeignKeyConstraint(["detail_reception_id", "organisation_id", "bon_id"], ["p7_details_lots_reception.id_detail", "p7_details_lots_reception.organisation_id", "p7_details_lots_reception.bon_id"], name="fk_p3_couche_movement_detail_scope"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p3_couche_movement_site_scope"),
        ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p3_couche_movement_lot_scope"),
        ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p3_couche_movement_stock_movement"),
        CheckConstraint("quantite_stock > 0", name="ck_p3_couche_movement_quantity"),
        Index("ix_p3_couche_movement_scope", "organisation_id", "bon_id", "site_id"),
    )
    id_liaison: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    couche_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    detail_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    lot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    mouvement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite_stock: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))


class AffectationCoucheMouvementModel(Base):
    """Append-only provenance entries for a physical P3 movement allocation."""
    __tablename__ = "p3_affectations_couche_mouvement"
    __table_args__ = (
        UniqueConstraint("id_affectation", "organisation_id", name="uq_p3_layer_assignment_org"),
        UniqueConstraint("organisation_id", "cle_idempotence", "position",
                         name="uq_p3_layer_assignment_idempotency_position"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"],
                             name="fk_p3_layer_assignment_site_scope"),
        ForeignKeyConstraint(["stock_id", "organisation_id"], ["stock_emplacements.id", "stock_emplacements.organisation_id"],
                             name="fk_p3_layer_assignment_stock_scope"),
        ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"],
                             name="fk_p3_layer_assignment_lot_scope"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"],
                             name="fk_p3_layer_assignment_product_scope"),
        ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"],
                             name="fk_p3_layer_assignment_layer_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                             name="fk_p3_layer_assignment_actor_scope"),
        ForeignKeyConstraint(["affectation_origine_id", "organisation_id"],
                             ["p3_affectations_couche_mouvement.id_affectation", "p3_affectations_couche_mouvement.organisation_id"],
                             name="fk_p3_layer_assignment_reversal_scope"),
        ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"],
                             name="fk_p3_layer_assignment_movement"),
        CheckConstraint("quantite > 0", name="ck_p3_layer_assignment_quantity"),
        CheckConstraint("sens IN ('ENTREE','SORTIE')", name="ck_p3_layer_assignment_direction"),
        CheckConstraint("type_evenement IN ('AFFECTATION','CONTREPASSATION')", name="ck_p3_layer_assignment_event"),
        CheckConstraint("methode_provenance IN ('EXPLICITE','UNIVOQUE')", name="ck_p3_layer_assignment_provenance"),
        CheckConstraint("position >= 0 AND length(trim(cle_idempotence)) > 0 AND length(trim(reference_operation)) > 0",
                        name="ck_p3_layer_assignment_idempotency_operation"),
        CheckConstraint("(type_evenement='AFFECTATION' AND affectation_origine_id IS NULL) OR "
                        "(type_evenement='CONTREPASSATION' AND affectation_origine_id IS NOT NULL "
                        "AND COALESCE(length(trim(motif)),0) > 0)", name="ck_p3_layer_assignment_reversal_shape"),
        Index("ix_p3_layer_assignment_organisation_id", "organisation_id"),
        Index("ix_p3_layer_assignment_site_id", "site_id"),
        Index("ix_p3_layer_assignment_mouvement_id", "mouvement_id"),
        Index("ix_p3_layer_assignment_stock_id", "stock_id"),
        Index("ix_p3_layer_assignment_lot_id", "lot_id"),
        Index("ix_p3_layer_assignment_produit_id", "produit_id"),
        Index("ix_p3_layer_assignment_couche_id", "couche_id"),
        Index("ix_p3_layer_assignment_movement", "organisation_id", "site_id", "mouvement_id"),
        Index("ix_p3_layer_assignment_layer_stock", "organisation_id", "couche_id", "stock_id"),
        Index("ix_p3_layer_assignment_operation", "organisation_id", "reference_operation"),
    )

    id_affectation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    mouvement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    stock_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    lot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    produit_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    couche_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unite_stock: Mapped[str] = mapped_column(String(40), nullable=False)
    sens: Mapped[str] = mapped_column(String(8), nullable=False)
    nature_mouvement: Mapped[str] = mapped_column(String(40), nullable=False)
    methode_provenance: Mapped[str] = mapped_column(String(16), nullable=False)
    type_evenement: Mapped[str] = mapped_column(String(20), nullable=False, default="AFFECTATION", server_default="AFFECTATION")
    affectation_origine_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    reference_operation: Mapped[str] = mapped_column(String(200), nullable=False)
    motif: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))


class CorrectionCoucheAcquisitionModel(Base):
    __tablename__ = "p3_corrections_couche_acquisition"
    __table_args__ = (
        ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p3_cost_correction_layer_scope"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p3_cost_correction_actor_scope"),
        ForeignKeyConstraint(["correction_precedente_id", "organisation_id"], ["p3_corrections_couche_acquisition.id_correction", "p3_corrections_couche_acquisition.organisation_id"], name="fk_p3_cost_correction_previous_scope"),
        UniqueConstraint("id_correction", "organisation_id", name="uq_p3_cost_correction_org"),
        UniqueConstraint("couche_id", "revision", name="uq_p3_cost_correction_revision"),
        CheckConstraint("type_correction IN ('COUT_DOCUMENTE','COUT_CORRIGE','COUT_REQUALIFIE_INCONNU')", name="ck_p3_cost_correction_type"),
        CheckConstraint("statut_cout IN ('CONNU','INCONNU')", name="ck_p3_cost_correction_status"),
        CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p3_cost_correction_basis"),
        CheckConstraint("prix_unitaire_source IS NULL OR prix_unitaire_source >= 0", name="ck_p3_cost_correction_price"),
        CheckConstraint("(statut_cout = 'CONNU') = (prix_unitaire_source IS NOT NULL AND devise IS NOT NULL)", name="ck_p3_cost_correction_known_complete"),
        CheckConstraint("revision > 0", name="ck_p3_cost_correction_revision"),
        CheckConstraint("length(trim(justification)) > 0", name="ck_p3_cost_correction_reason"),
        Index("ix_p3_cost_correction_layer", "organisation_id", "couche_id", "revision"),
    )
    id_correction: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    couche_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    correction_precedente_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    type_correction: Mapped[str] = mapped_column(String(32), nullable=False)
    statut_cout: Mapped[str] = mapped_column(String(12), nullable=False)
    prix_unitaire_source: Mapped[object | None] = mapped_column(Numeric(16, 4), nullable=True)
    devise: Mapped[str | None] = mapped_column(String(3), nullable=True)
    base_prix: Mapped[str] = mapped_column(String(16), nullable=False)
    provenance: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict, server_default=text("'{}'"))
    justification: Mapped[str] = mapped_column(String(2000), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))


_APPEND_ONLY = """
CREATE OR REPLACE FUNCTION p3_acquisition_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P3 acquisition evidence is append-only'; END $$
"""
for _table in (CoucheAcquisitionModel.__table__, CoucheAcquisitionMouvementModel.__table__,
               AffectationCoucheMouvementModel.__table__, CorrectionCoucheAcquisitionModel.__table__):
    from sqlalchemy import DDL, event
    event.listen(_table, "after_create", DDL(_APPEND_ONLY).execute_if(dialect="postgresql"))
    event.listen(_table, "after_create", DDL(
        f"CREATE TRIGGER {_table.name}_append_only BEFORE UPDATE OR DELETE ON {_table.name} "
        "FOR EACH ROW EXECUTE FUNCTION p3_acquisition_append_only()"
    ).execute_if(dialect="postgresql"))
