"""P8-IMP-01A: dossiers d'importation et rattachement des commandes P6."""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op

revision = "p8_20261207_01"
down_revision = "p3_20261207_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSIONS = (
    ("dossier_import.consulter", "Consulter les dossiers d'importation autorisés"),
    ("dossier_import.gerer", "Créer et modifier les dossiers d'importation ouverts"),
    ("dossier_import.commande.rattacher", "Rattacher une commande IMPORTATION à un dossier"),
    ("dossier_import.commande.retirer", "Retirer une commande d'un dossier avec motif"),
    ("dossier_import.statut.modifier", "Modifier le statut d'un dossier d'importation"),
)


def _register_permissions():
    bind = op.get_bind()
    for code, label in _PERMISSIONS:
        bind.execute(sa.text("""INSERT INTO permissions (id_permission, code, nom)
            VALUES (:id, :code, :label) ON CONFLICT (code) DO NOTHING""").bindparams(
                id=uuid5(_NAMESPACE, "permission:" + code), code=code, label=label,
            ))
        actual = bind.execute(sa.text("SELECT id_permission FROM permissions WHERE code=:code").bindparams(code=code)).scalar_one()
        if actual != uuid5(_NAMESPACE, "permission:" + code):
            raise RuntimeError(f"Permission P8 {code!r} déjà enregistrée avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p8_dossiers_import",
        sa.Column("id_dossier", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(40), nullable=False),
        sa.Column("libelle", sa.String(200), nullable=False),
        sa.Column("date_depart_prevue", sa.Date(), nullable=True),
        sa.Column("date_arrivee_prevue", sa.Date(), nullable=True),
        sa.Column("statut", sa.String(16), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_dossier", name="pk_p8_dossiers_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_dossier_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p8_dossier_site_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_dossier_creator_org"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p8_dossier_org_reference"),
        sa.UniqueConstraint("id_dossier", "organisation_id", "site_id", name="uq_p8_dossier_scope"),
        sa.CheckConstraint("statut IN ('BROUILLON','OUVERT','CLOTURE','ANNULE')", name="ck_p8_dossier_status"),
        sa.CheckConstraint("revision > 0", name="ck_p8_dossier_revision"),
        sa.CheckConstraint("date_arrivee_prevue IS NULL OR date_depart_prevue IS NULL OR date_arrivee_prevue >= date_depart_prevue", name="ck_p8_dossier_dates"),
    )
    op.create_index("ix_p8_dossier_org_site_status", "p8_dossiers_import", ["organisation_id", "site_id", "statut", "cree_le"])
    op.create_index("ix_p8_dossier_org", "p8_dossiers_import", ["organisation_id"])
    op.create_index("ix_p8_dossier_site", "p8_dossiers_import", ["site_id"])

    op.create_table(
        "p8_dossiers_commandes",
        sa.Column("id_liaison", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("ajoute_par", sa.Uuid(), nullable=False),
        sa.Column("ajoute_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=True),
        sa.Column("actif", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("retire_par", sa.Uuid(), nullable=True),
        sa.Column("retire_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_retrait", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id_liaison", name="pk_p8_dossiers_commandes"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_link_dossier_scope"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p8_link_p6_order_org"),
        sa.ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_link_actor_org"),
        sa.ForeignKeyConstraint(["retire_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_link_remove_actor_org"),
        sa.UniqueConstraint("id_liaison", "organisation_id", name="uq_p8_dossier_order_link_org"),
        sa.UniqueConstraint("dossier_id", "commande_id", name="uq_p8_dossier_order_once"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_dossier_order_idempotency"),
        sa.CheckConstraint("(actif AND retire_par IS NULL AND retire_le IS NULL AND motif_retrait IS NULL) OR (NOT actif AND retire_par IS NOT NULL AND retire_le IS NOT NULL AND length(trim(motif_retrait)) > 0)", name="ck_p8_link_withdrawal"),
    )
    op.create_index("ix_p8_link_order_org", "p8_dossiers_commandes", ["organisation_id", "commande_id", "actif"])
    op.create_index("ix_p8_link_org", "p8_dossiers_commandes", ["organisation_id"])
    op.create_index("ix_p8_link_site", "p8_dossiers_commandes", ["site_id"])
    op.create_index("ix_p8_link_dossier", "p8_dossiers_commandes", ["dossier_id"])
    op.create_index("ix_p8_link_command", "p8_dossiers_commandes", ["commande_id"])
    op.create_index("uq_p8_active_order_link", "p8_dossiers_commandes", ["organisation_id", "commande_id"],
                    unique=True, postgresql_where=sa.text("actif = true"), sqlite_where=sa.text("actif = 1"))

    op.create_table(
        "p8_evenements_dossier_import",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("avant", sa.JSON(), nullable=True),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p8_evenements_dossier_import"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_event_dossier_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_event_actor_org"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_dossier_event_idempotency"),
        sa.CheckConstraint("action IN ('CREATION','MODIFICATION','COMMANDE_RATTACHEE','COMMANDE_RETIRE','STATUT_CHANGE')", name="ck_p8_event_action"),
    )
    op.create_index("ix_p8_event_dossier_date", "p8_evenements_dossier_import", ["organisation_id", "site_id", "dossier_id", "cree_le"])
    op.create_index("ix_p8_event_org", "p8_evenements_dossier_import", ["organisation_id"])
    op.create_index("ix_p8_event_site", "p8_evenements_dossier_import", ["site_id"])
    op.create_index("ix_p8_event_dossier", "p8_evenements_dossier_import", ["dossier_id"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_validate_import_order_link() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE order_row p6_commandes_fournisseur%ROWTYPE; dossier_row p8_dossiers_import%ROWTYPE;
        BEGIN
          SELECT * INTO order_row FROM p6_commandes_fournisseur WHERE id_commande=NEW.commande_id AND organisation_id=NEW.organisation_id FOR KEY SHARE;
          SELECT * INTO dossier_row FROM p8_dossiers_import WHERE id_dossier=NEW.dossier_id AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR KEY SHARE;
          IF order_row.id_commande IS NULL OR dossier_row.id_dossier IS NULL THEN RAISE EXCEPTION 'P8 link parent scope mismatch'; END IF;
          IF order_row.site_id <> NEW.site_id THEN RAISE EXCEPTION 'P8 P6 order site differs from dossier site'; END IF;
          IF dossier_row.statut NOT IN ('BROUILLON','OUVERT') THEN RAISE EXCEPTION 'P8 dossier is closed'; END IF;
          IF NEW.actif AND order_row.mode_approvisionnement <> 'IMPORTATION' THEN RAISE EXCEPTION 'P8 only accepts P6 IMPORTATION orders'; END IF;
          IF NEW.actif AND order_row.statut NOT IN ('EN_PREPARATION','VALIDEE','TRANSMISE') THEN RAISE EXCEPTION 'P8 cannot attach this P6 order status'; END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_import_order_link_guard BEFORE INSERT OR UPDATE ON p8_dossiers_commandes FOR EACH ROW EXECUTE FUNCTION p8_validate_import_order_link()")
        op.execute("""CREATE FUNCTION p8_import_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'P8 import dossier events are immutable'; END $$""")
        op.execute("CREATE TRIGGER p8_import_event_immutable_guard BEFORE UPDATE OR DELETE ON p8_evenements_dossier_import FOR EACH ROW EXECUTE FUNCTION p8_import_event_immutable()")
        op.execute("""CREATE FUNCTION p8_guard_linked_command_mode() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.mode_approvisionnement <> 'IMPORTATION' AND EXISTS (SELECT 1 FROM p8_dossiers_commandes l WHERE l.organisation_id=OLD.organisation_id AND l.commande_id=OLD.id_commande AND l.actif) THEN
            RAISE EXCEPTION 'P8 linked command must remain IMPORTATION until detached';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_linked_command_mode_guard BEFORE UPDATE OF mode_approvisionnement ON p6_commandes_fournisseur FOR EACH ROW EXECUTE FUNCTION p8_guard_linked_command_mode()")
        op.execute("""CREATE FUNCTION p8_guard_linked_command_cancel() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.statut='ANNULEE' AND EXISTS (SELECT 1 FROM p8_dossiers_commandes l WHERE l.organisation_id=OLD.organisation_id AND l.commande_id=OLD.id_commande AND l.actif) THEN
            RAISE EXCEPTION 'P8 linked command must be detached before cancellation';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_linked_command_cancel_guard BEFORE UPDATE OF statut ON p6_commandes_fournisseur FOR EACH ROW EXECUTE FUNCTION p8_guard_linked_command_cancel()")
    elif bind.dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER p8_import_order_link_guard BEFORE INSERT ON p8_dossiers_commandes
        WHEN NOT EXISTS (SELECT 1 FROM p6_commandes_fournisseur c JOIN p8_dossiers_import d ON d.id_dossier=NEW.dossier_id AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id
          WHERE c.id_commande=NEW.commande_id AND c.organisation_id=NEW.organisation_id AND c.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT') AND (NEW.actif=0 OR (c.mode_approvisionnement='IMPORTATION' AND c.statut IN ('EN_PREPARATION','VALIDEE','TRANSMISE'))))
        BEGIN SELECT RAISE(ABORT, 'P8 only accepts open dossiers and P6 IMPORTATION orders in the same site'); END""")
        op.execute("""CREATE TRIGGER p8_import_order_link_update_guard BEFORE UPDATE ON p8_dossiers_commandes
        WHEN NOT EXISTS (SELECT 1 FROM p6_commandes_fournisseur c JOIN p8_dossiers_import d ON d.id_dossier=NEW.dossier_id AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id
          WHERE c.id_commande=NEW.commande_id AND c.organisation_id=NEW.organisation_id AND c.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT') AND (NEW.actif=0 OR (c.mode_approvisionnement='IMPORTATION' AND c.statut IN ('EN_PREPARATION','VALIDEE','TRANSMISE'))))
        BEGIN SELECT RAISE(ABORT, 'P8 only accepts open dossiers and P6 IMPORTATION orders in the same site'); END""")
        op.execute("""CREATE TRIGGER p8_linked_command_mode_guard BEFORE UPDATE OF mode_approvisionnement ON p6_commandes_fournisseur
        WHEN NEW.mode_approvisionnement<>'IMPORTATION' AND EXISTS (SELECT 1 FROM p8_dossiers_commandes l WHERE l.organisation_id=OLD.organisation_id AND l.commande_id=OLD.id_commande AND l.actif=1)
        BEGIN SELECT RAISE(ABORT, 'P8 linked command must remain IMPORTATION until detached'); END""")
        op.execute("""CREATE TRIGGER p8_linked_command_cancel_guard BEFORE UPDATE OF statut ON p6_commandes_fournisseur
        WHEN NEW.statut='ANNULEE' AND EXISTS (SELECT 1 FROM p8_dossiers_commandes l WHERE l.organisation_id=OLD.organisation_id AND l.commande_id=OLD.id_commande AND l.actif=1)
        BEGIN SELECT RAISE(ABORT, 'P8 linked command must be detached before cancellation'); END""")
        for action in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER p8_import_event_{action.lower()}_immutable BEFORE {action} ON p8_evenements_dossier_import BEGIN SELECT RAISE(ABORT, 'P8 import dossier events are immutable'); END")
    else:
        raise RuntimeError(f"Dialecte P8 non pris en charge : {bind.dialect.name}")
    _register_permissions()


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM p8_dossiers_import LIMIT 1")).first():
        raise RuntimeError("Downgrade P8 refusé : des dossiers ou leur historique existent.")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p8_import_event_immutable_guard ON p8_evenements_dossier_import")
        op.execute("DROP FUNCTION IF EXISTS p8_import_event_immutable()")
        op.execute("DROP TRIGGER IF EXISTS p8_import_order_link_guard ON p8_dossiers_commandes")
        op.execute("DROP FUNCTION IF EXISTS p8_validate_import_order_link()")
        op.execute("DROP TRIGGER IF EXISTS p8_linked_command_cancel_guard ON p6_commandes_fournisseur")
        op.execute("DROP FUNCTION IF EXISTS p8_guard_linked_command_cancel()")
        op.execute("DROP TRIGGER IF EXISTS p8_linked_command_mode_guard ON p6_commandes_fournisseur")
        op.execute("DROP FUNCTION IF EXISTS p8_guard_linked_command_mode()")
    elif bind.dialect.name == "sqlite":
        for name in ("p8_import_event_update_immutable", "p8_import_event_delete_immutable", "p8_import_order_link_guard", "p8_import_order_link_update_guard", "p8_linked_command_mode_guard", "p8_linked_command_cancel_guard"):
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_table("p8_evenements_dossier_import")
    op.drop_index("uq_p8_active_order_link", table_name="p8_dossiers_commandes")
    op.drop_table("p8_dossiers_commandes")
    op.drop_index("ix_p8_dossier_org_site_status", table_name="p8_dossiers_import")
    op.drop_index("ix_p8_dossier_org", table_name="p8_dossiers_import")
    op.drop_index("ix_p8_dossier_site", table_name="p8_dossiers_import")
    op.drop_table("p8_dossiers_import")
    for code, _ in _PERMISSIONS:
        bind.execute(sa.text("""DELETE FROM permissions p WHERE p.code=:code
            AND NOT EXISTS (SELECT 1 FROM roles_permissions rp WHERE rp.permission_id=p.id_permission)""").bindparams(code=code))
