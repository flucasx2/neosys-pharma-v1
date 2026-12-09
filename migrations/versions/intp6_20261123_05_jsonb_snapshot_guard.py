"""Compare validated P6 snapshots semantically on PostgreSQL.

Revision ID: intp6_20261123_05
Revises: intp2_20261119_01
"""
from alembic import op


revision = "intp6_20261123_05"
down_revision = "intp2_20261119_01"
branch_labels = None
depends_on = None


_FUNCTION = """
CREATE OR REPLACE FUNCTION p6_commande_proteger_historique() RETURNS trigger AS $$
DECLARE order_status text;
BEGIN
    IF TG_TABLE_NAME = 'p6_lignes_commande_fournisseur' THEN
        SELECT statut INTO order_status FROM p6_commandes_fournisseur
        WHERE id_commande = OLD.commande_id AND organisation_id = OLD.organisation_id FOR UPDATE;
        IF order_status IS DISTINCT FROM 'EN_PREPARATION' THEN
            RAISE EXCEPTION 'Les lignes d’une commande validée ou terminée sont immuables.';
        END IF;
        IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Les commandes sont conservées; utiliser une annulation tracée.';
    END IF;
    IF OLD.statut <> 'EN_PREPARATION' THEN
        IF NEW.organisation_id IS DISTINCT FROM OLD.organisation_id
           OR NEW.site_id IS DISTINCT FROM OLD.site_id
           OR NEW.fournisseur_id IS DISTINCT FROM OLD.fournisseur_id
           OR NEW.liste_source_id IS DISTINCT FROM OLD.liste_source_id
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.date_livraison_souhaitee IS DISTINCT FROM OLD.date_livraison_souhaitee
           OR NEW.total IS DISTINCT FROM OLD.total
           OR NEW.devise IS DISTINCT FROM OLD.devise
           OR NEW.instantane_commercial::jsonb IS DISTINCT FROM OLD.instantane_commercial::jsonb THEN
            RAISE EXCEPTION 'Les données commerciales validées sont immuables.';
        END IF;
        IF NEW.statut IS DISTINCT FROM OLD.statut AND NOT (
            (OLD.statut = 'VALIDEE' AND NEW.statut IN ('TRANSMISE','ANNULEE')) OR
            (OLD.statut = 'TRANSMISE' AND NEW.statut = 'ANNULEE')
        ) THEN
            RAISE EXCEPTION 'Transition de commande interdite.';
        END IF;
    ELSIF NEW.statut IS DISTINCT FROM OLD.statut AND NEW.statut NOT IN ('VALIDEE','ANNULEE') THEN
        RAISE EXCEPTION 'Transition de commande interdite.';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


_DOWNGRADE_FUNCTION = _FUNCTION.replace(
    "NEW.instantane_commercial::jsonb IS DISTINCT FROM OLD.instantane_commercial::jsonb",
    "NEW.instantane_commercial IS DISTINCT FROM OLD.instantane_commercial",
)


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_FUNCTION)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_DOWNGRADE_FUNCTION)
