"""Paramétrage de stock par site et listes de préparation P6-02.

Revision ID: intp6_20261111_02
Revises: intp6_20261111_01
"""
from alembic import op
import sqlalchemy as sa

revision = "intp6_20261111_02"
down_revision = "intp6_20261111_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "p6_parametrages_stock_site",
        sa.Column("id_parametrage", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("stock_minimum", sa.Integer(), nullable=False),
        sa.Column("stock_cible", sa.Integer(), nullable=False),
        sa.Column("quantite_habituelle", sa.Integer()),
        sa.Column("actif", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("date_prise_effet", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("modifie_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("stock_minimum >= 0 AND stock_cible >= stock_minimum", name="ck_p6_param_seuils"),
        sa.CheckConstraint("quantite_habituelle IS NULL OR quantite_habituelle >= 0", name="ck_p6_param_quantite_habituelle"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_param_organisation"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_param_site_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_param_produit_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_param_pack_org"),
        sa.ForeignKeyConstraint(["cree_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_param_cree_par"),
        sa.ForeignKeyConstraint(["modifie_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_param_modifie_par"),
        sa.PrimaryKeyConstraint("id_parametrage", name="pk_p6_parametrages_stock_site"),
        sa.UniqueConstraint("id_parametrage", "organisation_id", name="uq_p6_param_org"),
        sa.UniqueConstraint("site_id", "conditionnement_id", name="uq_p6_param_site_conditionnement"),
    )
    op.create_index("ix_p6_param_org_site", "p6_parametrages_stock_site", ["organisation_id", "site_id", "actif"])
    for table, pk in (("organisation_id", "organisation_id"), ("site_id", "site_id"), ("produit_id", "produit_id"), ("conditionnement_id", "conditionnement_id")):
        op.create_index(f"ix_p6_parametrages_stock_site_{table}", "p6_parametrages_stock_site", [pk])

    op.create_table(
        "p6_listes_commande",
        sa.Column("id_liste", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("nom", sa.String(200), nullable=False),
        sa.Column("statut", sa.String(30), server_default="EN_PREPARATION", nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("statut = 'EN_PREPARATION'", name="ck_p6_liste_statut"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_liste_organisation"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_liste_site_org"),
        sa.ForeignKeyConstraint(["cree_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_liste_cree_par"),
        sa.PrimaryKeyConstraint("id_liste", name="pk_p6_listes_commande"),
        sa.UniqueConstraint("id_liste", "organisation_id", name="uq_p6_liste_org"),
    )
    op.create_index("ix_p6_liste_org_site_date", "p6_listes_commande", ["organisation_id", "site_id", "cree_le"])
    op.create_index("ix_p6_listes_commande_organisation_id", "p6_listes_commande", ["organisation_id"])
    op.create_index("ix_p6_listes_commande_site_id", "p6_listes_commande", ["site_id"])

    op.create_table(
        "p6_lignes_liste_commande",
        sa.Column("id_ligne", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("liste_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("quantite", sa.Integer(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("quantite > 0", name="ck_p6_ligne_quantite"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_ligne_organisation"),
        sa.ForeignKeyConstraint(["liste_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_ligne_liste_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_ligne_produit_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_ligne_pack_org"),
        sa.PrimaryKeyConstraint("id_ligne", name="pk_p6_lignes_liste_commande"),
        sa.UniqueConstraint("liste_id", "conditionnement_id", name="uq_p6_ligne_liste_conditionnement"),
    )
    for col in ("organisation_id", "liste_id", "produit_id", "conditionnement_id"):
        op.create_index(f"ix_p6_lignes_liste_commande_{col}", "p6_lignes_liste_commande", [col])

    op.create_table(
        "p6_evenements_reapprovisionnement",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("type_objet", sa.String(40), nullable=False),
        sa.Column("id_objet", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("avant", sa.JSON()),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_event_organisation"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_event_site_org"),
        sa.ForeignKeyConstraint(["acteur_id"], ["utilisateurs.id_utilisateur"], name="fk_p6_event_acteur"),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p6_evenements_reapprovisionnement"),
    )
    op.create_index("ix_p6_event_org_site_date", "p6_evenements_reapprovisionnement", ["organisation_id", "site_id", "cree_le"])
    for col in ("organisation_id", "site_id", "id_objet"):
        op.create_index(f"ix_p6_evenements_reapprovisionnement_{col}", "p6_evenements_reapprovisionnement", [col])


def downgrade():
    op.drop_table("p6_evenements_reapprovisionnement")
    op.drop_table("p6_lignes_liste_commande")
    op.drop_table("p6_listes_commande")
    op.drop_table("p6_parametrages_stock_site")
