"""P9 package composition: additive product marker and immutable version snapshots."""
from uuid import UUID, uuid5
from alembic import op
import sqlalchemy as sa

revision = "intp9_20261106_03"
down_revision = "intp9_20261106_02"
branch_labels = None
depends_on = None
NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
PERMISSION = ("paquetage.composition.gerer", "Définir et consulter les compositions de paquetages")

def upgrade():
    op.add_column("catalogue_produits", sa.Column("est_paquetage", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table("p9_package_compositions",
        sa.Column("id_composition", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False), sa.Column("version_courante", sa.Integer(), nullable=False),
        sa.Column("version_active", sa.Integer(), nullable=True), sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("id_composition"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_package_product_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_package_author_org"),
        sa.UniqueConstraint("id_composition", "organisation_id", name="uq_p9_package_composition_org"),
        sa.UniqueConstraint("organisation_id", "produit_id", name="uq_p9_package_product"),
        sa.CheckConstraint("version_courante >= 1", name="ck_p9_package_current_version"))
    op.create_index("ix_p9_package_compositions_organisation_id", "p9_package_compositions", ["organisation_id"])
    op.create_index("ix_p9_package_compositions_produit_id", "p9_package_compositions", ["produit_id"])
    op.create_table("p9_package_composition_versions",
        sa.Column("id_version", sa.Uuid(), nullable=False), sa.Column("composition_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("numero_version", sa.Integer(), nullable=False), sa.Column("debut", sa.Date(), nullable=False), sa.Column("fin", sa.Date(), nullable=True),
        sa.Column("auteur_id", sa.Uuid(), nullable=False), sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False), sa.Column("instantane", sa.JSON(), nullable=False), sa.PrimaryKeyConstraint("id_version"),
        sa.ForeignKeyConstraint(["composition_id", "organisation_id"], ["p9_package_compositions.id_composition", "p9_package_compositions.organisation_id"], name="fk_p9_package_version_parent_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_package_version_author_org"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]), sa.UniqueConstraint("composition_id", "numero_version", name="uq_p9_package_version_number"),
        sa.UniqueConstraint("id_version", "organisation_id", name="uq_p9_package_version_org"),
        sa.UniqueConstraint("id_version", "composition_id", "organisation_id", name="uq_p9_package_version_composition_org"),
        sa.CheckConstraint("numero_version >= 1", name="ck_p9_package_version_number"),
        sa.CheckConstraint("fin IS NULL OR fin >= debut", name="ck_p9_package_version_period"), sa.CheckConstraint("length(empreinte) = 64", name="ck_p9_package_version_hash"))
    for field in ("composition_id", "organisation_id"):
        op.create_index(f"ix_p9_package_composition_versions_{field}", "p9_package_composition_versions", [field])
    op.create_table("p9_package_composition_lines",
        sa.Column("id_ligne", sa.Uuid(), nullable=False), sa.Column("version_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False), sa.Column("conditionnement_id", sa.Uuid(), nullable=False), sa.Column("quantite", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id_ligne"), sa.ForeignKeyConstraint(["version_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.organisation_id"], name="fk_p9_package_line_version_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p9_package_line_product_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p9_package_line_pack_product_org"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"]), sa.UniqueConstraint("version_id", "produit_id", "conditionnement_id", name="uq_p9_package_line_component"),
        sa.CheckConstraint("quantite > 0", name="ck_p9_package_line_quantity"))
    for field in ("version_id", "organisation_id"):
        op.create_index(f"ix_p9_package_composition_lines_{field}", "p9_package_composition_lines", [field])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p9_reject_package_history_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P9 package history is append-only'; END $$""")
        for table in ("p9_package_composition_versions", "p9_package_composition_lines"):
            op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION p9_reject_package_history_change()")
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    connection = op.get_bind()
    if not connection.execute(sa.select(permissions.c.id_permission).where(permissions.c.code == PERMISSION[0])).first():
        connection.execute(permissions.insert().values(id_permission=uuid5(NAMESPACE, "permission:" + PERMISSION[0]), code=PERMISSION[0], nom=PERMISSION[1]))

def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for table in ("p9_package_composition_versions", "p9_package_composition_lines"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
        op.execute("DROP FUNCTION IF EXISTS p9_reject_package_history_change()")
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    op.get_bind().execute(permissions.delete().where(permissions.c.id_permission == uuid5(NAMESPACE, "permission:" + PERMISSION[0])))
    for field in ("organisation_id", "version_id"): op.drop_index(f"ix_p9_package_composition_lines_{field}", table_name="p9_package_composition_lines")
    op.drop_table("p9_package_composition_lines")
    for field in ("organisation_id", "composition_id"): op.drop_index(f"ix_p9_package_composition_versions_{field}", table_name="p9_package_composition_versions")
    op.drop_table("p9_package_composition_versions")
    for field in ("produit_id", "organisation_id"): op.drop_index(f"ix_p9_package_compositions_{field}", table_name="p9_package_compositions")
    op.drop_table("p9_package_compositions")
    op.drop_column("catalogue_produits", "est_paquetage")
