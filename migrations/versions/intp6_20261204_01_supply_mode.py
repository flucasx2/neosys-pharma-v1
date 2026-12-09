"""Add explicit procurement mode propagation from P6 through L10/P7/P3.

Additive only. Existing procurement and sourcing rows become LOCAL. Historical
P3 movements remain NULL because their procurement origin is not reliably known.
The migration registers one permission but deliberately assigns it to no role.
"""
from uuid import UUID, uuid5

from alembic import op
import sqlalchemy as sa


revision = "intp6_20261204_01"
down_revision = "intp6_20261203_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3d544667d")
_PERMISSION = (
    "commande_fournisseur.mode_approvisionnement.modifier",
    "Choisir et modifier le mode d’approvisionnement d’une commande fournisseur",
)


def _add_mode(table: str, *, nullable: bool = False, default: str | None = "LOCAL") -> None:
    op.add_column(
        table,
        sa.Column("mode_approvisionnement", sa.String(length=16), nullable=nullable,
                  server_default=sa.text("'LOCAL'") if default == "LOCAL" else None),
    )
    if default is not None:
        op.create_check_constraint(
            f"ck_{table}_mode_approvisionnement", table,
            "mode_approvisionnement IN ('LOCAL','IMPORTATION')",
        )


def upgrade() -> None:
    # Existing business records are explicitly classified as LOCAL; no inference
    # from supplier country or currency is performed. P3 history stays unknown.
    for table in (
        "p6_commandes_fournisseur",
        "l10_consultations_prix",
        "l10_demandes_fournisseurs",
        "l10_versions_proforma_fournisseur",
        "l10_decisions_proforma",
        "p7_bons_reception",
    ):
        _add_mode(table)
    _add_mode("stock_mouvements", nullable=True, default=None)
    op.create_check_constraint(
        "ck_stock_mouvements_supply_mode", "stock_mouvements",
        "mode_approvisionnement IS NULL OR mode_approvisionnement IN ('LOCAL','IMPORTATION')",
    )

    # The application enforces and audits mode changes; this database guard
    # prevents bypassing it after the order leaves draft or is linked to L10.
    op.execute("""
    CREATE FUNCTION p6_guard_procurement_mode_change() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.mode_approvisionnement IS DISTINCT FROM OLD.mode_approvisionnement
         AND (OLD.statut <> 'EN_PREPARATION'
              OR COALESCE(OLD.instantane_commercial->'workflow_l10', 'null'::jsonb) <> 'null'::jsonb) THEN
        RAISE EXCEPTION 'Le mode d’approvisionnement est immuable après démarrage du workflow ou validation.';
      END IF;
      RETURN NEW;
    END
    $$
    """)
    op.execute("""
    CREATE TRIGGER p6_procurement_mode_guard
    BEFORE UPDATE OF mode_approvisionnement ON p6_commandes_fournisseur
    FOR EACH ROW EXECUTE FUNCTION p6_guard_procurement_mode_change()
    """)

    bind = op.get_bind()
    bind.execute(
        sa.text("""INSERT INTO permissions (id_permission, code, nom)
        VALUES (:id, :code, :label) ON CONFLICT (code) DO NOTHING""").bindparams(
            id=uuid5(_NAMESPACE, "permission:" + _PERMISSION[0]),
            code=_PERMISSION[0], label=_PERMISSION[1],
        )
    )
    registered = bind.execute(
        sa.text("SELECT id_permission FROM permissions WHERE code=:code").bindparams(code=_PERMISSION[0])
    ).scalar_one()
    if registered != uuid5(_NAMESPACE, "permission:" + _PERMISSION[0]):
        raise RuntimeError("La permission de mode existe avec un UUID inattendu.")


def downgrade() -> None:
    bind = op.get_bind()
    # Downgrade is deliberately guarded: removing the columns would erase the
    # classification of historical P6/L10/P7 records and P3 traceability.
    for table in (
        "p6_commandes_fournisseur", "l10_consultations_prix",
        "l10_demandes_fournisseurs", "l10_versions_proforma_fournisseur",
        "l10_decisions_proforma", "p7_bons_reception",
    ):
        if bind.execute(sa.text(f"SELECT 1 FROM {table} WHERE mode_approvisionnement='IMPORTATION' LIMIT 1")).first():
            raise RuntimeError("Downgrade refusé : des données IMPORTATION seraient perdues.")
    if bind.execute(sa.text("SELECT 1 FROM stock_mouvements WHERE mode_approvisionnement IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Downgrade refusé : la traçabilité des mouvements P3 serait perdue.")

    op.execute("DROP TRIGGER IF EXISTS p6_procurement_mode_guard ON p6_commandes_fournisseur")
    op.execute("DROP FUNCTION IF EXISTS p6_guard_procurement_mode_change()")
    op.drop_constraint("ck_stock_mouvements_supply_mode", "stock_mouvements", type_="check")
    op.drop_column("stock_mouvements", "mode_approvisionnement")
    for table in reversed((
        "p6_commandes_fournisseur", "l10_consultations_prix",
        "l10_demandes_fournisseurs", "l10_versions_proforma_fournisseur",
        "l10_decisions_proforma", "p7_bons_reception",
    )):
        op.drop_constraint(f"ck_{table}_mode_approvisionnement", table, type_="check")
        op.drop_column(table, "mode_approvisionnement")
    # Permission catalog entries are retained by policy; no role mappings were
    # created by this revision.
