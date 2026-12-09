"""Persist explicit paid/free quantities for each P7 lot detail.

Revision ID: p7_20261214_01
Revises: p7_20261213_01
"""
from alembic import op
import sqlalchemy as sa

revision = "p7_20261214_01"
down_revision = "p7_20261213_01"
branch_labels = None
depends_on = None


_QUANTITY_COLUMN_NAMES = (
    "quantite_payante_commande", "quantite_gratuite_commande",
    "quantite_payante_stock", "quantite_gratuite_stock",
)


def _check_sql(total_column):
    columns = ("quantite_payante_commande", "quantite_gratuite_commande",
               "quantite_payante_stock", "quantite_gratuite_stock")
    null_state = " AND ".join(f"{column} IS NULL" for column in columns)
    complete_state = " AND ".join(f"{column} IS NOT NULL" for column in columns)
    return (
        f"(({null_state}) OR ({complete_state} "
        "AND quantite_payante_commande >= 0 AND quantite_gratuite_commande >= 0 "
        "AND quantite_payante_stock >= 0 AND quantite_gratuite_stock >= 0 "
        "AND quantite_payante_commande + quantite_gratuite_commande > 0 "
        f"AND quantite_payante_stock + quantite_gratuite_stock = {total_column} "
        "AND CAST(quantite_payante_stock AS NUMERIC) * facteur_denominateur = "
        "CAST(quantite_payante_commande AS NUMERIC) * facteur_numerateur "
        "AND CAST(quantite_gratuite_stock AS NUMERIC) * facteur_denominateur = "
        "CAST(quantite_gratuite_commande AS NUMERIC) * facteur_numerateur))"
    )


def upgrade():
    for table in ("p7_lots_brouillon_reception", "p7_details_lots_reception"):
        for name in _QUANTITY_COLUMN_NAMES:
            op.add_column(table, sa.Column(name, sa.BigInteger(), nullable=True))
        op.create_check_constraint(
            "ck_p7_lot_brouillon_ventilation" if table == "p7_lots_brouillon_reception"
            else "ck_p7_detail_ventilation",
            table,
            _check_sql("quantite_stock" if table == "p7_lots_brouillon_reception"
                       else "quantite_acceptee_stock"),
        )


def downgrade():
    op.drop_constraint("ck_p7_detail_ventilation", "p7_details_lots_reception", type_="check")
    op.drop_constraint("ck_p7_lot_brouillon_ventilation", "p7_lots_brouillon_reception", type_="check")
    for table in ("p7_details_lots_reception", "p7_lots_brouillon_reception"):
        for name in ("quantite_gratuite_stock", "quantite_payante_stock",
                     "quantite_gratuite_commande", "quantite_payante_commande"):
            op.drop_column(table, name)
