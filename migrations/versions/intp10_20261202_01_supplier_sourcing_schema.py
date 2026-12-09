"""Create additive L10 supplier sourcing schema and P6 provenance links.

No existing P2/P3/P6/P7 rows are rewritten. The migration is intentionally
additive; it must only be qualified/applied later against a disposable database.
"""
from uuid import UUID, uuid5

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "intp10_20261202_01"
down_revision = "intp7_20261129_05"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3d544667d")
_PERMISSIONS = (
    ("consultation_prix.consulter", "Consulter les consultations de prix autorisées"),
    ("consultation_prix.gerer", "Créer et modifier les consultations de prix"),
    ("consultation_prix.transmettre", "Transmettre les demandes de prix"),
    ("demande_fournisseur.consulter", "Consulter les demandes fournisseurs autorisées"),
    ("demande_fournisseur.gerer", "Préparer les demandes de prix fournisseur"),
    ("demande_fournisseur.transmettre", "Attester la transmission d'une demande fournisseur"),
    ("proforma_fournisseur.consulter", "Consulter les proformas fournisseurs autorisées"),
    ("proforma_fournisseur.saisir", "Saisir et corriger un brouillon de proforma fournisseur"),
    ("proforma_fournisseur.deposer", "Déposer une version de proforma fournisseur"),
    ("proforma_fournisseur.accepter", "Accepter une proposition fournisseur"),
    ("proforma_fournisseur.refuser", "Refuser une proposition fournisseur"),
    ("proforma_fournisseur.annuler_decision", "Annuler une décision avant conversion P6"),
    ("proforma_fournisseur.convertir", "Convertir une décision acceptée en commande P6"),
    ("proforma_fournisseur.accepter_gratuite_sans_achat", "Accepter une quantité gratuite sans achat payant avec justification"),
    ("approvisionnement.allocation.liberer", "Libérer un reliquat d'allocation fournisseur avec justification"),
)


