"""P1 currency reference, immutable rates and conversion snapshots.

Revision ID: intp1_20261117_01
Revises: intp6_20261111_04
"""
from uuid import UUID, uuid5
from alembic import op
import sqlalchemy as sa

revision = "intp1_20261117_01"
down_revision = "intp6_20261111_04"
branch_labels = None
depends_on = None

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
CURRENCIES = (
    ("XAF", "950", "Franc CFA BEAC", 0),
    ("EUR", "978", "Euro", 2),
    ("USD", "840", "Dollar des États-Unis", 2),
    ("CNY", "156", "Yuan renminbi", 2),
)
PERMISSIONS = (
    ("monnaie.consulter", "Consulter le référentiel et la configuration monétaire"),
    ("monnaie.configurer", "Configurer le pays et la devise de référence"),
    ("monnaie.taux.consulter", "Consulter les taux de change et leur provenance"),
    ("monnaie.taux.saisir", "Enregistrer un taux bancaire réel avec justification"),
    ("monnaie.convertir", "Créer et consulter les snapshots de conversion"),
    ("monnaie.taux.actualiser", "Actualiser les taux indicatifs depuis le fournisseur configuré"),
)


def _immutable(table, suffix):
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        op.execute(f"CREATE TRIGGER {suffix}_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'P1 monetary history is immutable'); END")
        op.execute(f"CREATE TRIGGER {suffix}_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'P1 monetary history is immutable'); END")
    elif connection.dialect.name == "postgresql":
        function = f"{suffix}_fn"
        op.execute(f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P1 monetary history is immutable'; END $$")
        op.execute(f"CREATE TRIGGER {suffix}_update_delete BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
        op.execute(f"CREATE TRIGGER {suffix}_truncate BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION {function}()")


def upgrade():
    op.create_table("p1_devises",
        sa.Column("code", sa.String(3), primary_key=True),
        sa.Column("code_numerique", sa.String(3), nullable=False, unique=True),
        sa.Column("nom", sa.String(80), nullable=False),
        sa.Column("unites_mineures", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint("length(code) = 3 AND code = upper(code)", name="ck_p1_currency_code"),
        sa.CheckConstraint("unites_mineures >= 0 AND unites_mineures <= 4", name="ck_p1_currency_scale"))
    op.create_table("p1_organisation_monnaie",
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("pays_iso", sa.String(2), nullable=False),
        sa.Column("devise_reference", sa.String(3), nullable=False),
        sa.Column("verrouillee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("modifiee_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("organisation_id", name="pk_p1_organisation_monnaie"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p1_org_currency_org"),
        sa.ForeignKeyConstraint(["devise_reference"], ["p1_devises.code"], name="fk_p1_org_currency"),
        sa.CheckConstraint("length(pays_iso) = 2 AND pays_iso = upper(pays_iso)", name="ck_p1_org_pays_iso"))
    op.create_table("p1_taux_change",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("devise_source", sa.String(3), nullable=False),
        sa.Column("devise_cible", sa.String(3), nullable=False),
        sa.Column("taux", sa.Numeric(20, 12), nullable=False),
        sa.Column("source", sa.String(160), nullable=False),
        sa.Column("date_valeur", sa.Date(), nullable=False),
        sa.Column("acquis_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valide_jusqua", sa.DateTime(timezone=True), nullable=False),
        sa.Column("nature", sa.String(20), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=True),
        sa.Column("justification", sa.String(1000), nullable=True),
        sa.Column("cle_idempotence", sa.Uuid(), nullable=True),
        sa.Column("empreinte", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_p1_taux_change"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p1_rate_org"),
        sa.ForeignKeyConstraint(["devise_source"], ["p1_devises.code"], name="fk_p1_rate_source"),
        sa.ForeignKeyConstraint(["devise_cible"], ["p1_devises.code"], name="fk_p1_rate_target"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p1_rate_author_org"),
        sa.CheckConstraint("devise_source <> devise_cible", name="ck_p1_rate_pair"),
        sa.CheckConstraint("taux > 0", name="ck_p1_rate_positive"),
        sa.CheckConstraint("nature IN ('INDICATIF', 'BANCAIRE_REEL')", name="ck_p1_rate_nature"),
        sa.CheckConstraint("valide_jusqua >= acquis_le", name="ck_p1_rate_validity"),
        sa.UniqueConstraint("organisation_id", "devise_source", "devise_cible", "nature", "source", "date_valeur", name="uq_p1_rate_daily_source"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p1_rate_idempotency"))
    op.create_index("ix_p1_rate_org_pair_date", "p1_taux_change", ["organisation_id", "devise_source", "devise_cible", "date_valeur"])
    op.create_table("p1_snapshots_conversion",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=False),
        sa.Column("cle_idempotence", sa.Uuid(), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.Column("devise_source", sa.String(3), nullable=False),
        sa.Column("devise_cible", sa.String(3), nullable=False),
        sa.Column("montant_original", sa.Numeric(30, 8), nullable=False),
        sa.Column("taux", sa.Numeric(20, 12), nullable=False),
        sa.Column("montant_converti", sa.Numeric(30, 8), nullable=False),
        sa.Column("residu_arrondi", sa.Numeric(30, 12), nullable=False),
        sa.Column("version_arrondi", sa.String(32), nullable=False),
        sa.Column("taux_id", sa.Uuid(), nullable=True),
        sa.Column("nature", sa.String(20), nullable=False),
        sa.Column("finalite", sa.String(20), nullable=False),
        sa.Column("source_taux", sa.String(160), nullable=False),
        sa.Column("date_valeur", sa.Date(), nullable=False),
        sa.Column("acquis_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_p1_snapshots_conversion"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p1_snapshot_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p1_snapshot_author_org"),
        sa.ForeignKeyConstraint(["devise_source"], ["p1_devises.code"], name="fk_p1_snapshot_source"),
        sa.ForeignKeyConstraint(["devise_cible"], ["p1_devises.code"], name="fk_p1_snapshot_target"),
        sa.ForeignKeyConstraint(["taux_id"], ["p1_taux_change.id"], name="fk_p1_snapshot_rate"),
        sa.CheckConstraint("montant_original >= 0", name="ck_p1_snapshot_original_nonnegative"),
        sa.CheckConstraint("montant_converti >= 0", name="ck_p1_snapshot_converted_nonnegative"),
        sa.CheckConstraint("length(empreinte) = 64", name="ck_p1_snapshot_hash"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p1_snapshot_idempotency"))
    op.create_index("ix_p1_snapshot_org_created", "p1_snapshots_conversion", ["organisation_id", "cree_le"])
    op.bulk_insert(sa.table("p1_devises", sa.column("code", sa.String()), sa.column("code_numerique", sa.String()),
                            sa.column("nom", sa.String()), sa.column("unites_mineures", sa.Integer()), sa.column("active", sa.Boolean())),
                   [dict(code=c, code_numerique=n, nom=label, unites_mineures=scale, active=True) for c,n,label,scale in CURRENCIES])
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    roles = sa.table("roles", sa.column("id_role", sa.Uuid()), sa.column("code", sa.String()))
    links = sa.table("roles_permissions", sa.column("role_id", sa.Uuid()), sa.column("permission_id", sa.Uuid()))
    connection = op.get_bind()
    for code, label in PERMISSIONS:
        permission_id = uuid5(NAMESPACE, "permission:"+code)
        if connection.execute(sa.select(permissions.c.id_permission).where(permissions.c.code == code)).first() is None:
            connection.execute(permissions.insert().values(id_permission=permission_id, code=code, nom=label))
    role_id = op.get_bind().execute(sa.select(roles.c.id_role).where(roles.c.code == "GESTION_ORGANISATION", roles.c.id_role == uuid5(NAMESPACE, "role:GESTION_ORGANISATION"))).scalar_one_or_none()
    if role_id:
        for code, _ in PERMISSIONS:
            permission_id = uuid5(NAMESPACE, "permission:"+code)
            exists = connection.execute(sa.select(links.c.role_id).where(
                links.c.role_id == role_id, links.c.permission_id == permission_id)).first()
            if exists is None:
                connection.execute(links.insert().values(role_id=role_id, permission_id=permission_id))
    _immutable("p1_taux_change", "p1_rate_immutable")
    _immutable("p1_snapshots_conversion", "p1_snapshot_immutable")


def downgrade():
    connection = op.get_bind()
    for table in ("p1_organisation_monnaie", "p1_taux_change", "p1_snapshots_conversion"):
        if connection.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one():
            raise RuntimeError("Refusing to drop populated P1 monetary data; restore from an approved backup instead")
    for table, suffix in (("p1_taux_change", "p1_rate_immutable"), ("p1_snapshots_conversion", "p1_snapshot_immutable")):
        if connection.dialect.name == "sqlite":
            op.execute(f"DROP TRIGGER IF EXISTS {suffix}_update")
            op.execute(f"DROP TRIGGER IF EXISTS {suffix}_delete")
        elif connection.dialect.name == "postgresql":
            op.execute(f"DROP TRIGGER IF EXISTS {suffix}_update_delete ON {table}")
            op.execute(f"DROP TRIGGER IF EXISTS {suffix}_truncate ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {suffix}_fn()")
    op.drop_index("ix_p1_snapshot_org_created", table_name="p1_snapshots_conversion")
    op.drop_table("p1_snapshots_conversion")
    op.drop_index("ix_p1_rate_org_pair_date", table_name="p1_taux_change")
    op.drop_table("p1_taux_change")
    op.drop_table("p1_organisation_monnaie")
    op.drop_table("p1_devises")
