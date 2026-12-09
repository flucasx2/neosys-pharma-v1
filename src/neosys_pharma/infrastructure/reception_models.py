"""Persistance additive des bons de réception fournisseur P7 V1."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, String, UniqueConstraint, Uuid, event, DDL, text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB

from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class BonReceptionModel(Base):
    __tablename__ = "p7_bons_reception"
    __table_args__ = (
        UniqueConstraint("id_bon", "organisation_id", name="uq_p7_bon_org"),
        UniqueConstraint("id_bon", "site_id", name="uq_p7_bon_site"),
        UniqueConstraint("id_bon", "organisation_id", "site_id", name="uq_p7_bon_scope"),
        UniqueConstraint("organisation_id", "reference", name="uq_p7_bon_reference"),
        UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_bon_idempotence"),
        ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p7_bon_commande_org"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_bon_site_org"),
        ForeignKeyConstraint(["prepare_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_bon_preparateur_org"),
        ForeignKeyConstraint(["confirme_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_bon_confirmateur_org"),
        CheckConstraint("statut IN ('BROUILLON','CONFIRME','ABANDONNE')", name="ck_p7_bon_statut"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p7_bons_reception_mode_approvisionnement"),
        CheckConstraint("revision > 0", name="ck_p7_bon_revision"),
        CheckConstraint("confirme_par IS NULL OR confirme_par <> prepare_par", name="ck_p7_bon_acteurs_distincts"),
        CheckConstraint("(statut = 'CONFIRME') = (confirme_par IS NOT NULL AND confirme_le IS NOT NULL)", name="ck_p7_bon_confirmation_complete"),
        CheckConstraint("(statut = 'ABANDONNE') = (motif_abandon IS NOT NULL)", name="ck_p7_bon_abandon_motive"),
        Index("ix_p7_bon_org_site_statut", "organisation_id", "site_id", "statut"),
        Index("ix_p7_bon_commande", "organisation_id", "commande_id"),
    )
    id_bon: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    reference: Mapped[str] = mapped_column(String(80), nullable=False)
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    statut: Mapped[str] = mapped_column(String(16), nullable=False, default="BROUILLON", server_default="BROUILLON")
    prepare_par: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    prepare_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))
    confirme_par: Mapped[UUID | None] = mapped_column(Uuid)
    confirme_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motif_abandon: Mapped[str | None] = mapped_column(String(2000))
    cle_idempotence: Mapped[str] = mapped_column(String(120), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    correlation_id: Mapped[str | None] = mapped_column(String(120))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=text("now()"))


class LigneBonReceptionModel(Base):
    __tablename__ = "p7_lignes_bon_reception"
    __table_args__ = (
        UniqueConstraint("id_ligne_reception", "organisation_id", name="uq_p7_ligne_org"),
        UniqueConstraint("id_ligne_reception", "organisation_id", "bon_id", name="uq_p7_ligne_bon_scope"),
        UniqueConstraint("bon_id", "ligne_commande_id", name="uq_p7_ligne_commande"),
        ForeignKeyConstraint(["bon_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_ligne_bon_org"),
        ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p7_ligne_commande"),
        CheckConstraint("quantite_commandee_payante >= 0 AND quantite_commandee_gratuite >= 0", name="ck_p7_ligne_commandee_nonnegative"),
        CheckConstraint("livree_payante >= 0 AND livree_gratuite >= 0 AND acceptee_payante >= 0 AND acceptee_gratuite >= 0 AND refusee_payante >= 0 AND refusee_gratuite >= 0 AND excedent >= 0", name="ck_p7_ligne_quantites_nonnegative"),
        CheckConstraint("acceptee_payante + refusee_payante <= livree_payante AND acceptee_gratuite + refusee_gratuite <= livree_gratuite", name="ck_p7_ligne_livree_bornee"),
        CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_ligne_facteur_positif"),
        Index("ix_p7_ligne_bon", "organisation_id", "bon_id"),
        Index("ix_p7_ligne_commande", "organisation_id", "ligne_commande_id"),
    )
    id_ligne_reception: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    ligne_commande_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    quantite_commandee_payante: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_commandee_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    livree_payante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    livree_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    acceptee_payante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    acceptee_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    refusee_payante: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    refusee_gratuite: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    excedent: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    unite_stock: Mapped[str] = mapped_column(String(40), nullable=False)
    facteur_numerateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    facteur_denominateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    justification_ecart: Mapped[str | None] = mapped_column(String(2000))
    snapshot_fournisseur: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=True)


class DetailLotReceptionModel(Base):
    __tablename__ = "p7_details_lots_reception"
    __table_args__ = (
        UniqueConstraint("id_detail", "organisation_id", "bon_id", name="uq_p7_detail_bon_scope"),
        ForeignKeyConstraint(["ligne_reception_id", "organisation_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id"], name="fk_p7_detail_ligne_org"),
        ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_detail_ligne_bon_scope"),
        ForeignKeyConstraint(["bon_id", "organisation_id", "site_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"], name="fk_p7_detail_bon_site_scope"),
        ForeignKeyConstraint(["emplacement_id", "site_id"], ["emplacements.id_emplacement", "emplacements.site_id"], name="fk_p7_detail_emplacement_site"),
        ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p7_detail_lot_org"),
        ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p7_detail_mouvement"),
        CheckConstraint("quantite_acceptee_stock > 0", name="ck_p7_detail_quantite_positive"),
        CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_detail_facteur_positif"),
        CheckConstraint("(quantite_payante_commande IS NULL AND quantite_gratuite_commande IS NULL AND quantite_payante_stock IS NULL AND quantite_gratuite_stock IS NULL) OR (quantite_payante_commande IS NOT NULL AND quantite_gratuite_commande IS NOT NULL AND quantite_payante_stock IS NOT NULL AND quantite_gratuite_stock IS NOT NULL AND quantite_payante_commande >= 0 AND quantite_gratuite_commande >= 0 AND quantite_payante_stock >= 0 AND quantite_gratuite_stock >= 0 AND quantite_payante_commande + quantite_gratuite_commande > 0 AND quantite_payante_stock + quantite_gratuite_stock = quantite_acceptee_stock AND CAST(quantite_payante_stock AS NUMERIC) * facteur_denominateur = CAST(quantite_payante_commande AS NUMERIC) * facteur_numerateur AND CAST(quantite_gratuite_stock AS NUMERIC) * facteur_denominateur = CAST(quantite_gratuite_commande AS NUMERIC) * facteur_numerateur)", name="ck_p7_detail_ventilation"),
        UniqueConstraint("mouvement_id", name="uq_p7_detail_mouvement"),
        Index("ix_p7_detail_ligne", "organisation_id", "ligne_reception_id"),
    )
    id_detail: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    ligne_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    lot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    emplacement_id: Mapped[UUID] = mapped_column(ForeignKey("emplacements.id_emplacement"), nullable=False, index=True)
    mouvement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    quantite_acceptee_stock: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_payante_commande: Mapped[int | None] = mapped_column(BigInteger)
    quantite_gratuite_commande: Mapped[int | None] = mapped_column(BigInteger)
    quantite_payante_stock: Mapped[int | None] = mapped_column(BigInteger)
    quantite_gratuite_stock: Mapped[int | None] = mapped_column(BigInteger)
    unite_stock: Mapped[str] = mapped_column(String(40), nullable=False)
    facteur_numerateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    facteur_denominateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    peremption_observee: Mapped[object | None] = mapped_column(Date)
    provenance: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")


class EvenementReceptionModel(Base):
    __tablename__ = "p7_evenements_reception"
    __table_args__ = (
        ForeignKeyConstraint(["bon_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_event_bon_org"),
        ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_event_acteur_org"),
        CheckConstraint("action IN ('PREPARE','CONFIRME','ABANDONNE','OBS_MODIF')", name="ck_p7_event_action"),
        Index("ix_p7_event_bon_date", "organisation_id", "bon_id", "date_utc"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    avant: Mapped[str | None] = mapped_column(String(16))
    apres: Mapped[str] = mapped_column(String(16), nullable=False)
    acteur_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    date_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=text("now()"))
    justification: Mapped[str | None] = mapped_column(String(2000))
    correlation_id: Mapped[str | None] = mapped_column(String(120))
    empreinte: Mapped[str] = mapped_column(String(64), nullable=False)
    references_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")


_SNAPSHOT_IMMUTABLE = """
CREATE OR REPLACE FUNCTION p7_reception_supplier_snapshot_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
  IF OLD.snapshot_fournisseur IS DISTINCT FROM NEW.snapshot_fournisseur AND EXISTS (
    SELECT 1 FROM p7_bons_reception b WHERE b.id_bon = OLD.bon_id
      AND b.organisation_id = OLD.organisation_id AND b.statut = 'CONFIRME'
  ) THEN RAISE EXCEPTION 'Confirmed P7 supplier snapshot is immutable'; END IF;
  RETURN NEW;