def upgrade() -> None:
    op.create_table(
        "l10_consultations_prix",
        sa.Column("id_consultation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False),
        sa.Column("statut", sa.String(16), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("date_limite_reponse", sa.Date(), nullable=True),
        sa.Column("devise_souhaitee", sa.String(3), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("transmise_par", sa.Uuid(), nullable=True),
        sa.Column("transmise_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_cloture", sa.String(1000), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("statut IN ('BROUILLON','TRANSMISE','CLOTUREE','ANNULEE')", name="ck_l10_consultation_status"),
        sa.CheckConstraint("statut <> 'TRANSMISE' OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_l10_consultation_transmission_attested"),
        sa.CheckConstraint("revision > 0", name="ck_l10_consultation_revision"),
        sa.CheckConstraint("length(trim(reference)) > 0", name="ck_l10_consultation_reference_nonempty"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_l10_consultation_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_l10_consultation_site_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_consultation_actor_org"),
        sa.ForeignKeyConstraint(["transmise_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_consultation_transmitter_org"),
        sa.ForeignKeyConstraint(["devise_souhaitee"], ["p1_devises.code"], name="fk_l10_consultation_currency"),
        sa.PrimaryKeyConstraint("id_consultation", name="pk_l10_consultations_prix"),
        sa.UniqueConstraint("id_consultation", "organisation_id", "site_id", name="uq_l10_consultation_scope"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_l10_consultation_reference"),
    )
    op.create_index("ix_l10_consultation_org_site_status", "l10_consultations_prix", ["organisation_id", "site_id", "statut"])

    op.create_table(
        "l10_lignes_consultation_prix",
        sa.Column("id_ligne", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("quantite_demandee_payante", sa.BigInteger(), nullable=False),
        sa.Column("revision_allocation", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("designation_interne_snapshot", sa.String(300), nullable=False),
        sa.Column("cip_interne_snapshot", sa.String(100), nullable=True),
        sa.Column("conditionnement_interne_snapshot", sa.String(200), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("quantite_demandee_payante > 0", name="ck_l10_line_need_positive"),
        sa.CheckConstraint("position > 0", name="ck_l10_line_position_positive"),
        sa.CheckConstraint("revision_allocation >= 0", name="ck_l10_line_allocation_revision"),
        sa.ForeignKeyConstraint(["consultation_id", "organisation_id", "site_id"], ["l10_consultations_prix.id_consultation", "l10_consultations_prix.organisation_id", "l10_consultations_prix.site_id"], name="fk_l10_line_consultation_scope"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_l10_line_product_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_l10_line_pack_product_org"),
        sa.PrimaryKeyConstraint("id_ligne", name="pk_l10_lignes_consultation_prix"),
        sa.UniqueConstraint("id_ligne", "consultation_id", "organisation_id", name="uq_l10_consultation_line_scope"),
        sa.UniqueConstraint("id_ligne", "organisation_id", name="uq_l10_consultation_line_org"),
        sa.UniqueConstraint("id_ligne", "consultation_id", "organisation_id", "produit_id", "conditionnement_id", name="uq_l10_consultation_line_identity"),
    )
    op.create_index("ix_l10_line_consultation_order", "l10_lignes_consultation_prix", ["organisation_id", "consultation_id", "position"])
    op.create_index("ix_l10_line_product_pack", "l10_lignes_consultation_prix", ["organisation_id", "produit_id", "conditionnement_id"])

    op.create_table(
        "l10_demandes_fournisseurs",
        sa.Column("id_demande", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("statut", sa.String(24), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("transmise_par", sa.Uuid(), nullable=True),
        sa.Column("transmise_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("canal_transmission", sa.String(40), nullable=True),
        sa.Column("reference_externe", sa.String(200), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("statut IN ('BROUILLON','TRANSMISE','REPONSES_EN_COURS','CLOTUREE','ANNULEE')", name="ck_l10_request_status"),
        sa.CheckConstraint("statut NOT IN ('TRANSMISE','REPONSES_EN_COURS') OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_l10_request_transmission_attested"),
        sa.CheckConstraint("revision > 0", name="ck_l10_request_revision"),
        sa.ForeignKeyConstraint(["consultation_id", "organisation_id", "site_id"], ["l10_consultations_prix.id_consultation", "l10_consultations_prix.organisation_id", "l10_consultations_prix.site_id"], name="fk_l10_request_consultation_scope"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_l10_request_supplier_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_request_actor_org"),
        sa.ForeignKeyConstraint(["transmise_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_request_transmitter_org"),
        sa.PrimaryKeyConstraint("id_demande", name="pk_l10_demandes_fournisseurs"),
        sa.UniqueConstraint("id_demande", "consultation_id", "organisation_id", "site_id", "fournisseur_id", name="uq_l10_supplier_request_scope"),
        sa.UniqueConstraint("consultation_id", "fournisseur_id", name="uq_l10_consultation_supplier"),
    )
    op.create_index("ix_l10_request_org_supplier_status", "l10_demandes_fournisseurs", ["organisation_id", "fournisseur_id", "statut"])

    op.create_table(
        "l10_versions_proforma_fournisseur",
        sa.Column("id_version", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("demande_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("numero_version", sa.Integer(), nullable=False),
        sa.Column("statut", sa.String(16), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("reference_document", sa.String(200), nullable=True),
        sa.Column("date_document", sa.Date(), nullable=True),
        sa.Column("recue_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("valide_jusquau", sa.Date(), nullable=True),
        sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("base_prix", sa.String(16), nullable=False),
        sa.Column("justification_base_non_precisee", sa.String(2000), nullable=True),
        sa.Column("saisie_par", sa.Uuid(), nullable=False),
        sa.Column("depose_par", sa.Uuid(), nullable=True),
        sa.Column("depose_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("empreinte_document", sa.String(64), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("statut IN ('BROUILLON','DEPOSEE','REMPLACEE','EXPIREE')", name="ck_l10_quote_version_status"),
        sa.CheckConstraint("statut <> 'DEPOSEE' OR (depose_par IS NOT NULL AND depose_le IS NOT NULL)", name="ck_l10_quote_deposit_attested"),
        sa.CheckConstraint("numero_version > 0 AND revision > 0", name="ck_l10_quote_version_positive"),
        sa.CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_l10_quote_price_basis"),
        sa.CheckConstraint("length(devise) = 3", name="ck_l10_quote_currency"),
        sa.ForeignKeyConstraint(["demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_demandes_fournisseurs.id_demande", "l10_demandes_fournisseurs.consultation_id", "l10_demandes_fournisseurs.organisation_id", "l10_demandes_fournisseurs.site_id", "l10_demandes_fournisseurs.fournisseur_id"], name="fk_l10_quote_request_scope"),
        sa.ForeignKeyConstraint(["saisie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_quote_actor_org"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_l10_quote_currency"),
        sa.ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_quote_depositor_org"),
        sa.PrimaryKeyConstraint("id_version", name="pk_l10_versions_proforma_fournisseur"),
        sa.UniqueConstraint("id_version", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id", name="uq_l10_quote_version_scope"),
        sa.UniqueConstraint("demande_id", "numero_version", name="uq_l10_quote_version_number"),
    )
    op.create_index("ix_l10_quote_request_status", "l10_versions_proforma_fournisseur", ["organisation_id", "demande_id", "statut"])
    op.create_index("uq_l10_quote_one_draft", "l10_versions_proforma_fournisseur", ["demande_id"], unique=True, postgresql_where=sa.text("statut = 'BROUILLON'"))

    op.create_table(
        "l10_lignes_proforma_fournisseur",
        sa.Column("id_ligne_proforma", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("demande_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_consultation_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("cip_fournisseur", sa.String(100), nullable=True),
        sa.Column("reference_fournisseur", sa.String(200), nullable=True),
        sa.Column("designation_fournisseur", sa.String(300), nullable=True),
        sa.Column("conditionnement_fournisseur", sa.String(200), nullable=True),
        sa.Column("quantite_demandee_payante_snapshot", sa.BigInteger(), nullable=False),
        sa.Column("quantite_payante_proposee", sa.BigInteger(), nullable=False),
        sa.Column("quantite_gratuite_proposee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("prix_unitaire", sa.Numeric(18, 6), nullable=True),
        sa.Column("provenance_observation", sa.String(24), server_default="DOCUMENT_SAISI", nullable=False),
        sa.Column("observations", sa.Text(), nullable=True),
        sa.Column("justification", sa.String(2000), nullable=True),
        sa.CheckConstraint("quantite_demandee_payante_snapshot > 0", name="ck_l10_quote_line_need_snapshot"),
        sa.CheckConstraint("quantite_payante_proposee >= 0 AND quantite_gratuite_proposee >= 0", name="ck_l10_quote_line_quantities"),
        sa.CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_l10_quote_line_price_nonnegative"),
        sa.CheckConstraint("quantite_payante_proposee = 0 OR prix_unitaire IS NOT NULL", name="ck_l10_quote_line_paid_price_required"),
        sa.CheckConstraint("provenance_observation IN ('P6_ASSOCIATION','P6_ORDER_SNAPSHOT','DOCUMENT_SAISI')", name="ck_l10_quote_line_provenance"),
        sa.ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_quote_line_version_scope"),
        sa.ForeignKeyConstraint(["ligne_consultation_id", "consultation_id", "organisation_id", "produit_id", "conditionnement_id"], ["l10_lignes_consultation_prix.id_ligne", "l10_lignes_consultation_prix.consultation_id", "l10_lignes_consultation_prix.organisation_id", "l10_lignes_consultation_prix.produit_id", "l10_lignes_consultation_prix.conditionnement_id"], name="fk_l10_quote_line_consultation_scope"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_l10_quote_line_product_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_l10_quote_line_pack_product_org"),
        sa.PrimaryKeyConstraint("id_ligne_proforma", name="pk_l10_lignes_proforma_fournisseur"),
        sa.UniqueConstraint("version_id", "ligne_consultation_id", name="uq_l10_quote_line_source"),
        sa.UniqueConstraint("id_ligne_proforma", "version_id", "organisation_id", "ligne_consultation_id", name="uq_l10_quote_line_scope"),
        sa.UniqueConstraint("id_ligne_proforma", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id", name="uq_l10_quote_line_identity"),
    )
    op.create_index("ix_l10_quote_line_supplier_sku", "l10_lignes_proforma_fournisseur", ["organisation_id", "fournisseur_id", "reference_fournisseur"])

    op.create_table(
        "l10_decisions_proforma",
        sa.Column("id_decision", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("demande_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("resultat", sa.String(24), nullable=False),
        sa.Column("revision_version_attendue", sa.Integer(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("empreinte_requete", sa.String(64), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("decidee_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("annulee_par", sa.Uuid(), nullable=True),
        sa.Column("annulee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_annulation", sa.String(2000), nullable=True),
        sa.Column("justification_base_non_precisee", sa.String(2000), nullable=True),
        sa.CheckConstraint("resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT','REFUSEE','ANNULEE')", name="ck_l10_decision_result"),
        sa.CheckConstraint("resultat <> 'ANNULEE' OR (annulee_par IS NOT NULL AND annulee_le IS NOT NULL AND motif_annulation IS NOT NULL)", name="ck_l10_decision_cancel_reason"),
        sa.ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_decision_version_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_decision_actor_org"),
        sa.ForeignKeyConstraint(["annulee_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_decision_cancel_actor_org"),
        sa.PrimaryKeyConstraint("id_decision", name="pk_l10_decisions_proforma"),
        sa.UniqueConstraint("version_id", name="uq_l10_decision_version"),
        sa.UniqueConstraint("id_decision", "organisation_id", "site_id", "fournisseur_id", "version_id", name="uq_l10_decision_scope"),
        sa.UniqueConstraint("id_decision", "version_id", "organisation_id", name="uq_l10_decision_version_org"),
        sa.UniqueConstraint("id_decision", "site_id", "fournisseur_id", "organisation_id", name="uq_l10_decision_p6_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_l10_decision_idempotency"),
    )
    op.create_index("ix_l10_decision_org_supplier_date", "l10_decisions_proforma", ["organisation_id", "fournisseur_id", "decidee_le"])

    op.create_table(
        "l10_lignes_decision_proforma",
        sa.Column("id_ligne_decision", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_proforma_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_consultation_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("resultat_ligne", sa.String(24), nullable=False),
        sa.Column("quantite_payante_acceptee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_gratuite_acceptee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("justification", sa.String(2000), nullable=True),
        sa.CheckConstraint("quantite_payante_acceptee >= 0 AND quantite_gratuite_acceptee >= 0", name="ck_l10_decision_line_quantities"),
        sa.CheckConstraint("resultat_ligne IN ('ACCEPTEE','PARTIELLEMENT_ACCEPTEE','REFUSEE')", name="ck_l10_decision_line_result"),
        sa.ForeignKeyConstraint(["decision_id", "version_id", "organisation_id"], ["l10_decisions_proforma.id_decision", "l10_decisions_proforma.version_id", "l10_decisions_proforma.organisation_id"], name="fk_l10_decision_line_decision_scope"),
        sa.ForeignKeyConstraint(["ligne_proforma_id", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id"], ["l10_lignes_proforma_fournisseur.id_ligne_proforma", "l10_lignes_proforma_fournisseur.version_id", "l10_lignes_proforma_fournisseur.organisation_id", "l10_lignes_proforma_fournisseur.ligne_consultation_id", "l10_lignes_proforma_fournisseur.produit_id", "l10_lignes_proforma_fournisseur.conditionnement_id"], name="fk_l10_decision_line_quote_scope"),
        sa.PrimaryKeyConstraint("id_ligne_decision", name="pk_l10_lignes_decision_proforma"),
        sa.UniqueConstraint("decision_id", "ligne_proforma_id", name="uq_l10_decision_line_once"),
        sa.UniqueConstraint("id_ligne_decision", "decision_id", "version_id", "organisation_id", "ligne_consultation_id", "produit_id", "conditionnement_id", name="uq_l10_decision_line_scope"),
        sa.UniqueConstraint("id_ligne_decision", "decision_id", "organisation_id", "ligne_consultation_id", name="uq_l10_decision_line_allocation_scope"),
        sa.UniqueConstraint("id_ligne_decision", "decision_id", "organisation_id", "produit_id", "conditionnement_id", name="uq_l10_decision_line_p6_scope"),
    )
    op.create_index("ix_l10_decision_line_source", "l10_lignes_decision_proforma", ["organisation_id", "ligne_consultation_id"])

    op.create_table(
        "l10_allocations_besoin",
        sa.Column("id_allocation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("decision_line_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_consultation_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_payante_allouee", sa.BigInteger(), nullable=False),
        sa.Column("quantite_gratuite_allouee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_payante_recue", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_gratuite_recue", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_payante_liberee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_gratuite_liberee", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("statut", sa.String(16), server_default="RESERVEE", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("quantite_payante_allouee >= 0 AND quantite_gratuite_allouee >= 0", name="ck_l10_allocation_qty_nonnegative"),
        sa.CheckConstraint("quantite_payante_recue >= 0 AND quantite_payante_liberee >= 0 AND quantite_payante_recue + quantite_payante_liberee <= quantite_payante_allouee", name="ck_l10_allocation_paid_conservation"),
        sa.CheckConstraint("quantite_gratuite_recue >= 0 AND quantite_gratuite_liberee >= 0 AND quantite_gratuite_recue + quantite_gratuite_liberee <= quantite_gratuite_allouee", name="ck_l10_allocation_free_conservation"),
        sa.CheckConstraint("statut IN ('RESERVEE','COMMANDEE','TRANSMISE','CLOTUREE','LIBEREE')", name="ck_l10_allocation_status"),
        sa.CheckConstraint("statut <> 'LIBEREE' OR (quantite_payante_recue + quantite_payante_liberee = quantite_payante_allouee AND quantite_gratuite_recue + quantite_gratuite_liberee = quantite_gratuite_allouee)", name="ck_l10_allocation_fully_released"),
        sa.CheckConstraint("statut <> 'CLOTUREE' OR (quantite_payante_recue + quantite_payante_liberee = quantite_payante_allouee AND quantite_gratuite_recue + quantite_gratuite_liberee = quantite_gratuite_allouee)", name="ck_l10_allocation_closed_no_expected"),
        sa.ForeignKeyConstraint(["decision_line_id", "decision_id", "organisation_id", "ligne_consultation_id"], ["l10_lignes_decision_proforma.id_ligne_decision", "l10_lignes_decision_proforma.decision_id", "l10_lignes_decision_proforma.organisation_id", "l10_lignes_decision_proforma.ligne_consultation_id"], name="fk_l10_allocation_decision_line_scope"),
        sa.ForeignKeyConstraint(["ligne_consultation_id", "organisation_id"], ["l10_lignes_consultation_prix.id_ligne", "l10_lignes_consultation_prix.organisation_id"], name="fk_l10_allocation_consultation_line_org"),
        sa.PrimaryKeyConstraint("id_allocation", name="pk_l10_allocations_besoin"),
        sa.UniqueConstraint("decision_line_id", name="uq_l10_allocation_decision_line"),
        sa.UniqueConstraint("id_allocation", "organisation_id", "decision_id", "ligne_consultation_id", name="uq_l10_allocation_scope"),
    )
    op.create_index("ix_l10_allocation_active_quota", "l10_allocations_besoin", ["organisation_id", "ligne_consultation_id", "statut"])

    op.create_table(
        "l10_pieces_justificatives_proforma",
        sa.Column("id_piece", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("demande_id", sa.Uuid(), nullable=False),
        sa.Column("consultation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(80), nullable=False),
        sa.Column("taille_octets", sa.BigInteger(), nullable=False),
        sa.Column("cle_stockage_prive", sa.String(500), nullable=False),
        sa.Column("deposee_par", sa.Uuid(), nullable=False),
        sa.Column("deposee_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(sha256) = 64", name="ck_l10_evidence_sha256"),
        sa.CheckConstraint("taille_octets > 0 AND taille_octets <= 20971520", name="ck_l10_evidence_size"),
        sa.CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_l10_evidence_media"),
        sa.CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_l10_evidence_storage_key"),
        sa.ForeignKeyConstraint(["version_id", "demande_id", "consultation_id", "organisation_id", "site_id", "fournisseur_id"], ["l10_versions_proforma_fournisseur.id_version", "l10_versions_proforma_fournisseur.demande_id", "l10_versions_proforma_fournisseur.consultation_id", "l10_versions_proforma_fournisseur.organisation_id", "l10_versions_proforma_fournisseur.site_id", "l10_versions_proforma_fournisseur.fournisseur_id"], name="fk_l10_evidence_version_scope"),
        sa.ForeignKeyConstraint(["deposee_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_evidence_actor_org"),
        sa.PrimaryKeyConstraint("id_piece", name="pk_l10_pieces_justificatives_proforma"),
        sa.UniqueConstraint("version_id", "sha256", name="uq_l10_quote_evidence_hash"),
        sa.UniqueConstraint("id_piece", "version_id", "organisation_id", name="uq_l10_quote_evidence_scope"),
    )
    op.create_index("ix_l10_evidence_version", "l10_pieces_justificatives_proforma", ["organisation_id", "version_id"])

    op.create_table(
        "l10_evenements_approvisionnement",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("type_agregat", sa.String(40), nullable=False),
        sa.Column("id_agregat", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("operation", sa.String(60), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("empreinte_requete", sa.String(64), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("revision_avant", sa.Integer(), nullable=True),
        sa.Column("revision_apres", sa.Integer(), nullable=True),
        sa.Column("avant", postgresql.JSONB(), nullable=True),
        sa.Column("apres", postgresql.JSONB(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(trim(operation)) > 0 AND length(trim(cle_idempotence)) > 0", name="ck_l10_event_key_nonempty"),
        sa.CheckConstraint("length(empreinte_requete) = 64", name="ck_l10_event_fingerprint"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_l10_event_actor_org"),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_l10_evenements_approvisionnement"),
        sa.UniqueConstraint("organisation_id", "operation", "cle_idempotence", name="uq_l10_event_idempotency"),
    )
    op.create_index("ix_l10_event_aggregate", "l10_evenements_approvisionnement", ["organisation_id", "type_agregat", "id_agregat", "cree_le"])

    # Nullable provenance keeps all existing P6 rows and behavior unchanged.
    op.add_column("p6_commandes_fournisseur", sa.Column("source_decision_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint("uq_p6_commande_source_decision_scope", "p6_commandes_fournisseur", ["id_commande", "source_decision_id", "organisation_id"])
    op.create_unique_constraint("uq_p6_commande_source_decision", "p6_commandes_fournisseur", ["source_decision_id"])
    op.create_foreign_key("fk_p6_commande_source_decision_scope", "p6_commandes_fournisseur", "l10_decisions_proforma", ["source_decision_id", "site_id", "fournisseur_id", "organisation_id"], ["id_decision", "site_id", "fournisseur_id", "organisation_id"])

    op.add_column("p6_lignes_commande_fournisseur", sa.Column("source_decision_id", sa.Uuid(), nullable=True))
    op.add_column("p6_lignes_commande_fournisseur", sa.Column("source_decision_line_id", sa.Uuid(), nullable=True))
    op.add_column("p6_lignes_commande_fournisseur", sa.Column("base_prix_snapshot", sa.String(16), nullable=True))
    op.add_column("p6_lignes_commande_fournisseur", sa.Column("quantite_gratuite_acceptee_snapshot", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_p6_line_source_decision_command", "p6_lignes_commande_fournisseur", "p6_commandes_fournisseur", ["commande_id", "source_decision_id", "organisation_id"], ["id_commande", "source_decision_id", "organisation_id"])
    op.create_foreign_key("fk_p6_line_source_decision_line", "p6_lignes_commande_fournisseur", "l10_lignes_decision_proforma", ["source_decision_line_id", "source_decision_id", "organisation_id", "produit_id", "conditionnement_id"], ["id_ligne_decision", "decision_id", "organisation_id", "produit_id", "conditionnement_id"])
    op.create_check_constraint("ck_p6_ligne_source_free_qty", "p6_lignes_commande_fournisseur", "quantite_gratuite_acceptee_snapshot IS NULL OR quantite_gratuite_acceptee_snapshot >= 0")
    op.create_check_constraint("ck_p6_ligne_source_free_qty_presence", "p6_lignes_commande_fournisseur", "(source_decision_id IS NULL) = (quantite_gratuite_acceptee_snapshot IS NULL)")
    op.create_check_constraint("ck_p6_ligne_source_decision_pair", "p6_lignes_commande_fournisseur", "(source_decision_id IS NULL) = (source_decision_line_id IS NULL)")
    op.create_check_constraint("ck_p6_ligne_source_price_basis", "p6_lignes_commande_fournisseur", "source_decision_id IS NULL OR (base_prix_snapshot IS NOT NULL AND base_prix_snapshot IN ('HT','TTC','NON_PRECISEE'))")
    op.create_check_constraint("ck_p6_ligne_base_price_value", "p6_lignes_commande_fournisseur", "base_prix_snapshot IS NULL OR base_prix_snapshot IN ('HT','TTC','NON_PRECISEE')")
    op.create_index("ix_p6_line_source_decision", "p6_lignes_commande_fournisseur", ["organisation_id", "source_decision_id"])

    # Stable, deterministic, idempotent catalog registration. No role links are inserted.
    bind = op.get_bind()
    for code, label in _PERMISSIONS:
        bind.execute(
            sa.text("""INSERT INTO permissions (id_permission, code, nom)
            VALUES (:id, :code, :label) ON CONFLICT (code) DO NOTHING""").bindparams(
                id=uuid5(_NAMESPACE, "permission:" + code), code=code, label=label
            )
        )
        registered_id = bind.execute(
            sa.text("SELECT id_permission FROM permissions WHERE code = :code").bindparams(code=code)
        ).scalar_one()
        if registered_id != uuid5(_NAMESPACE, "permission:" + code):
            raise RuntimeError(f"Permission code {code!r} is already registered with a different UUID")

    op.execute(_ALLOCATION_GUARD)
    op.execute("CREATE TRIGGER l10_allocation_quota_guard BEFORE INSERT OR UPDATE OR DELETE ON l10_allocations_besoin FOR EACH ROW EXECUTE FUNCTION l10_check_shared_paid_quota()")
    op.execute(_CONSULTATION_LINE_GUARD)
    op.execute("CREATE TRIGGER l10_consultation_line_immutable_guard BEFORE UPDATE OR DELETE ON l10_lignes_consultation_prix FOR EACH ROW EXECUTE FUNCTION l10_guard_transmitted_consultation_line()")
    op.execute(_VERSION_GUARD)
    op.execute("CREATE TRIGGER l10_quote_version_guard BEFORE UPDATE OR DELETE ON l10_versions_proforma_fournisseur FOR EACH ROW EXECUTE FUNCTION l10_immutable_submitted_quote_version()")
    op.execute(_QUOTE_LINE_GUARD)
    op.execute("CREATE TRIGGER l10_quote_line_guard BEFORE UPDATE OR DELETE ON l10_lignes_proforma_fournisseur FOR EACH ROW EXECUTE FUNCTION l10_immutable_submitted_quote_line()")
    op.execute(_QUOTE_LINE_SOURCE_GUARD)
    op.execute("CREATE TRIGGER l10_quote_line_source_guard BEFORE INSERT OR UPDATE ON l10_lignes_proforma_fournisseur FOR EACH ROW EXECUTE FUNCTION l10_validate_quote_line_source()")
    op.execute(_DECISION_GUARD)
    op.execute("CREATE TRIGGER l10_decision_actor_guard BEFORE INSERT ON l10_decisions_proforma FOR EACH ROW EXECUTE FUNCTION l10_validate_decision_actor()")
    op.execute(_DECISION_LINE_GUARD)
    op.execute("CREATE TRIGGER l10_decision_line_bounds_guard BEFORE INSERT OR UPDATE ON l10_lignes_decision_proforma FOR EACH ROW EXECUTE FUNCTION l10_validate_decision_line_bounds()")
    op.execute(_APPEND_ONLY_GUARD)
    op.execute("CREATE TRIGGER l10_events_no_update_delete BEFORE UPDATE OR DELETE ON l10_evenements_approvisionnement FOR EACH ROW EXECUTE FUNCTION l10_reject_event_mutation()")


_ALLOCATION_GUARD = r"""
CREATE FUNCTION l10_check_shared_paid_quota() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  need_qty bigint;
  other_active bigint;
  accepted_paid bigint;
  accepted_free bigint;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'L10 allocations are ledger records and cannot be deleted';
  END IF;
  UPDATE l10_lignes_consultation_prix
    SET revision_allocation = revision_allocation + 1
    WHERE id_ligne = NEW.ligne_consultation_id AND organisation_id = NEW.organisation_id
    RETURNING quantite_demandee_payante INTO need_qty;
  IF NOT FOUND THEN RAISE EXCEPTION 'L10 consultation line not found in organization scope'; END IF;

  SELECT quantite_payante_acceptee, quantite_gratuite_acceptee
    INTO accepted_paid, accepted_free
    FROM l10_lignes_decision_proforma
    WHERE id_ligne_decision = NEW.decision_line_id
      AND decision_id = NEW.decision_id
      AND organisation_id = NEW.organisation_id
      AND ligne_consultation_id = NEW.ligne_consultation_id;
  IF NOT FOUND OR NEW.quantite_payante_allouee <> accepted_paid
     OR NEW.quantite_gratuite_allouee <> accepted_free THEN
    RAISE EXCEPTION 'L10 allocation must equal its accepted decision quantities';
  END IF;

  IF TG_OP = 'UPDATE' THEN
    IF NEW.id_allocation <> OLD.id_allocation
       OR NEW.organisation_id <> OLD.organisation_id
       OR NEW.decision_id <> OLD.decision_id
       OR NEW.decision_line_id <> OLD.decision_line_id
       OR NEW.ligne_consultation_id <> OLD.ligne_consultation_id
       OR NEW.quantite_payante_allouee <> OLD.quantite_payante_allouee
       OR NEW.quantite_gratuite_allouee <> OLD.quantite_gratuite_allouee
       OR NEW.quantite_payante_recue < OLD.quantite_payante_recue
       OR NEW.quantite_gratuite_recue < OLD.quantite_gratuite_recue
       OR NEW.quantite_payante_liberee < OLD.quantite_payante_liberee
       OR NEW.quantite_gratuite_liberee < OLD.quantite_gratuite_liberee THEN
      RAISE EXCEPTION 'L10 allocation identity and allocated quantities are immutable; counters are monotonic';
    END IF;
  END IF;

  SELECT COALESCE(SUM(quantite_payante_allouee - quantite_payante_liberee), 0)
    INTO other_active FROM l10_allocations_besoin
    WHERE organisation_id = NEW.organisation_id
      AND ligne_consultation_id = NEW.ligne_consultation_id
      AND id_allocation <> NEW.id_allocation;
  IF other_active + NEW.quantite_payante_allouee - NEW.quantite_payante_liberee > need_qty THEN
    RAISE EXCEPTION 'L10 shared paid requirement exceeded'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_l10_shared_paid_quota';
  END IF;
  RETURN NEW;
END $$
"""

_VERSION_GUARD = r"""
CREATE FUNCTION l10_immutable_submitted_quote_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.statut <> 'BROUILLON' THEN RAISE EXCEPTION 'Submitted L10 quote versions are immutable'; END IF;
    RETURN OLD;
  END IF;
  IF OLD.statut <> 'BROUILLON' THEN
    IF (to_jsonb(NEW) - 'statut') IS DISTINCT FROM (to_jsonb(OLD) - 'statut')
       OR NEW.statut NOT IN ('REMPLACEE','EXPIREE') THEN
      RAISE EXCEPTION 'Submitted L10 quote versions are immutable';
    END IF;
  END IF;
  RETURN NEW;
END $$
"""

_QUOTE_LINE_GUARD = r"""
CREATE FUNCTION l10_immutable_submitted_quote_line() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE version_status text;
BEGIN
  SELECT statut INTO version_status FROM l10_versions_proforma_fournisseur
    WHERE id_version = OLD.version_id AND organisation_id = OLD.organisation_id;
  IF version_status <> 'BROUILLON' THEN
    RAISE EXCEPTION 'Lines of a submitted L10 quote version are immutable';
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END $$
"""

_APPEND_ONLY_GUARD = r"""
CREATE FUNCTION l10_reject_event_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'L10 audit events are append-only';
END $$
"""

_DECISION_GUARD = r"""
CREATE FUNCTION l10_validate_decision_actor() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE quote_actor uuid; quote_depositor uuid; quote_status text; quote_revision integer; quote_basis text;
BEGIN
  SELECT saisie_par, depose_par, statut, revision, base_prix
    INTO quote_actor, quote_depositor, quote_status, quote_revision, quote_basis
    FROM l10_versions_proforma_fournisseur
    WHERE id_version = NEW.version_id AND organisation_id = NEW.organisation_id
    FOR UPDATE;
  IF NOT FOUND OR quote_status <> 'DEPOSEE' OR quote_revision <> NEW.revision_version_attendue THEN
    RAISE EXCEPTION 'L10 decision requires the current deposited version';
  END IF;
  IF quote_actor = NEW.acteur_id THEN
    RAISE EXCEPTION 'L10 commercial decision actor must differ from proforma submitter (saisie_par)'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_l10_decision_actor_separation';
  END IF;
  IF quote_depositor = NEW.acteur_id THEN
    RAISE EXCEPTION 'L10 commercial decision actor must differ from proforma depositor (depose_par)'
      USING ERRCODE = '23514', CONSTRAINT = 'ck_l10_decision_actor_separation';
  END IF;
  IF NEW.resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT')
     AND quote_basis = 'NON_PRECISEE'
     AND length(trim(COALESCE(NEW.justification_base_non_precisee, ''))) = 0 THEN
    RAISE EXCEPTION 'L10 NON_PRECISEE acceptance requires an explicit justification';
  END IF;
  RETURN NEW;
END $$
"""

_DECISION_LINE_GUARD = r"""
CREATE FUNCTION l10_validate_decision_line_bounds() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE offered_paid bigint; offered_free bigint; requested_paid bigint;
BEGIN
  SELECT quantite_payante_proposee, quantite_gratuite_proposee,
         quantite_demandee_payante_snapshot
    INTO offered_paid, offered_free, requested_paid
    FROM l10_lignes_proforma_fournisseur
    WHERE id_ligne_proforma = NEW.ligne_proforma_id
      AND version_id = NEW.version_id
      AND organisation_id = NEW.organisation_id;
  IF NOT FOUND OR NEW.quantite_payante_acceptee > offered_paid
     OR NEW.quantite_gratuite_acceptee > offered_free
     OR NEW.quantite_payante_acceptee > requested_paid THEN
    RAISE EXCEPTION 'L10 accepted quantities exceed the deposited offer or requested need';
  END IF;
  IF NEW.resultat_ligne = 'REFUSEE'
     AND (NEW.quantite_payante_acceptee <> 0 OR NEW.quantite_gratuite_acceptee <> 0) THEN
    RAISE EXCEPTION 'A refused L10 line cannot carry accepted quantities';
  END IF;
  IF NEW.quantite_payante_acceptee = 0 AND NEW.quantite_gratuite_acceptee > 0
     AND length(trim(COALESCE(NEW.justification, ''))) = 0 THEN
    RAISE EXCEPTION 'L10 free-only acceptance requires an explicit justification';
  END IF;
  RETURN NEW;
END $$
"""

_CONSULTATION_LINE_GUARD = r"""
CREATE FUNCTION l10_guard_transmitted_consultation_line() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE consultation_status text;
BEGIN
  SELECT statut INTO consultation_status FROM l10_consultations_prix
    WHERE id_consultation = OLD.consultation_id
      AND organisation_id = OLD.organisation_id
      AND site_id = OLD.site_id;
  IF TG_OP = 'DELETE' THEN
    IF consultation_status <> 'BROUILLON' THEN
      RAISE EXCEPTION 'Lines of a transmitted L10 consultation are immutable';
    END IF;
    RETURN OLD;
  END IF;
  IF consultation_status <> 'BROUILLON'
     AND (to_jsonb(NEW) - 'revision_allocation') IS DISTINCT FROM (to_jsonb(OLD) - 'revision_allocation') THEN
    RAISE EXCEPTION 'Lines of a transmitted L10 consultation are immutable';
  END IF;
  IF NEW.revision_allocation < OLD.revision_allocation THEN
    RAISE EXCEPTION 'L10 allocation revision is monotonic';
  END IF;
  RETURN NEW;
END $$
"""

_QUOTE_LINE_SOURCE_GUARD = r"""
CREATE FUNCTION l10_validate_quote_line_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE requested_paid bigint;
BEGIN
  SELECT quantite_demandee_payante INTO requested_paid
    FROM l10_lignes_consultation_prix
    WHERE id_ligne = NEW.ligne_consultation_id
      AND consultation_id = NEW.consultation_id
      AND organisation_id = NEW.organisation_id
      AND produit_id = NEW.produit_id
      AND conditionnement_id = NEW.conditionnement_id;
  IF NOT FOUND OR requested_paid <> NEW.quantite_demandee_payante_snapshot THEN
    RAISE EXCEPTION 'L10 supplier quote line must preserve the consultation source quantity and identity';
  END IF;
  RETURN NEW;
END $$
"""


def downgrade() -> None:
    """Do not reverse L10 schema automatically.

    Decisions, allocations and audit rows are evidence. A disposable qualification
    database must be discarded as a whole after identity verification instead.
    """
    raise NotImplementedError(
        "L10-02 is not automatically reversible; discard only the verified disposable database."
    )
