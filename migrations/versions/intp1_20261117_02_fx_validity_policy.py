"""Per-organization configurable freshness for indicative FX rates.

Revision ID: intp1_20261117_02
Revises: intp1_20261117_01
"""
from alembic import op
import sqlalchemy as sa

revision = "intp1_20261117_02"
down_revision = "intp1_20261117_01"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("p1_organisation_monnaie") as batch:
        batch.add_column(sa.Column("validite_taux_indicatif_heures", sa.Integer(), nullable=False, server_default="72"))
        batch.create_check_constraint("ck_p1_org_fx_validity_hours", "validite_taux_indicatif_heures BETWEEN 1 AND 168")


def downgrade():
    connection = op.get_bind()
    non_default = connection.execute(sa.text(
        "SELECT count(*) FROM p1_organisation_monnaie WHERE validite_taux_indicatif_heures <> 72"
    )).scalar_one()
    if non_default:
        raise RuntimeError("Refusing to discard customized P1 rate-validity settings")
    with op.batch_alter_table("p1_organisation_monnaie") as batch:
        batch.drop_constraint("ck_p1_org_fx_validity_hours", type_="check")
        batch.drop_column("validite_taux_indicatif_heures")
