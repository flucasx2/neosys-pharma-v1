"""Store P7 draft lot allocations before their P3 movement exists."""
from alembic import op
import sqlalchemy as sa

revision = "intp7_20261124_02"
down_revision = "intp7_20261124_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "p7_lots_brouillon_reception",
        sa.Column("id_allocation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_reception_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("emplacement_id", sa.Uuid(), nullable=False),
        sa.Column("numero", sa.String(length=100), nullable=True),
        sa.Column("quantite_stock", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(length=40), nullable=False),
        sa.Column("facteur_numerateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("facteur_denominateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("peremption", sa.Date(), nullable=True),
        sa.Column("provenance", sa.JSON(), server_default="{}", nullable=False),
        sa.CheckConstraint("quantite_stock > 0", name="ck_p7_lot_brouillon_qte_positive"),
        sa.CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_lot_brouillon_facteur_positif"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_lot_brouillon_organisation"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_lot_brouillon_ligne_bon"),
        sa.ForeignKeyConstraint(["bon_id", "organisation_id", "site_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"], name="fk_p7_lot_brouillon_bon_site"),
        sa.ForeignKeyConstraint(["emplacement_id", "site_id"], ["emplacements.id_emplacement", "emplacements.site_id"], name="fk_p7_lot_brouillon_emplacement_site"),
        sa.ForeignKeyConstraint(["conditionnement_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.organisation_id"], name="fk_p7_lot_brouillon_pack_org"),
        sa.PrimaryKeyConstraint("id_allocation", name="pk_p7_lots_brouillon_reception"),
    )
    for col in ("organisation_id", "ligne_reception_id", "bon_id", "site_id", "conditionnement_id", "emplacement_id"):
        op.create_index(f"ix_p7_lots_brouillon_reception_{col}", "p7_lots_brouillon_reception", [col])
    op.create_index("ix_p7_lot_brouillon_bon_ligne", "p7_lots_brouillon_reception", ["organisation_id", "bon_id", "ligne_reception_id"])


def downgrade():
    op.drop_table("p7_lots_brouillon_reception")