END $$
"""
event.listen(LigneBonReceptionModel.__table__, "after_create", DDL(_SNAPSHOT_IMMUTABLE).execute_if(dialect="postgresql"))
event.listen(LigneBonReceptionModel.__table__, "after_create", DDL(
    "CREATE TRIGGER p7_supplier_snapshot_immutable BEFORE UPDATE ON p7_lignes_bon_reception "
    "FOR EACH ROW EXECUTE FUNCTION p7_reception_supplier_snapshot_immutable()"
).execute_if(dialect="postgresql"))


_IMMUTABLE = """
CREATE OR REPLACE FUNCTION p7_evenements_reception_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P7 reception event journal is append-only'; END $$
"""
event.listen(
    EvenementReceptionModel.__table__, "after_create",
    DDL(_IMMUTABLE).execute_if(dialect="postgresql"),
)
event.listen(
    EvenementReceptionModel.__table__, "after_create",
    DDL("CREATE TRIGGER p7_evenements_reception_no_update_delete BEFORE UPDATE OR DELETE ON p7_evenements_reception FOR EACH ROW EXECUTE FUNCTION p7_evenements_reception_immutable()").execute_if(dialect="postgresql"),
)
event.listen(
    EvenementReceptionModel.__table__, "after_create",
    DDL("CREATE TRIGGER p7_evenements_reception_no_update BEFORE UPDATE ON p7_evenements_reception BEGIN SELECT RAISE(ABORT, 'Journal P7 immuable'); END").execute_if(dialect="sqlite"),
)
event.listen(
    EvenementReceptionModel.__table__, "after_create",
    DDL("CREATE TRIGGER p7_evenements_reception_no_delete BEFORE DELETE ON p7_evenements_reception BEGIN SELECT RAISE(ABORT, 'Journal P7 immuable'); END").execute_if(dialect="sqlite"),
)
