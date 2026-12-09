"""Allow a fresh immutable acquisition when a provider republishes the same date.

Revision ID: intp1_20261117_03
Revises: intp1_20261117_02
"""
from alembic import op
import sqlalchemy as sa

revision = "intp1_20261117_03"
down_revision = "intp1_20261117_02"
branch_labels = None
depends_on = None


def _restore_sqlite_rate_immutability():
    if op.get_bind().dialect.name == "sqlite":
        op.execute("CREATE TRIGGER p1_rate_immutable_update BEFORE UPDATE ON p1_taux_change BEGIN SELECT RAISE(ABORT, 'P1 monetary history is immutable'); END")
        op.execute("CREATE TRIGGER p1_rate_immutable_delete BEFORE DELETE ON p1_taux_change BEGIN SELECT RAISE(ABORT, 'P1 monetary history is immutable'); END")


def upgrade():
    with op.batch_alter_table("p1_taux_change") as batch:
        batch.drop_constraint("uq_p1_rate_daily_source", type_="unique")
    _restore_sqlite_rate_immutability()


def downgrade():
    duplicate = op.get_bind().execute(sa.text("""
        SELECT 1 FROM p1_taux_change
        GROUP BY organisation_id, devise_source, devise_cible, nature, source, date_valeur
        HAVING count(*) > 1 LIMIT 1
    """)).first()
    if duplicate:
        raise RuntimeError("Refusing to collapse repeated immutable P1 rate acquisitions")
    with op.batch_alter_table("p1_taux_change") as batch:
        batch.create_unique_constraint("uq_p1_rate_daily_source",
            ["organisation_id", "devise_source", "devise_cible", "nature", "source", "date_valeur"])
    _restore_sqlite_rate_immutability()
