"""P8-IMP-02A: expéditions et affectations de lignes P6, sans réception P7."""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op

revision = "p8_20261208_01"
down_revision = "p8_20261207_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSIONS = (
    ("expedition_import.consulter", "Consulter les expéditions des dossiers d'importation autorisés"),
    ("expedition_import.gerer", "Créer, modifier et affecter des expéditions en brouillon"),
    ("expedition_import.statut.modifier", "Faire évoluer le statut logistique des expéditions autorisées"),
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
        "p8_expeditions_import",
        sa.Column("id_expedition", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False),
        sa.Column("mode_transport", sa.String(12), nullable=False),
        sa.Column("transporteur", sa.String(200), nullable=False),
        sa.Column("reference_transport", sa.String(200), nullable=True),
        sa.Column("origine", sa.String(200), nullable=True),
        sa.Column("destination", sa.String(200), nullable=True),
        sa.Column("date_depart_prevue", sa.Date(), nullable=True),
        sa.Column("date_depart_reelle", sa.Date(), nullable=True),
        sa.Column("date_arrivee_prevue", sa.Date(), nullable=True),
        sa.Column("date_arrivee_reelle", sa.Date(), nullable=True),
        sa.Column("statut", sa.String(16), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("modifie_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_expedition", name="pk_p8_expeditions_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_expedition_org"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"],
                                ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"],
                                name="fk_p8_expedition_dossier_scope"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_expedition_creator_org"),
        sa.ForeignKeyConstraint(["modifie_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_expedition_modifier_org"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p8_expedition_org_reference"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_expedition_idempotency"),
        sa.UniqueConstraint("id_expedition", "organisation_id", "site_id", "dossier_id", name="uq_p8_expedition_scope"),
        sa.CheckConstraint("mode_transport IN ('AERIEN','MARITIME')", name="ck_p8_expedition_transport"),
        sa.CheckConstraint("statut IN ('BROUILLON','EXPEDIEE','EN_TRANSIT','ARRIVEE','CLOTURE','ANNULEE')", name="ck_p8_expedition_status"),
        sa.CheckConstraint("revision > 0", name="ck_p8_expedition_revision"),
        sa.CheckConstraint("length(trim(reference)) > 0 AND length(trim(transporteur)) > 0", name="ck_p8_expedition_required_text"),
        sa.CheckConstraint("date_arrivee_prevue IS NULL OR date_depart_prevue IS NULL OR date_arrivee_prevue >= date_depart_prevue", name="ck_p8_expedition_planned_dates"),
    )
    op.create_index("ix_p8_expedition_org_site_dossier_status", "p8_expeditions_import", ["organisation_id", "site_id", "dossier_id", "statut"])
    op.create_index("ix_p8_expedition_dossier", "p8_expeditions_import", ["dossier_id"])

    op.create_table(
        "p8_affectations_expedition",
        sa.Column("id_affectation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("expedition_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_liaison_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_commande_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_payante", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_affectation", name="pk_p8_affectations_expedition"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_affectation_org"),
        sa.ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"],
                                ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"],
                                name="fk_p8_allocation_expedition_scope"),
        sa.ForeignKeyConstraint(["dossier_liaison_id", "organisation_id"], ["p8_dossiers_commandes.id_liaison", "p8_dossiers_commandes.organisation_id"], name="fk_p8_allocation_dossier_order_link"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p8_allocation_p6_order"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p8_allocation_p6_line"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_allocation_actor_org"),
        sa.UniqueConstraint("id_affectation", "organisation_id", name="uq_p8_affectation_org"),
        sa.UniqueConstraint("expedition_id", "ligne_commande_id", name="uq_p8_expedition_order_line"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_affectation_idempotency"),
        sa.CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_payante + quantite_gratuite > 0", name="ck_p8_allocation_quantities"),
    )
    op.create_index("ix_p8_allocation_org_line", "p8_affectations_expedition", ["organisation_id", "ligne_commande_id"])
    op.create_index("ix_p8_allocation_expedition", "p8_affectations_expedition", ["organisation_id", "site_id", "expedition_id"])
    op.create_index("ix_p8_allocation_order", "p8_affectations_expedition", ["organisation_id", "commande_id"])
    op.create_index("ix_p8_allocation_link", "p8_affectations_expedition", ["organisation_id", "dossier_liaison_id"])

    op.create_table(
        "p8_evenements_expedition_import",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("expedition_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("avant", sa.JSON(), nullable=True),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p8_evenements_expedition_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_expedition_event_org"),
        sa.ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"],
                                ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"],
                                name="fk_p8_expedition_event_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_expedition_event_actor_org"),
        sa.CheckConstraint("action IN ('CREATION','MODIFICATION','AFFECTATION_AJOUTEE','AFFECTATION_MODIFIEE','STATUT_CHANGE')", name="ck_p8_expedition_event_action"),
    )
    op.create_index("ix_p8_expedition_event_scope_date", "p8_evenements_expedition_import", ["organisation_id", "site_id", "dossier_id", "expedition_id", "cree_le"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_expedition_p7_reconciled(p_org uuid, p_site uuid, p_dossier uuid)
        RETURNS boolean LANGUAGE sql STABLE AS $$
          WITH order_lines AS (
            SELECT l.id_ligne
            FROM p8_dossiers_commandes dl
            JOIN p6_lignes_commande_fournisseur l
              ON l.commande_id=dl.commande_id AND l.organisation_id=dl.organisation_id
            WHERE dl.organisation_id=p_org AND dl.site_id=p_site AND dl.dossier_id=p_dossier AND dl.actif
          ), shipped AS (
            SELECT a.ligne_commande_id, SUM(a.quantite_payante) AS paid, SUM(a.quantite_gratuite) AS free
            FROM p8_affectations_expedition a
            JOIN p8_expeditions_import e ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id
            WHERE a.organisation_id=p_org AND a.site_id=p_site AND a.dossier_id=p_dossier AND e.statut <> 'ANNULEE'
            GROUP BY a.ligne_commande_id
          ), received AS (
            SELECT r.ligne_commande_id, SUM(r.livree_payante) AS paid, SUM(r.livree_gratuite) AS free
            FROM p7_lignes_bon_reception r
            JOIN p7_bons_reception b ON b.id_bon=r.bon_id AND b.organisation_id=r.organisation_id
            JOIN p8_dossiers_commandes dl ON dl.commande_id=b.commande_id AND dl.organisation_id=b.organisation_id
            WHERE dl.organisation_id=p_org AND dl.site_id=p_site AND dl.dossier_id=p_dossier AND dl.actif
              AND b.site_id=p_site AND b.statut='CONFIRME'
            GROUP BY r.ligne_commande_id
          ), compared AS (
            SELECT id_ligne AS line_id FROM order_lines
            UNION SELECT ligne_commande_id FROM shipped
            UNION SELECT ligne_commande_id FROM received
          )
          SELECT NOT EXISTS (
            SELECT 1 FROM compared c LEFT JOIN shipped s ON s.ligne_commande_id=c.line_id
            LEFT JOIN received r ON r.ligne_commande_id=c.line_id
            WHERE COALESCE(s.paid,0) <> COALESCE(r.paid,0) OR COALESCE(s.free,0) <> COALESCE(r.free,0)
          )
        $$""")
        op.execute("""CREATE FUNCTION p8_validate_expedition() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE dossier_row p8_dossiers_import%ROWTYPE; has_allocations boolean;
        BEGIN
          SELECT * INTO dossier_row FROM p8_dossiers_import
            WHERE id_dossier=NEW.dossier_id AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR UPDATE;
          IF dossier_row.id_dossier IS NULL OR dossier_row.statut NOT IN ('BROUILLON','OUVERT') THEN
            RAISE EXCEPTION 'P8 dossier must remain open while editing an expedition';
          END IF;
          IF NEW.statut='EXPEDIEE' THEN
            SELECT EXISTS(SELECT 1 FROM p8_affectations_expedition WHERE expedition_id=NEW.id_expedition AND organisation_id=NEW.organisation_id) INTO has_allocations;
            IF NOT has_allocations THEN RAISE EXCEPTION 'P8 expedition requires at least one P6 line allocation before dispatch'; END IF;
          END IF;
          IF TG_OP='UPDATE' AND NEW.statut='CLOTURE' AND OLD.statut IS DISTINCT FROM NEW.statut THEN
            IF EXISTS (SELECT 1 FROM p8_expeditions_import e WHERE e.organisation_id=NEW.organisation_id
              AND e.site_id=NEW.site_id AND e.dossier_id=NEW.dossier_id AND e.id_expedition<>NEW.id_expedition
              AND e.statut NOT IN ('ARRIVEE','CLOTURE','ANNULEE')) THEN
              RAISE EXCEPTION 'P8 cannot close an expedition while another shipment is unfinished';
            END IF;
            IF NOT p8_expedition_p7_reconciled(NEW.organisation_id,NEW.site_id,NEW.dossier_id) THEN
              RAISE EXCEPTION 'P8 expedition closure requires confirmed P7 quantity reconciliation';
            END IF;
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_expedition_guard BEFORE INSERT OR UPDATE ON p8_expeditions_import FOR EACH ROW EXECUTE FUNCTION p8_validate_expedition()")
        op.execute("""CREATE FUNCTION p8_validate_expedition_allocation() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE shipment p8_expeditions_import%ROWTYPE; line_row p6_lignes_commande_fournisseur%ROWTYPE;
                order_row p6_commandes_fournisseur%ROWTYPE; link_row p8_dossiers_commandes%ROWTYPE;
                paid_used bigint; free_used bigint;
        BEGIN
          SELECT * INTO shipment FROM p8_expeditions_import WHERE id_expedition=NEW.expedition_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id AND dossier_id=NEW.dossier_id FOR UPDATE;
          IF shipment.id_expedition IS NULL OR shipment.statut <> 'BROUILLON' THEN RAISE EXCEPTION 'P8 allocations are allowed only on a draft expedition'; END IF;
          SELECT * INTO link_row FROM p8_dossiers_commandes WHERE id_liaison=NEW.dossier_liaison_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id AND dossier_id=NEW.dossier_id
            AND commande_id=NEW.commande_id AND actif FOR KEY SHARE;
          IF link_row.id_liaison IS NULL THEN RAISE EXCEPTION 'P8 allocation requires an active dossier-to-order link'; END IF;
          SELECT * INTO order_row FROM p6_commandes_fournisseur WHERE id_commande=NEW.commande_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR KEY SHARE;
          IF order_row.id_commande IS NULL OR order_row.mode_approvisionnement <> 'IMPORTATION' OR order_row.statut <> 'TRANSMISE' THEN
            RAISE EXCEPTION 'P8 shipment allocation requires a transmitted IMPORTATION P6 order';
          END IF;
          SELECT * INTO line_row FROM p6_lignes_commande_fournisseur WHERE id_ligne=NEW.ligne_commande_id
            AND organisation_id=NEW.organisation_id AND commande_id=NEW.commande_id FOR UPDATE;
          IF line_row.id_ligne IS NULL THEN RAISE EXCEPTION 'P8 allocation P6 line does not belong to the selected order'; END IF;
          SELECT COALESCE(SUM(a.quantite_payante),0), COALESCE(SUM(a.quantite_gratuite),0)
            INTO paid_used, free_used FROM p8_affectations_expedition a
            JOIN p8_expeditions_import e ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id
            WHERE a.organisation_id=NEW.organisation_id AND a.ligne_commande_id=NEW.ligne_commande_id
              AND e.statut <> 'ANNULEE' AND (TG_OP='INSERT' OR a.id_affectation<>NEW.id_affectation);
          IF NEW.quantite_payante+paid_used > line_row.quantite THEN RAISE EXCEPTION 'P8 paid shipped quantity exceeds the P6 ordered quantity'; END IF;
          IF NEW.quantite_gratuite+free_used > COALESCE(line_row.quantite_gratuite_acceptee_snapshot,0) THEN
            RAISE EXCEPTION 'P8 free shipped quantity exceeds the P6 accepted free quantity';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_expedition_allocation_guard BEFORE INSERT OR UPDATE ON p8_affectations_expedition FOR EACH ROW EXECUTE FUNCTION p8_validate_expedition_allocation()")
        op.execute("""CREATE FUNCTION p8_guard_dossier_close_with_shipments() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.statut='CLOTURE' AND OLD.statut IS DISTINCT FROM NEW.statut THEN
            IF EXISTS (SELECT 1 FROM p8_expeditions_import e WHERE e.organisation_id=NEW.organisation_id
              AND e.site_id=NEW.site_id AND e.dossier_id=NEW.id_dossier AND e.statut NOT IN ('CLOTURE','ANNULEE')) THEN
              RAISE EXCEPTION 'P8 dossier cannot close while an import expedition is unfinished';
            END IF;
            IF EXISTS (SELECT 1 FROM p8_expeditions_import e WHERE e.organisation_id=NEW.organisation_id
              AND e.site_id=NEW.site_id AND e.dossier_id=NEW.id_dossier)
              AND NOT p8_expedition_p7_reconciled(NEW.organisation_id,NEW.site_id,NEW.id_dossier) THEN
              RAISE EXCEPTION 'P8 dossier closure requires confirmed P7 quantity reconciliation';
            END IF;
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_dossier_close_expedition_guard BEFORE UPDATE OF statut ON p8_dossiers_import FOR EACH ROW EXECUTE FUNCTION p8_guard_dossier_close_with_shipments()")
        op.execute("""CREATE FUNCTION p8_guard_order_link_remove_shipment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.actif AND NOT NEW.actif AND EXISTS (SELECT 1 FROM p8_affectations_expedition a
            WHERE a.organisation_id=OLD.organisation_id AND a.dossier_liaison_id=OLD.id_liaison) THEN
            RAISE EXCEPTION 'P8 order link is used by an expedition and cannot be removed';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_order_link_shipment_guard BEFORE UPDATE OF actif ON p8_dossiers_commandes FOR EACH ROW EXECUTE FUNCTION p8_guard_order_link_remove_shipment()")
        op.execute("""CREATE FUNCTION p8_expedition_event_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'P8 expedition events are immutable'; END $$""")
        op.execute("CREATE TRIGGER p8_expedition_event_immutable_guard BEFORE UPDATE OR DELETE ON p8_evenements_expedition_import FOR EACH ROW EXECUTE FUNCTION p8_expedition_event_immutable()")
    elif bind.dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER p8_expedition_guard_insert BEFORE INSERT ON p8_expeditions_import
        WHEN NOT EXISTS (SELECT 1 FROM p8_dossiers_import d WHERE d.id_dossier=NEW.dossier_id
          AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT'))
        BEGIN SELECT RAISE(ABORT, 'P8 dossier must remain open while editing an expedition'); END""")
        op.execute("""CREATE TRIGGER p8_expedition_guard_update BEFORE UPDATE ON p8_expeditions_import
        WHEN NOT EXISTS (SELECT 1 FROM p8_dossiers_import d WHERE d.id_dossier=NEW.dossier_id
          AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT'))
          OR (NEW.statut='EXPEDIEE' AND NOT EXISTS (SELECT 1 FROM p8_affectations_expedition a WHERE a.expedition_id=NEW.id_expedition AND a.organisation_id=NEW.organisation_id))
          OR (NEW.statut='CLOTURE' AND OLD.statut<>'CLOTURE' AND (
            EXISTS (SELECT 1 FROM p8_expeditions_import x WHERE x.organisation_id=NEW.organisation_id AND x.site_id=NEW.site_id AND x.dossier_id=NEW.dossier_id AND x.id_expedition<>NEW.id_expedition AND x.statut NOT IN ('ARRIVEE','CLOTURE','ANNULEE'))
            OR EXISTS (SELECT 1 FROM p8_dossiers_commandes dl JOIN p6_lignes_commande_fournisseur l ON l.commande_id=dl.commande_id AND l.organisation_id=dl.organisation_id
              LEFT JOIN (SELECT a.ligne_commande_id,SUM(a.quantite_payante) paid,SUM(a.quantite_gratuite) free FROM p8_affectations_expedition a JOIN p8_expeditions_import e ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id WHERE a.organisation_id=NEW.organisation_id AND a.site_id=NEW.site_id AND a.dossier_id=NEW.dossier_id AND e.statut<>'ANNULEE' GROUP BY a.ligne_commande_id) s ON s.ligne_commande_id=l.id_ligne
              LEFT JOIN (SELECT r.ligne_commande_id,SUM(r.livree_payante) paid,SUM(r.livree_gratuite) free FROM p7_lignes_bon_reception r JOIN p7_bons_reception b ON b.id_bon=r.bon_id AND b.organisation_id=r.organisation_id WHERE b.organisation_id=NEW.organisation_id AND b.site_id=NEW.site_id AND b.statut='CONFIRME' GROUP BY r.ligne_commande_id) r ON r.ligne_commande_id=l.id_ligne
              WHERE dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id AND dl.dossier_id=NEW.dossier_id AND dl.actif
              GROUP BY l.id_ligne HAVING COALESCE(MAX(s.paid),0)<>COALESCE(MAX(r.paid),0) OR COALESCE(MAX(s.free),0)<>COALESCE(MAX(r.free),0))
          ))
        BEGIN SELECT RAISE(ABORT, 'P8 expedition closure requires all arrivals and confirmed P7 reconciliation'); END""")
        op.execute("""CREATE TRIGGER p8_dossier_close_expedition_guard BEFORE UPDATE OF statut ON p8_dossiers_import
        WHEN NEW.statut='CLOTURE' AND OLD.statut<>'CLOTURE' AND (
          EXISTS (SELECT 1 FROM p8_expeditions_import e WHERE e.organisation_id=NEW.organisation_id
            AND e.site_id=NEW.site_id AND e.dossier_id=NEW.id_dossier
            AND e.statut NOT IN ('CLOTURE','ANNULEE'))
          OR (EXISTS (SELECT 1 FROM p8_expeditions_import e WHERE e.organisation_id=NEW.organisation_id
            AND e.site_id=NEW.site_id AND e.dossier_id=NEW.id_dossier) AND EXISTS (
            SELECT 1 FROM p8_dossiers_commandes dl
            JOIN p6_lignes_commande_fournisseur l ON l.commande_id=dl.commande_id AND l.organisation_id=dl.organisation_id
            LEFT JOIN (SELECT a.ligne_commande_id,SUM(a.quantite_payante) paid,SUM(a.quantite_gratuite) free
              FROM p8_affectations_expedition a JOIN p8_expeditions_import e
                ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id
              WHERE a.organisation_id=NEW.organisation_id AND a.site_id=NEW.site_id
                AND a.dossier_id=NEW.id_dossier AND e.statut<>'ANNULEE' GROUP BY a.ligne_commande_id) s
              ON s.ligne_commande_id=l.id_ligne
            LEFT JOIN (SELECT r.ligne_commande_id,SUM(r.livree_payante) paid,SUM(r.livree_gratuite) free
              FROM p7_lignes_bon_reception r JOIN p7_bons_reception b
                ON b.id_bon=r.bon_id AND b.organisation_id=r.organisation_id
              WHERE b.organisation_id=NEW.organisation_id AND b.site_id=NEW.site_id
                AND b.statut='CONFIRME' GROUP BY r.ligne_commande_id) r
              ON r.ligne_commande_id=l.id_ligne
            WHERE dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id
              AND dl.dossier_id=NEW.id_dossier AND dl.actif
            GROUP BY l.id_ligne HAVING COALESCE(MAX(s.paid),0)<>COALESCE(MAX(r.paid),0)
              OR COALESCE(MAX(s.free),0)<>COALESCE(MAX(r.free),0))
          ))
        BEGIN SELECT RAISE(ABORT, 'P8 dossier closure requires completed shipments and confirmed P7 reconciliation'); END""")
        for action in ("INSERT", "UPDATE"):
            line_exclusion = "AND a.id_affectation<>NEW.id_affectation" if action == "UPDATE" else ""
            op.execute(f"""CREATE TRIGGER p8_expedition_allocation_guard_{action.lower()} BEFORE {action} ON p8_affectations_expedition
            WHEN NOT EXISTS (SELECT 1 FROM p8_expeditions_import e JOIN p8_dossiers_import d ON d.id_dossier=e.dossier_id AND d.organisation_id=e.organisation_id AND d.site_id=e.site_id
              WHERE e.id_expedition=NEW.expedition_id AND e.organisation_id=NEW.organisation_id AND e.site_id=NEW.site_id AND e.dossier_id=NEW.dossier_id AND e.statut='BROUILLON' AND d.statut IN ('BROUILLON','OUVERT'))
              OR NOT EXISTS (SELECT 1 FROM p8_dossiers_commandes dl WHERE dl.id_liaison=NEW.dossier_liaison_id AND dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id AND dl.dossier_id=NEW.dossier_id AND dl.commande_id=NEW.commande_id AND dl.actif)
              OR NOT EXISTS (SELECT 1 FROM p6_commandes_fournisseur c WHERE c.id_commande=NEW.commande_id AND c.organisation_id=NEW.organisation_id AND c.site_id=NEW.site_id AND c.mode_approvisionnement='IMPORTATION' AND c.statut='TRANSMISE')
              OR NOT EXISTS (SELECT 1 FROM p6_lignes_commande_fournisseur l WHERE l.id_ligne=NEW.ligne_commande_id AND l.organisation_id=NEW.organisation_id AND l.commande_id=NEW.commande_id
                AND NEW.quantite_payante + COALESCE((SELECT SUM(a.quantite_payante) FROM p8_affectations_expedition a JOIN p8_expeditions_import e ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id WHERE a.organisation_id=NEW.organisation_id AND a.ligne_commande_id=NEW.ligne_commande_id AND e.statut<>'ANNULEE' {line_exclusion}),0)<=l.quantite
                AND NEW.quantite_gratuite + COALESCE((SELECT SUM(a.quantite_gratuite) FROM p8_affectations_expedition a JOIN p8_expeditions_import e ON e.id_expedition=a.expedition_id AND e.organisation_id=a.organisation_id WHERE a.organisation_id=NEW.organisation_id AND a.ligne_commande_id=NEW.ligne_commande_id AND e.statut<>'ANNULEE' {line_exclusion}),0)<=COALESCE(l.quantite_gratuite_acceptee_snapshot,0))
            BEGIN SELECT RAISE(ABORT, 'P8 allocation exceeds transmitted P6 paid/free quantities or scope'); END""")
        op.execute("""CREATE TRIGGER p8_order_link_shipment_guard BEFORE UPDATE OF actif ON p8_dossiers_commandes
        WHEN OLD.actif=1 AND NEW.actif=0 AND EXISTS (SELECT 1 FROM p8_affectations_expedition a WHERE a.organisation_id=OLD.organisation_id AND a.dossier_liaison_id=OLD.id_liaison)
        BEGIN SELECT RAISE(ABORT, 'P8 order link is used by an expedition and cannot be removed'); END""")
        for action in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER p8_expedition_event_{action.lower()}_immutable BEFORE {action} ON p8_evenements_expedition_import BEGIN SELECT RAISE(ABORT, 'P8 expedition events are immutable'); END")
    else:
        raise RuntimeError(f"Dialecte P8 non pris en charge : {bind.dialect.name}")
    _register_permissions()


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM p8_expeditions_import LIMIT 1")).first():
        raise RuntimeError("Downgrade P8 refusé : les expéditions et leur traçabilité doivent être conservées.")
    if bind.dialect.name == "postgresql":
        for trigger, table, function in (
            ("p8_expedition_event_immutable_guard", "p8_evenements_expedition_import", "p8_expedition_event_immutable"),
            ("p8_order_link_shipment_guard", "p8_dossiers_commandes", "p8_guard_order_link_remove_shipment"),
            ("p8_dossier_close_expedition_guard", "p8_dossiers_import", "p8_guard_dossier_close_with_shipments"),
            ("p8_expedition_allocation_guard", "p8_affectations_expedition", "p8_validate_expedition_allocation"),
            ("p8_expedition_guard", "p8_expeditions_import", "p8_validate_expedition"),
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {function}()")
        op.execute("DROP FUNCTION IF EXISTS p8_expedition_p7_reconciled(uuid,uuid,uuid)")
    elif bind.dialect.name == "sqlite":
        for name in (
            "p8_expedition_event_update_immutable", "p8_expedition_event_delete_immutable",
            "p8_dossier_close_expedition_guard",
            "p8_order_link_shipment_guard", "p8_expedition_allocation_guard_insert",
            "p8_expedition_allocation_guard_update", "p8_expedition_guard_insert", "p8_expedition_guard_update",
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
    for name in ("ix_p8_expedition_event_scope_date",):
        op.drop_index(name, table_name="p8_evenements_expedition_import")
    op.drop_table("p8_evenements_expedition_import")
    for name in ("ix_p8_allocation_link", "ix_p8_allocation_order", "ix_p8_allocation_expedition", "ix_p8_allocation_org_line"):
        op.drop_index(name, table_name="p8_affectations_expedition")
    op.drop_table("p8_affectations_expedition")
    for name in ("ix_p8_expedition_dossier", "ix_p8_expedition_org_site_dossier_status"):
        op.drop_index(name, table_name="p8_expeditions_import")
    op.drop_table("p8_expeditions_import")
    for code, _ in _PERMISSIONS:
        bind.execute(sa.text("""DELETE FROM permissions p WHERE p.code=:code
          AND NOT EXISTS (SELECT 1 FROM roles_permissions rp WHERE rp.permission_id=p.id_permission)""").bindparams(code=code))
