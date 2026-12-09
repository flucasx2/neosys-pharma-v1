"""Fix PostgreSQL JSON type comparison in procurement-mode guard.

The original trigger used a JSON value with a JSONB literal in COALESCE.
This additive revision replaces only the function body; it does not update
business rows, the trigger attachment, permissions, or audit history.
"""
from alembic import op


revision = "intp6_20261204_02"
down_revision = "intp6_20261204_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION p6_guard_procurement_mode_change() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.mode_approvisionnement IS DISTINCT FROM OLD.mode_approvisionnement
         AND (
           OLD.statut <> 'EN_PREPARATION'
           OR COALESCE(
             OLD.instantane_commercial::jsonb -> 'workflow_l10',
             'null'::jsonb
           ) <> 'null'::jsonb
         ) THEN
        RAISE EXCEPTION 'Le mode d’approvisionnement est immuable après démarrage du workflow ou validation.'
          USING ERRCODE = '23514', CONSTRAINT = 'ck_p6_procurement_mode_locked';
      END IF;
      RETURN NEW;
    END
    $$
    """)


def downgrade() -> None:
    raise RuntimeError(
        "Cette correction de fonction PostgreSQL ne peut pas être annulée "
        "automatiquement : le downgrade réinstallerait le déclencheur défectueux."
    )
