"""Persistance des commandes P6-03, des instantanés et de la traçabilité."""
from datetime import datetime, timezone
from uuid import UUID, uuid4
from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, Uuid, false, func
from sqlalchemy.orm import Mapped, mapped_column
from neosys_pharma.infrastructure.database import Base


def now():
    return datetime.now(timezone.utc)


class CommandeFournisseurModel(Base):
    __tablename__ = "p6_commandes_fournisseur"
    __table_args__ = (
        UniqueConstraint("organisation_id", "reference", name="uq_p6_commande_org_reference"),
        UniqueConstraint("id_commande", "organisation_id", name="uq_p6_commande_org"),
        UniqueConstraint("id_commande", "source_decision_id", "organisation_id", name="uq_p6_commande_source_decision_scope"),
        UniqueConstraint("source_decision_id", name="uq_p6_commande_source_decision"),
        ForeignKeyConstraint(["source_decision_id", "site_id", "fournisseur_id", "organisation_id"], ["l10_decisions_proforma.id_decision", "l10_decisions_proforma.site_id", "l10_decisions_proforma.fournisseur_id", "l10_decisions_proforma.organisation_id"], name="fk_p6_commande_source_decision_scope"),
        ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_commande_site_org"),
        ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p6_commande_fournisseur_org"),
        ForeignKeyConstraint(["liste_source_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_commande_liste_source_org"),
        CheckConstraint("statut IN ('EN_PREPARATION','VALIDEE','TRANSMISE','ANNULEE')", name="ck_p6_commande_statut"),
        CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p6_commandes_fournisseur_mode_approvisionnement"),
        CheckConstraint("revision > 0", name="ck_p6_commande_revision"),
        CheckConstraint("total IS NULL OR total >= 0", name="ck_p6_commande_total"),
        CheckConstraint("(statut <> 'VALIDEE' AND statut <> 'TRANSMISE') OR (validee_par IS NOT NULL AND validee_le IS NOT NULL AND instantane_commercial IS NOT NULL)", name="ck_p6_commande_validation_snapshot"),
        CheckConstraint("statut <> 'TRANSMISE' OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_p6_commande_transmission_attestee"),
        CheckConstraint("statut <> 'ANNULEE' OR (annulee_par IS NOT NULL AND annulee_le IS NOT NULL AND motif_annulation IS NOT NULL)", name="ck_p6_commande_annulation_motivee"),
        Index("ix_p6_commande_org_site_date", "organisation_id", "site_id", "cree_le"),
        Index("ix_p6_commande_org_site_statut", "organisation_id", "site_id", "statut"),
    )
    id_commande: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    fournisseur_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    liste_source_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    reference: Mapped[str] = mapped_column(String(40))
    statut: Mapped[str] = mapped_column(String(24), nullable=False, default="EN_PREPARATION", server_default="EN_PREPARATION")
    mode_approvisionnement: Mapped[str] = mapped_column(String(16), nullable=False, default="LOCAL", server_default="LOCAL")
    date_livraison_souhaitee: Mapped[object | None] = mapped_column(Date, nullable=True)
    total: Mapped[object | None] = mapped_column(Numeric(16, 2), nullable=True)
    devise: Mapped[str | None] = mapped_column(String(3), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    instantane_commercial: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cree_par: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())
    validee_par: Mapped[UUID | None] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"), nullable=True)
    validee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    transmise_par: Mapped[UUID | None] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"), nullable=True)
    transmise_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reference_externe: Mapped[str | None] = mapped_column(String(200), nullable=True)
    annulee_par: Mapped[UUID | None] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"), nullable=True)
    annulee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    motif_annulation: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    source_decision_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)


