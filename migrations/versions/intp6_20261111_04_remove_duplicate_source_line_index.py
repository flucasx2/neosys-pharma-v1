"""Remove one redundant P6 source-line index after explicit arbitration.

Revision ID: intp6_20261111_04
Revises: intp6_20261111_03
"""
import re

from alembic import op
import sqlalchemy as sa

revision = "intp6_20261111_04"
down_revision = "intp6_20261111_03"
branch_labels = None
depends_on = None

TABLE = "p6_lignes_commande_fournisseur"
REDUNDANT_INDEX = "ix_p6_lignes_commande_fournisseur_source_ligne_id"
PRESERVED_INDEXES = {
    "ix_p6_ligne_source": "source_ligne_id",
    "ix_p6_lignes_commande_fournisseur_source_liste_id": "source_liste_id",
}


def _assert_plain_index(bind, name: str, column: str) -> None:
    """Fail closed unless the named index is exactly a plain one-column btree."""
    inspector = sa.inspect(bind)
    indexes = {item["name"]: item for item in inspector.get_indexes(TABLE, schema="public")}
    item = indexes.get(name)
    if item is None:
        raise RuntimeError(f"Expected P6 index is absent: {name}")
    if item.get("column_names") != [column] or bool(item.get("unique")):
        raise RuntimeError(f"P6 index definition differs from the approved single-column index: {name}")

    catalog = bind.execute(sa.text("""
        SELECT am.amname, ix.indisunique, ix.indisprimary, ix.indisvalid, ix.indisready,
               ix.indnkeyatts, ix.indnatts, ix.indpred IS NULL, ix.indexprs IS NULL,
               pg_get_indexdef(ix.indexrelid)
        FROM pg_class idx
        JOIN pg_namespace ns ON ns.oid = idx.relnamespace
        JOIN pg_index ix ON ix.indexrelid = idx.oid
        JOIN pg_class tbl ON tbl.oid = ix.indrelid
        JOIN pg_am am ON am.oid = idx.relam
        WHERE ns.nspname = 'public' AND tbl.relname = :table AND idx.relname = :name
    """), {"table": TABLE, "name": name}).one_or_none()
    if catalog is None:
        raise RuntimeError(f"P6 index catalog entry is absent: {name}")
    method, unique, primary, valid, ready, key_count, attribute_count, no_predicate, no_expressions, definition = catalog
    expected = re.compile(
        rf'^CREATE INDEX "?{re.escape(name)}"? ON (?:\"?public\"?\.)?"?{re.escape(TABLE)}"? '
        rf'USING btree \(\"?{re.escape(column)}\"?\)$'
    )
    if (
        method != "btree" or unique or primary or not valid or not ready
        or key_count != 1 or attribute_count != 1 or not no_predicate or not no_expressions
        or not expected.fullmatch(definition)
    ):
        raise RuntimeError(f"P6 index has unexpected method, options, or definition: {name}")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        inspector = sa.inspect(bind)
        indexes = {item["name"]: item for item in inspector.get_indexes(TABLE)}
        expected = {**PRESERVED_INDEXES, REDUNDANT_INDEX: "source_ligne_id"}
        for name, column in expected.items():
            item = indexes.get(name)
            if item is None or item.get("column_names") != [column] or bool(item.get("unique")):
                raise RuntimeError(f"Expected P6 index definition is absent or unexpected: {name}")
        op.drop_index(REDUNDANT_INDEX, table_name=TABLE)
        return
    for name, column in PRESERVED_INDEXES.items():
        _assert_plain_index(bind, name, column)
    _assert_plain_index(bind, REDUNDANT_INDEX, "source_ligne_id")
    op.drop_index(REDUNDANT_INDEX, table_name=TABLE, schema="public")

def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        inspector = sa.inspect(bind)
        indexes = {item["name"]: item for item in inspector.get_indexes(TABLE)}
        for name, column in PRESERVED_INDEXES.items():
            item = indexes.get(name)
            if item is None or item.get("column_names") != [column] or bool(item.get("unique")):
                raise RuntimeError(f"Expected preserved P6 index is absent or unexpected: {name}")
        if REDUNDANT_INDEX in indexes:
            raise RuntimeError(f"Refusing to recreate an already-present P6 index: {REDUNDANT_INDEX}")
        op.create_index(REDUNDANT_INDEX, TABLE, ["source_ligne_id"], unique=False)
        return
    for name, column in PRESERVED_INDEXES.items():
        _assert_plain_index(bind, name, column)
    inspector = sa.inspect(bind)
    if any(item["name"] == REDUNDANT_INDEX for item in inspector.get_indexes(TABLE, schema="public")):
        raise RuntimeError(f"Refusing to recreate an already-present P6 index: {REDUNDANT_INDEX}")
    op.create_index(REDUNDANT_INDEX, TABLE, ["source_ligne_id"], unique=False, schema="public")
