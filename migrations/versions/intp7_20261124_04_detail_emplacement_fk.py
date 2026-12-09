"""Align P7 reception detail FK with the declared ORM mapping."""
from alembic import op

revision = "intp7_20261124_04"
down_revision = "intp7_20261124_03"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("p7_details_lots_reception") as batch:
        batch.create_foreign_key(
            "fk_p7_detail_emplacement_id", "emplacements", ["emplacement_id"], ["id_emplacement"]
        )


def downgrade():
    with op.batch_alter_table("p7_details_lots_reception") as batch:
        batch.drop_constraint("fk_p7_detail_emplacement_id", type_="foreignkey")
