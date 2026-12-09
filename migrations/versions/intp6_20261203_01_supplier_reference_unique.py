"""Prevent supplier reference collisions within an organisation.

This additive migration is prepared for a future disposable qualification only.
It deliberately refuses to proceed when existing mappings collide after trim/casefold.
"""
from alembic import op
import sqlalchemy as sa


revision = "intp6_20261203_01"
down_revision = "intp10_20261202_01"
branch_labels = None
depends_on = None

INDEX = "uq_offre_fournisseur_reference_normalisee"


def upgrade():
    bind = op.get_bind()
    duplicate = bind.execute(sa.text(
        "SELECT organisation_id, fournisseur_id, lower(trim(reference_fournisseur)), count(*) "
        "FROM produits_fournisseurs "
        "WHERE reference_fournisseur IS NOT NULL AND trim(reference_fournisseur) <> '' "
        "GROUP BY organisation_id, fournisseur_id, lower(trim(reference_fournisseur)) "
        "HAVING count(*) > 1 LIMIT 1"
    )).first()
    if duplicate:
        raise RuntimeError(
            "P6 supplier-reference uniqueness migration stopped: existing normalized "
            "supplier reference collision requires manual review."
        )
    predicate = sa.text("reference_fournisseur IS NOT NULL AND trim(reference_fournisseur) <> ''")
    op.create_index(
        INDEX, "produits_fournisseurs",
        ["organisation_id", "fournisseur_id", sa.text("lower(trim(reference_fournisseur))")],
        unique=True, postgresql_where=predicate, sqlite_where=predicate,
    )


def downgrade():
    op.drop_index(INDEX, table_name="produits_fournisseurs")
