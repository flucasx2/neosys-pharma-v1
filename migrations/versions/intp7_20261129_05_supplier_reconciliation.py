"""Add optional supplier identities and immutable P7 reconciliation snapshot."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from uuid import UUID

revision = "intp7_20261129_05"
down_revision = "intp7_20261124_04"
branch_labels = None
depends_on = None

_PERMISSION = (UUID("b30dd91c-5924-5bc4-a9ca-9e897c99b4e1"),
               "fournisseur.rapprochement.gerer",
               "Créer et corriger les associations produit fournisseur")


def upgrade():
    op.add_column("produits_fournisseurs", sa.Column("cip_fournisseur", sa.String(100), nullable=True))
    op.add_column("produits_fournisseurs", sa.Column("designation_fournisseur", sa.String(300), nullable=True))
    op.add_column("produits_fournisseurs", sa.Column("conditionnement_fournisseur", sa.String(200), nullable=True))
    op.add_column("p7_lignes_bon_reception", sa.Column("snapshot_fournisseur", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.drop_constraint("ck_p7_event_action", "p7_evenements_reception", type_="check")
    op.create_check_constraint("ck_p7_event_action", "p7_evenements_reception", "action IN ('PREPARE','CONFIRME','ABANDONNE','OBS_MODIF')")
    op.execute("""
    CREATE OR REPLACE FUNCTION p7_reception_supplier_snapshot_immutable() RETURNS trigger
    LANGUAGE plpgsql AS $$ BEGIN
      IF OLD.snapshot_fournisseur IS DISTINCT FROM NEW.snapshot_fournisseur AND EXISTS (
        SELECT 1 FROM p7_bons_reception b WHERE b.id_bon = OLD.bon_id
          AND b.organisation_id = OLD.organisation_id AND b.statut = 'CONFIRME'
      ) THEN RAISE EXCEPTION 'Confirmed P7 supplier snapshot is immutable'; END IF;
      RETURN NEW;
    END $$
    """)
    op.execute("CREATE TRIGGER p7_supplier_snapshot_immutable BEFORE UPDATE ON p7_lignes_bon_reception FOR EACH ROW EXECUTE FUNCTION p7_reception_supplier_snapshot_immutable()")
    op.execute(sa.text("""
        INSERT INTO permissions (id_permission, code, nom)
        VALUES (:id, :code, :name)
        ON CONFLICT (code) DO NOTHING
    """).bindparams(id=_PERMISSION[0], code=_PERMISSION[1], name=_PERMISSION[2]))


def downgrade():
    """No automatic downgrade: issued reconciliation snapshots are historical evidence.

    Reversing this migration requires a separately reviewed forward-repair plan;
    silently dropping columns or permission data could erase accepted evidence.
    """
    raise NotImplementedError(
        "intp7_20261129_05 is intentionally non-reversible automatically; "
        "prepare a reviewed forward repair instead."
    )