class LigneCommandeFournisseurModel(Base):
    __tablename__ = "p6_lignes_commande_fournisseur"
    __table_args__ = (
        UniqueConstraint("id_ligne", "organisation_id", name="uq_p6_ligne_org"),
        UniqueConstraint("commande_id", "conditionnement_id", name="uq_p6_commande_ligne_conditionnement"),
        ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p6_ligne_commande_org"),
        ForeignKeyConstraint(["commande_id", "source_decision_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.source_decision_id", "p6_commandes_fournisseur.organisation_id"], name="fk_p6_line_source_decision_command"),
        ForeignKeyConstraint(["source_decision_line_id", "source_decision_id", "organisation_id", "produit_id", "conditionnement_id"], ["l10_lignes_decision_proforma.id_ligne_decision", "l10_lignes_decision_proforma.decision_id", "l10_lignes_decision_proforma.organisation_id", "l10_lignes_decision_proforma.produit_id", "l10_lignes_decision_proforma.conditionnement_id"], name="fk_p6_line_source_decision_line"),
        ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_ligne_produit_org"),
        ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_ligne_conditionnement_produit_org"),
        ForeignKeyConstraint(["source_liste_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_ligne_source_liste_org"),
        ForeignKeyConstraint(["tarif_id"], ["tarifs_fournisseur.id_tarif"], name="fk_p6_ligne_tarif"),
        CheckConstraint("quantite > 0", name="ck_p6_ligne_commande_quantite"),
        CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_p6_ligne_commande_prix"),
        CheckConstraint("montant_ligne IS NULL OR montant_ligne >= 0", name="ck_p6_ligne_commande_montant"),
        CheckConstraint("(source_liste_id IS NULL) = (source_ligne_id IS NULL)", name="ck_p6_ligne_source_complete"),
        CheckConstraint("(source_ligne_id IS NULL) = (quantite_suggeree_initiale IS NULL)", name="ck_p6_ligne_source_quantite"),
        CheckConstraint("quantite_suggeree_initiale IS NULL OR quantite_suggeree_initiale > 0", name="ck_p6_ligne_source_quantite_positive"),
        CheckConstraint("quantite_ug_attendue IS NULL OR quantite_ug_attendue >= 0", name="ck_p6_ligne_ug"),
        CheckConstraint("devise IS NULL OR length(devise) = 3", name="ck_p6_ligne_devise"),
        CheckConstraint("quantite_gratuite_acceptee_snapshot IS NULL OR quantite_gratuite_acceptee_snapshot >= 0", name="ck_p6_ligne_source_free_qty"),
        CheckConstraint("(source_decision_id IS NULL) = (source_decision_line_id IS NULL)", name="ck_p6_ligne_source_decision_pair"),
        CheckConstraint("source_decision_id IS NULL OR (base_prix_snapshot IS NOT NULL AND base_prix_snapshot IN ('HT','TTC','NON_PRECISEE'))", name="ck_p6_ligne_source_price_basis"),
        CheckConstraint("base_prix_snapshot IS NULL OR base_prix_snapshot IN ('HT','TTC','NON_PRECISEE')", name="ck_p6_ligne_base_price_value"),
        CheckConstraint("(source_decision_id IS NULL) = (quantite_gratuite_acceptee_snapshot IS NULL)", name="ck_p6_ligne_source_free_qty_presence"),
        Index("ix_p6_ligne_commande_org", "organisation_id", "commande_id"),
        Index("ix_p6_ligne_source", "source_ligne_id"),
        Index("ix_p6_line_source_decision", "organisation_id", "source_decision_id"),
        Index("ix_p6_lignes_commande_fournisseur_source_liste_id", "source_liste_id"),
    )
    id_ligne: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    commande_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    produit_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    quantite: Mapped[int] = mapped_column(Integer)
    prix_unitaire: Mapped[object | None] = mapped_column(Numeric(14, 2), nullable=True)
    devise: Mapped[str | None] = mapped_column(String(3), nullable=True)
    montant_ligne: Mapped[object | None] = mapped_column(Numeric(16, 2), nullable=True)
    tarif_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    tarif_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prix_derogatoire: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())
    motif_derogation: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    reference_fournisseur_snapshot: Mapped[str | None] = mapped_column(String(200), nullable=True)
    quantite_ug_attendue: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_liste_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    source_ligne_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    quantite_suggeree_initiale: Mapped[int | None] = mapped_column(Integer, nullable=True)
    instantane_commercial: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_decision_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    source_decision_line_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    base_prix_snapshot: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quantite_gratuite_acceptee_snapshot: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())
    modifie_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, onupdate=now, server_default=func.now())


class EvenementCommandeFournisseurModel(Base):
    __tablename__ = "p6_evenements_commande_fournisseur"
    __table_args__ = (
        ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p6_evenement_commande_org"),
        Index("ix_p6_event_commande_date", "organisation_id", "commande_id", "cree_le"),
    )
    id_evenement: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), index=True)
    commande_id: Mapped[UUID] = mapped_column(Uuid, index=True)
    type_objet: Mapped[str] = mapped_column(String(40))
    id_objet: Mapped[UUID] = mapped_column(Uuid, index=True)
    action: Mapped[str] = mapped_column(String(40))
    acteur_id: Mapped[UUID] = mapped_column(ForeignKey("utilisateurs.id_utilisateur"))
    avant: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    apres: Mapped[dict] = mapped_column(JSON)
    cle_idempotence: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now, server_default=func.now())


# Register the optional provenance targets whenever P6 metadata is loaded.
# This keeps metadata-based tooling/tests able to resolve the additive FKs.
from neosys_pharma.infrastructure import approvisionnement_models as _l10_approvisionnement_models  # noqa: E402,F401
