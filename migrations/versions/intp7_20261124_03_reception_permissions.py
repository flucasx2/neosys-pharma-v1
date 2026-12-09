"""Register the dedicated, non-assigned P7 reception permissions."""
from alembic import op
import sqlalchemy as sa
from uuid import UUID

revision = "intp7_20261124_03"
down_revision = "intp7_20261124_02"
branch_labels = None
depends_on = None

_PERMISSIONS = (
    (UUID("5d2901a7-a956-50ae-bba5-ee4982d1ce5e"), "reception_fournisseur.consulter", "Consulter les réceptions fournisseurs autorisées"),
    (UUID("18b5a1a6-61c3-5108-a68a-672c1b30fbf0"), "reception_fournisseur.preparer", "Préparer et abandonner les réceptions fournisseurs"),
    (UUID("ddc20889-cefc-57aa-a416-e7175e4776ff"), "reception_fournisseur.confirmer", "Confirmer une réception fournisseur et son entrée en stock"),
)


def upgrade():
    permissions = sa.table(
        "permissions",
        sa.column("id_permission", sa.Uuid()),
        sa.column("code", sa.String(120)),
        sa.column("nom", sa.String(200)),
    )
    op.bulk_insert(permissions, [
        {"id_permission": ident, "code": code, "nom": label}
        for ident, code, label in _PERMISSIONS
    ])


def downgrade():
    links = sa.table("roles_permissions", sa.column("permission_id", sa.Uuid()))
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    ids = [ident for ident, _, _ in _PERMISSIONS]
    op.execute(links.delete().where(links.c.permission_id.in_(ids)))
    op.execute(permissions.delete().where(permissions.c.id_permission.in_(ids)))
