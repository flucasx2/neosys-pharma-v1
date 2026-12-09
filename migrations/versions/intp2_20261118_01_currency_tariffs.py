"""Bind P2 tariff currencies to the active P1 currency reference."""
from alembic import op

revision = "intp2_20261118_01"
down_revision = "intp1_20261117_03"
branch_labels = None
depends_on = None


def upgrade():
    for table, name in (
        ("tarification_references", "fk_tarif_references_devise"),
        ("tarification_sites", "fk_tarif_sites_devise"),
        ("tarification_categories", "fk_tarif_categories_devise"),
        ("tarification_produits", "fk_tarif_produits_devise"),
    ):
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table(table) as batch:
                batch.create_foreign_key(name, "p1_devises", ["devise"], ["code"])
        else:
            op.create_foreign_key(name, table, "p1_devises", ["devise"], ["code"])


def downgrade():
    for table, name in (
        ("tarification_produits", "fk_tarif_produits_devise"),
        ("tarification_categories", "fk_tarif_categories_devise"),
        ("tarification_sites", "fk_tarif_sites_devise"),
        ("tarification_references", "fk_tarif_references_devise"),
    ):
        if op.get_bind().dialect.name == "sqlite":
            with op.batch_alter_table(table) as batch:
                batch.drop_constraint(name, type_="foreignkey")
        else:
            op.drop_constraint(name, table, type_="foreignkey")
