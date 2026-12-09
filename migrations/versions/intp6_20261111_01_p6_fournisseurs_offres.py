"""P6 fournisseurs et offres d’approvisionnement.

Revision ID: intp6_20261111_01
Revises: intp9_20261107_05
"""
from uuid import UUID, uuid5
from alembic import op
import sqlalchemy as sa

revision = "intp6_20261111_01"
down_revision = "intp9_20261107_05"
branch_labels = None
depends_on = None

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
PERMISSIONS = (
    ("fournisseur.consulter", "Consulter les fournisseurs et leurs offres d’approvisionnement"),
    ("fournisseur.gerer", "Gérer les fournisseurs, conditions et offres d’approvisionnement"),
)


def upgrade():
    bind = op.get_bind()
    op.create_table(
        "fournisseurs",
        sa.Column("id_fournisseur", sa.Uuid(), primary_key=True),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("nom", sa.String(200), nullable=False),
        sa.Column("raison_sociale", sa.String(200)),
        sa.Column("contact", sa.String(200)),
        sa.Column("telephone", sa.String(80)),
        sa.Column("email", sa.String(254)),
        sa.Column("adresse", sa.String(1000)),
        sa.Column("actif", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("modifie_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_fournisseur_organisation"),
        sa.UniqueConstraint("organisation_id", "code", name="uq_fournisseur_organisation_code"),
        sa.UniqueConstraint("id_fournisseur", "organisation_id", name="uq_fournisseur_parent"),
    )
    op.create_index("ix_fournisseurs_organisation_id", "fournisseurs", ["organisation_id"])
    op.create_index("ix_fournisseurs_nom", "fournisseurs", ["nom"])

    op.create_table(
        "conditions_commerciales_fournisseur",
        sa.Column("id_conditions", sa.Uuid(), primary_key=True),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("date_debut", sa.Date(), nullable=False),
        sa.Column("date_fin", sa.Date()),
        sa.Column("conditions", sa.Text(), nullable=False),
        sa.Column("reference_document", sa.String(200)),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_conditions_fournisseur_org"),
        sa.UniqueConstraint("fournisseur_id", "version", name="uq_conditions_fournisseur_version"),
        sa.UniqueConstraint("id_conditions", "fournisseur_id", "organisation_id", name="uq_conditions_parent"),
        sa.CheckConstraint("version > 0", name="ck_conditions_version_positive"),
        sa.CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_conditions_dates"),
    )
    op.create_index("ix_conditions_commerciales_fournisseur_fournisseur_id", "conditions_commerciales_fournisseur", ["fournisseur_id"])
    op.create_index("ix_conditions_commerciales_fournisseur_organisation_id", "conditions_commerciales_fournisseur", ["organisation_id"])

    op.create_table(
        "produits_fournisseurs",
        sa.Column("id_offre", sa.Uuid(), primary_key=True),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("reference_fournisseur", sa.String(200)),
        sa.Column("date_debut", sa.Date(), nullable=False),
        sa.Column("date_fin", sa.Date()),
        sa.Column("actif", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("modifie_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_offre_fournisseur_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_offre_produit_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_offre_conditionnement_produit_org"),
        sa.UniqueConstraint("fournisseur_id", "conditionnement_id", name="uq_offre_fournisseur_conditionnement"),
        sa.UniqueConstraint("id_offre", "organisation_id", name="uq_offre_parent"),
        sa.CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_offre_dates"),
    )
    op.create_index("ix_produits_fournisseurs_organisation_id", "produits_fournisseurs", ["organisation_id"])
    op.create_index("ix_produits_fournisseurs_fournisseur_id", "produits_fournisseurs", ["fournisseur_id"])
    op.create_index("ix_produits_fournisseurs_produit_id", "produits_fournisseurs", ["produit_id"])
    op.create_index("ix_produits_fournisseurs_conditionnement_id", "produits_fournisseurs", ["conditionnement_id"])
    op.create_index("ix_offres_org_produit", "produits_fournisseurs", ["organisation_id", "produit_id"])

    for table_name, id_name, fk_name, version_constraint, check_constraint, body_columns in (
        ("tarifs_fournisseur", "id_tarif", "fk_tarif_offre_org", "uq_tarif_offre_version", "ck_tarif_valeurs", ("montant", "devise")),
        ("regles_ug_fournisseur", "id_regle_ug", "fk_ug_offre_org", "uq_ug_offre_version", "ck_ug_quantites", ("quantite_achetee", "quantite_gratuite")),
    ):
        columns = [sa.Column(id_name, sa.Uuid(), primary_key=True), sa.Column("organisation_id", sa.Uuid(), nullable=False), sa.Column("offre_id", sa.Uuid(), nullable=False), sa.Column("version", sa.Integer(), nullable=False), sa.Column("date_debut", sa.Date(), nullable=False), sa.Column("date_fin", sa.Date())]
        if table_name == "tarifs_fournisseur":
            columns += [sa.Column("montant", sa.Numeric(14, 2), nullable=False), sa.Column("devise", sa.String(3), nullable=False)]
        else:
            columns += [sa.Column("quantite_achetee", sa.Integer(), nullable=False), sa.Column("quantite_gratuite", sa.Integer(), nullable=False)]
        columns += [sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()), sa.ForeignKeyConstraint(["offre_id", "organisation_id"], ["produits_fournisseurs.id_offre", "produits_fournisseurs.organisation_id"], name=fk_name), sa.UniqueConstraint("offre_id", "version", name=version_constraint), sa.CheckConstraint("version > 0 AND montant >= 0" if table_name == "tarifs_fournisseur" else "version > 0 AND quantite_achetee > 0 AND quantite_gratuite > 0", name=check_constraint), sa.CheckConstraint("date_fin IS NULL OR date_fin >= date_debut", name="ck_tarif_dates" if table_name == "tarifs_fournisseur" else "ck_ug_dates")]
        if table_name == "tarifs_fournisseur":
            columns.append(sa.CheckConstraint("length(devise) = 3", name="ck_tarif_devise"))
        op.create_table(table_name, *columns)
        op.create_index(f"ix_{table_name}_organisation_id", table_name, ["organisation_id"])
        op.create_index(f"ix_{table_name}_offre_id", table_name, ["offre_id"])

    op.create_table(
        "evenements_fournisseur",
        sa.Column("id_evenement", sa.Uuid(), primary_key=True),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("type_objet", sa.String(40), nullable=False),
        sa.Column("id_objet", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("acteur_id", sa.Uuid()),
        sa.Column("avant", sa.JSON()),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_evenement_fournisseur_org"),
    )
    op.create_index("ix_evenements_fournisseur_organisation_id", "evenements_fournisseur", ["organisation_id"])
    op.create_index("ix_evenements_fournisseur_fournisseur_id", "evenements_fournisseur", ["fournisseur_id"])
    op.create_index("ix_evenement_fournisseur_date", "evenements_fournisseur", ["fournisseur_id", "cree_le"])

    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    for code, name in PERMISSIONS:
        if not bind.execute(sa.select(permissions.c.id_permission).where(permissions.c.code == code)).first():
            bind.execute(sa.insert(permissions).values(id_permission=uuid5(NAMESPACE, "permission:" + code), code=code, nom=name))


def downgrade():
    bind = op.get_bind()
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()))
    links = sa.table("roles_permissions", sa.column("permission_id", sa.Uuid()))
    ids = [uuid5(NAMESPACE, "permission:" + code) for code, _ in PERMISSIONS]
    bind.execute(sa.delete(links).where(links.c.permission_id.in_(ids)))
    bind.execute(sa.delete(permissions).where(permissions.c.code.in_([code for code, _ in PERMISSIONS])))
    op.drop_index("ix_evenement_fournisseur_date", table_name="evenements_fournisseur")
    op.drop_index("ix_evenements_fournisseur_fournisseur_id", table_name="evenements_fournisseur")
    op.drop_index("ix_evenements_fournisseur_organisation_id", table_name="evenements_fournisseur")
    op.drop_table("evenements_fournisseur")
    for table_name in ("regles_ug_fournisseur", "tarifs_fournisseur"):
        op.drop_index(f"ix_{table_name}_offre_id", table_name=table_name)
        op.drop_index(f"ix_{table_name}_organisation_id", table_name=table_name)
        op.drop_table(table_name)
    for name in ("ix_offres_org_produit", "ix_produits_fournisseurs_conditionnement_id", "ix_produits_fournisseurs_produit_id", "ix_produits_fournisseurs_fournisseur_id", "ix_produits_fournisseurs_organisation_id"):
        op.drop_index(name, table_name="produits_fournisseurs")
    op.drop_table("produits_fournisseurs")
    op.drop_index("ix_conditions_commerciales_fournisseur_organisation_id", table_name="conditions_commerciales_fournisseur")
    op.drop_index("ix_conditions_commerciales_fournisseur_fournisseur_id", table_name="conditions_commerciales_fournisseur")
    op.drop_table("conditions_commerciales_fournisseur")
    op.drop_index("ix_fournisseurs_nom", table_name="fournisseurs")
    op.drop_index("ix_fournisseurs_organisation_id", table_name="fournisseurs")
    op.drop_table("fournisseurs")
