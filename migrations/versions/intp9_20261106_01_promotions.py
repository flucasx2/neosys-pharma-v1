"""Promotions P9 : périodes, périmètres, éligibilité, versions immuables."""
from alembic import op
import sqlalchemy as sa
from uuid import UUID, uuid5

revision = "intp9_20261106_01"
down_revision = "20261028_02"
branch_labels = None
depends_on = None

PERMISSIONS = (
    ("promotion.consulter", "Consulter les promotions autorisées"),
    ("promotion.gerer", "Créer, configurer et prévisualiser les promotions"),
)
NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")


def upgrade():
    op.create_table("p9_promotions",
        sa.Column("id_promotion", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("nom", sa.String(200), nullable=False),
        sa.Column("type_avantage", sa.String(24), nullable=False),
        sa.Column("taux", sa.Numeric(7, 4), nullable=False),
        sa.Column("debut", sa.Date(), nullable=False),
        sa.Column("fin", sa.Date(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("modifie_par", sa.Uuid(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id_promotion"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.UniqueConstraint("organisation_id", "code", name="uq_p9_promotion_org_code"),
        sa.UniqueConstraint("id_promotion", "organisation_id", name="uq_p9_promotion_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_promotion_creator_org"),
        sa.ForeignKeyConstraint(["modifie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_promotion_editor_org"),
        sa.CheckConstraint("type_avantage = 'POURCENTAGE'", name="ck_p9_promotion_type"),
        sa.CheckConstraint("taux > 0 AND taux <= 100", name="ck_p9_promotion_rate"),
        sa.CheckConstraint("fin IS NULL OR fin >= debut", name="ck_p9_promotion_period"),
        sa.CheckConstraint("version >= 1", name="ck_p9_promotion_version"),
    )
    op.create_index("ix_p9_promotions_organisation_id", "p9_promotions", ["organisation_id"])
    op.create_table("p9_promotion_sites",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False), sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_site_promotion_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p9_site_site_org"),
        sa.UniqueConstraint("promotion_id", "site_id", name="uq_p9_promotion_site"),
    )
    op.create_index("ix_p9_promotion_sites_organisation_id", "p9_promotion_sites", ["organisation_id"])
    op.create_index("ix_p9_promotion_sites_promotion_id", "p9_promotion_sites", ["promotion_id"])
    op.create_index("ix_p9_promotion_sites_site_id", "p9_promotion_sites", ["site_id"])
    op.create_table("p9_promotion_lines",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False), sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id"), sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_line_promotion_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_line_product_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_line_pack_product_org"),
        sa.UniqueConstraint("id", "organisation_id", name="uq_p9_line_org"),
        sa.UniqueConstraint("promotion_id", "produit_id", "conditionnement_id", name="uq_p9_line_target"),
    )
    op.create_index("ix_p9_promotion_lines_organisation_id", "p9_promotion_lines", ["organisation_id"])
    op.create_index("ix_p9_promotion_lines_promotion_id", "p9_promotion_lines", ["promotion_id"])
    op.create_index("ix_p9_promotion_lines_produit_id", "p9_promotion_lines", ["produit_id"])
    op.create_index("ix_p9_promotion_lines_conditionnement_id", "p9_promotion_lines", ["conditionnement_id"])
    op.create_table("p9_promotion_versions",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False), sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False), sa.Column("snapshot_hash", sa.String(64), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=False), sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_version_promotion_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_version_author_org"),
        sa.UniqueConstraint("promotion_id", "version", name="uq_p9_promotion_version"),
        sa.CheckConstraint("version >= 1", name="ck_p9_version_positive"),
        sa.CheckConstraint("length(snapshot_hash) = 64", name="ck_p9_version_hash"),
    )
    op.create_index("ix_p9_promotion_versions_organisation_id", "p9_promotion_versions", ["organisation_id"])
    op.create_index("ix_p9_promotion_versions_promotion_id", "p9_promotion_versions", ["promotion_id"])

    connection = op.get_bind()
    for table_name, fields in (("permissions", ("id_permission", "code", "nom")),):
        table = sa.table(table_name, *(sa.column(name, sa.Uuid() if name == "id_permission" else sa.String()) for name in fields))
        for code, label in PERMISSIONS:
            key = uuid5(NAMESPACE, "permission:" + code)
            exists = connection.execute(sa.select(table.c.id_permission).where(table.c.code == code)).first()
            if not exists:
                connection.execute(table.insert().values(id_permission=key, code=code, nom=label))

    trigger = "p9_promotion_versions_immutable"
    if connection.dialect.name == "sqlite":
        op.execute(f"CREATE TRIGGER {trigger}_update BEFORE UPDATE ON p9_promotion_versions BEGIN SELECT RAISE(ABORT, 'Promotion version immuable'); END")
        op.execute(f"CREATE TRIGGER {trigger}_delete BEFORE DELETE ON p9_promotion_versions BEGIN SELECT RAISE(ABORT, 'Promotion version immuable'); END")
    elif connection.dialect.name == "postgresql":
        op.execute(f"CREATE OR REPLACE FUNCTION {trigger}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Promotion version immuable'; END $$")
        op.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON p9_promotion_versions FOR EACH ROW EXECUTE FUNCTION {trigger}()")


def downgrade():
    connection = op.get_bind()
    trigger = "p9_promotion_versions_immutable"
    if connection.dialect.name == "sqlite":
        op.execute(f"DROP TRIGGER IF EXISTS {trigger}_update")
        op.execute(f"DROP TRIGGER IF EXISTS {trigger}_delete")
    elif connection.dialect.name == "postgresql":
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON p9_promotion_versions")
        op.execute(f"DROP FUNCTION IF EXISTS {trigger}()")
    op.drop_index("ix_p9_promotion_versions_promotion_id", table_name="p9_promotion_versions")
    op.drop_index("ix_p9_promotion_versions_organisation_id", table_name="p9_promotion_versions")
    op.drop_table("p9_promotion_versions")
    op.drop_index("ix_p9_promotion_lines_conditionnement_id", table_name="p9_promotion_lines")
    op.drop_index("ix_p9_promotion_lines_produit_id", table_name="p9_promotion_lines")
    op.drop_index("ix_p9_promotion_lines_promotion_id", table_name="p9_promotion_lines")
    op.drop_index("ix_p9_promotion_lines_organisation_id", table_name="p9_promotion_lines")
    op.drop_table("p9_promotion_lines")
    op.drop_index("ix_p9_promotion_sites_site_id", table_name="p9_promotion_sites")
    op.drop_index("ix_p9_promotion_sites_promotion_id", table_name="p9_promotion_sites")
    op.drop_index("ix_p9_promotion_sites_organisation_id", table_name="p9_promotion_sites")
    op.drop_table("p9_promotion_sites")
    op.drop_index("ix_p9_promotions_organisation_id", table_name="p9_promotions")
    op.drop_table("p9_promotions")
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    connection.execute(permissions.delete().where(permissions.c.id_permission.in_([uuid5(NAMESPACE, "permission:" + code) for code, _ in PERMISSIONS])))
