"""P9-02 : provenance des imports confirmés et idempotence par empreinte."""
from uuid import UUID, uuid5

from alembic import op
import sqlalchemy as sa

revision = "intp9_20261106_02"
down_revision = "intp9_20261106_01"
branch_labels = None
depends_on = None

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
PERMISSION = ("promotion.importer", "Prévisualiser et importer des promotions depuis un fichier")


def upgrade():
    op.create_table("p9_import_promotions",
        sa.Column("id_import", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("nom_fichier", sa.String(200), nullable=False),
        sa.Column("format", sa.String(4), nullable=False),
        sa.Column("empreinte_fichier", sa.String(64), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total_lignes", sa.Integer(), nullable=False),
        sa.Column("compteurs", sa.JSON(), nullable=False),
        sa.Column("sites_ids", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_import_author_org"),
        sa.UniqueConstraint("id_import", "organisation_id", name="uq_p9_import_promotion_org"),
        sa.UniqueConstraint("organisation_id", "empreinte_fichier", name="uq_p9_import_promotion_file"),
        sa.CheckConstraint("format IN ('CSV', 'XLSX')", name="ck_p9_import_format"),
        sa.CheckConstraint("length(empreinte_fichier) = 64", name="ck_p9_import_hash"),
    )
    op.create_index("ix_p9_import_promotions_organisation_id", "p9_import_promotions", ["organisation_id"])
    op.create_table("p9_import_promotion_lines",
        sa.Column("id_ligne", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("numero_ligne", sa.Integer(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("donnees_source", sa.JSON(), nullable=False),
        sa.Column("statut", sa.String(16), nullable=False),
        sa.Column("motifs", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id_ligne"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["import_id", "organisation_id"], ["p9_import_promotions.id_import", "p9_import_promotions.organisation_id"], name="fk_p9_import_line_parent_org"),
        sa.ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_import_line_promotion_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_import_line_product_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_import_line_pack_product_org"),
        sa.UniqueConstraint("import_id", "numero_ligne", name="uq_p9_import_line_number"),
    )
    for field in ("organisation_id", "import_id", "promotion_id", "produit_id", "conditionnement_id"):
        op.create_index(f"ix_p9_import_promotion_lines_{field}", "p9_import_promotion_lines", [field])

    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()),
                           sa.column("code", sa.String()), sa.column("nom", sa.String()))
    connection = op.get_bind()
    if not connection.execute(sa.select(permissions.c.id_permission).where(
            permissions.c.code == PERMISSION[0])).first():
        connection.execute(permissions.insert().values(
            id_permission=uuid5(NAMESPACE, "permission:" + PERMISSION[0]),
            code=PERMISSION[0], nom=PERMISSION[1]))


def downgrade():
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    op.get_bind().execute(permissions.delete().where(
        permissions.c.id_permission == uuid5(NAMESPACE, "permission:" + PERMISSION[0])))
    for field in ("conditionnement_id", "produit_id", "promotion_id", "import_id", "organisation_id"):
        op.drop_index(f"ix_p9_import_promotion_lines_{field}", table_name="p9_import_promotion_lines")
    op.drop_table("p9_import_promotion_lines")
    op.drop_index("ix_p9_import_promotions_organisation_id", table_name="p9_import_promotions")
    op.drop_table("p9_import_promotions")
