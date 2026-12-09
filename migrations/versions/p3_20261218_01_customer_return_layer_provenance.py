"""Persist exact sale-movement links and customer-return layer provenance.

Revision ID: p3_20261218_01
Revises: p3_20261217_01
"""
import sqlalchemy as sa
from alembic import op


revision = "p3_20261218_01"
down_revision = "p3_20261217_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stock_mouvements_vente_lignes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_vente_id", sa.Uuid(), nullable=False),
        sa.Column("reservation_id", sa.Uuid(), nullable=False),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False),
        sa.Column("stock_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("quantite", sa.BigInteger(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("quantite > 0", name="ck_stock_sale_move_link_quantity"),
        sa.CheckConstraint("length(trim(cle_idempotence)) > 0", name="ck_stock_sale_move_link_idempotency"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_stock_sale_move_link_org"),
        sa.ForeignKeyConstraint(["ligne_vente_id", "organisation_id"], ["vente_lignes.id", "vente_lignes.organisation_id"], name="fk_stock_sale_move_link_sale_line"),
        sa.ForeignKeyConstraint(["reservation_id", "organisation_id"], ["stock_reservations.id", "stock_reservations.organisation_id"], name="fk_stock_sale_move_link_reservation"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_stock_sale_move_link_movement"),
        sa.ForeignKeyConstraint(["stock_id", "organisation_id"], ["stock_emplacements.id", "stock_emplacements.organisation_id"], name="fk_stock_sale_move_link_balance"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_stock_sale_move_link_site"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_stock_sale_move_link_lot"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_stock_sale_move_link_actor"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organisation_id", name="uq_stock_sale_move_link_org"),
        sa.UniqueConstraint("organisation_id", "mouvement_id", name="uq_stock_sale_move_link_move"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_stock_sale_move_link_key"),
    )
    op.create_index("ix_stock_sale_move_link_line", "stock_mouvements_vente_lignes", ["organisation_id", "ligne_vente_id"])
    op.create_index("ix_stock_sale_move_link_stock", "stock_mouvements_vente_lignes", ["organisation_id", "stock_id"])
    op.create_table(
        "stock_retours_clients_provenance_couches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_retour_id", sa.Uuid(), nullable=False),
        sa.Column("quarantaine_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("source_link_id", sa.Uuid(), nullable=True),
        sa.Column("source_mouvement_id", sa.Uuid(), nullable=True),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False),
        sa.Column("stock_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("couche_id", sa.Uuid(), nullable=True),
        sa.Column("quantite", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=True),
        sa.Column("statut", sa.String(16), nullable=False),
        sa.Column("motif", sa.String(1000), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("quantite > 0 AND position >= 0", name="ck_stock_customer_return_provenance_quantity"),
        sa.CheckConstraint("statut IN ('TRACE','PARTIEL','INDETERMINE')", name="ck_stock_customer_return_provenance_status"),
        sa.CheckConstraint("couche_id IS NULL OR (statut='TRACE' AND unite_stock IS NOT NULL)", name="ck_stock_customer_return_provenance_layer"),
        sa.CheckConstraint("source_link_id IS NOT NULL OR source_mouvement_id IS NULL", name="ck_stock_customer_return_source_shape"),
        sa.CheckConstraint("length(trim(cle_idempotence)) > 0 AND length(trim(motif)) > 0", name="ck_stock_customer_return_provenance_evidence"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_stock_customer_return_provenance_org"),
        sa.ForeignKeyConstraint(["ligne_retour_id", "organisation_id"], ["vente_lignes_retour.id", "vente_lignes_retour.organisation_id"], name="fk_stock_customer_return_provenance_return_line"),
        sa.ForeignKeyConstraint(["quarantaine_id", "organisation_id"], ["stock_quarantaine.id", "stock_quarantaine.organisation_id"], name="fk_stock_customer_return_provenance_quarantine"),
        sa.ForeignKeyConstraint(["decision_id", "organisation_id"], ["stock_decisions_quarantaine.id", "stock_decisions_quarantaine.organisation_id"], name="fk_stock_customer_return_provenance_decision"),
        sa.ForeignKeyConstraint(["source_link_id", "organisation_id"], ["stock_mouvements_vente_lignes.id", "stock_mouvements_vente_lignes.organisation_id"], name="fk_stock_customer_return_provenance_source_link"),
        sa.ForeignKeyConstraint(["source_mouvement_id"], ["stock_mouvements.id"], name="fk_stock_customer_return_provenance_source_move"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_stock_customer_return_provenance_move"),
        sa.ForeignKeyConstraint(["stock_id", "organisation_id"], ["stock_emplacements.id", "stock_emplacements.organisation_id"], name="fk_stock_customer_return_provenance_balance"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_stock_customer_return_provenance_site"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_stock_customer_return_provenance_lot"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_stock_customer_return_provenance_layer"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_stock_customer_return_provenance_actor"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organisation_id", name="uq_stock_customer_return_provenance_org"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", "position", name="uq_stock_customer_return_provenance_key_position"),
    )
    op.create_index("ix_stock_customer_return_provenance_line", "stock_retours_clients_provenance_couches", ["organisation_id", "ligne_retour_id"])
    op.create_index("ix_stock_customer_return_provenance_source", "stock_retours_clients_provenance_couches", ["organisation_id", "source_mouvement_id"])
    op.create_index("ix_stock_customer_return_provenance_move", "stock_retours_clients_provenance_couches", ["organisation_id", "mouvement_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE FUNCTION p3_customer_return_provenance_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P3 customer return provenance is append-only'; END $$")
        for table in ("stock_mouvements_vente_lignes", "stock_retours_clients_provenance_couches"):
            op.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION p3_customer_return_provenance_immutable()")
        op.execute("""
        CREATE FUNCTION p3_validate_sale_movement_line() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE mv_type text; mv_delta bigint; mv_stock uuid; mv_site uuid; mv_lot uuid; rv_line uuid; rv_org uuid;
        BEGIN
          SELECT type,delta_physique,stock_id INTO mv_type,mv_delta,mv_stock FROM stock_mouvements
           WHERE id=NEW.mouvement_id AND organisation_id=NEW.organisation_id;
          SELECT site_id,lot_id INTO mv_site,mv_lot FROM stock_emplacements
           WHERE id=NEW.stock_id AND organisation_id=NEW.organisation_id;
          SELECT ligne_id,organisation_id INTO rv_line,rv_org FROM vente_reservations
           WHERE reservation_id=NEW.reservation_id AND organisation_id=NEW.organisation_id;
          IF mv_type IS DISTINCT FROM 'VENTE' OR mv_delta IS NULL OR mv_delta>=0
             OR abs(mv_delta)<>NEW.quantite OR mv_stock IS DISTINCT FROM NEW.stock_id
             OR rv_line IS DISTINCT FROM NEW.ligne_vente_id OR rv_org IS DISTINCT FROM NEW.organisation_id
             OR mv_site IS DISTINCT FROM NEW.site_id OR mv_lot IS DISTINCT FROM NEW.lot_id THEN
            RAISE EXCEPTION 'P3 sale movement must match its exact sale line, reservation and stock lot';
          END IF;
          RETURN NEW;
        END $$
        """)
        op.execute("CREATE TRIGGER p3_sale_movement_line_validate BEFORE INSERT ON stock_mouvements_vente_lignes FOR EACH ROW EXECUTE FUNCTION p3_validate_sale_movement_line()")
        op.execute("""
        CREATE FUNCTION p3_validate_customer_return_provenance() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE ret_line uuid; ret_stock uuid; ret_qty bigint; quarantine_qty bigint; quarantine_state text; decision_state text;
                move_type text; move_delta bigint; move_stock uuid; source_line uuid; source_stock uuid;
                source_movement uuid; layer_product uuid; layer_pack uuid; layer_site uuid; layer_unit text;
                source_layer_qty bigint; prior_returned_qty bigint;
                balance_site uuid; balance_lot uuid; return_product uuid; return_pack uuid;
        BEGIN
          SELECT ligne_id,stock_id,quantite INTO ret_line,ret_stock,ret_qty FROM vente_lignes_retour
           WHERE id=NEW.ligne_retour_id AND organisation_id=NEW.organisation_id;
          SELECT etat INTO quarantine_state FROM stock_quarantaine
           WHERE id=NEW.quarantaine_id AND organisation_id=NEW.organisation_id
             AND ligne_retour_id=NEW.ligne_retour_id AND stock_id=NEW.stock_id;
          SELECT quantite INTO quarantine_qty FROM stock_quarantaine
           WHERE id=NEW.quarantaine_id AND organisation_id=NEW.organisation_id;
          SELECT decision INTO decision_state FROM stock_decisions_quarantaine
           WHERE id=NEW.decision_id AND organisation_id=NEW.organisation_id AND quarantaine_id=NEW.quarantaine_id;
          SELECT type,delta_physique,stock_id INTO move_type,move_delta,move_stock FROM stock_mouvements
           WHERE id=NEW.mouvement_id AND organisation_id=NEW.organisation_id;
          SELECT site_id,lot_id INTO balance_site,balance_lot FROM stock_emplacements
           WHERE id=NEW.stock_id AND organisation_id=NEW.organisation_id;
          SELECT c.produit_id,l.conditionnement_id INTO return_product,return_pack FROM stock_lots l
           JOIN catalogue_conditionnements c ON c.id_conditionnement=l.conditionnement_id AND c.organisation_id=l.organisation_id
           WHERE l.id=NEW.lot_id AND l.organisation_id=NEW.organisation_id;
          IF ret_line IS NULL OR ret_stock IS DISTINCT FROM NEW.stock_id OR ret_qty IS NULL
             OR quarantine_state IS DISTINCT FROM 'LIBEREE' OR quarantine_qty IS DISTINCT FROM ret_qty
             OR decision_state IS DISTINCT FROM 'LIBEREE'
             OR move_type IS DISTINCT FROM 'RETOUR_LIBERE' OR move_delta IS NULL OR move_delta<=0
             OR move_stock IS DISTINCT FROM NEW.stock_id OR balance_site IS DISTINCT FROM NEW.site_id
             OR balance_lot IS DISTINCT FROM NEW.lot_id THEN
            RAISE EXCEPTION 'P3 customer return provenance must follow its authorized existing sanitary release movement';
          END IF;
          IF NEW.source_link_id IS NOT NULL THEN
            SELECT ligne_vente_id,stock_id,mouvement_id INTO source_line,source_stock,source_movement
             FROM stock_mouvements_vente_lignes WHERE id=NEW.source_link_id AND organisation_id=NEW.organisation_id;
            IF source_line IS DISTINCT FROM ret_line OR source_stock IS DISTINCT FROM NEW.stock_id
               OR source_movement IS DISTINCT FROM NEW.source_mouvement_id THEN
              RAISE EXCEPTION 'P3 customer return provenance does not match its original sale movement';
            END IF;
          END IF;
          IF NEW.couche_id IS NOT NULL THEN
            SELECT produit_id,conditionnement_id,site_id,unite_stock INTO layer_product,layer_pack,layer_site,layer_unit
             FROM p3_couches_acquisition WHERE id_couche=NEW.couche_id AND organisation_id=NEW.organisation_id;
            IF NEW.statut<>'TRACE' OR layer_product IS DISTINCT FROM return_product
               OR layer_pack IS DISTINCT FROM return_pack OR layer_site IS DISTINCT FROM NEW.site_id
               OR layer_unit IS DISTINCT FROM NEW.unite_stock OR NEW.source_link_id IS NULL THEN
              RAISE EXCEPTION 'P3 customer return layer is incompatible with its proven source';
            END IF;
            SELECT COALESCE(sum(CASE WHEN type_evenement='AFFECTATION' THEN quantite ELSE -quantite END),0)
              INTO source_layer_qty FROM p3_affectations_couche_mouvement
             WHERE organisation_id=NEW.organisation_id AND mouvement_id=NEW.source_mouvement_id
               AND couche_id=NEW.couche_id;
            SELECT COALESCE(sum(quantite),0) INTO prior_returned_qty
              FROM stock_retours_clients_provenance_couches
             WHERE organisation_id=NEW.organisation_id AND source_mouvement_id=NEW.source_mouvement_id
               AND couche_id=NEW.couche_id;
            IF source_layer_qty < prior_returned_qty + NEW.quantite THEN
              RAISE EXCEPTION 'P3 customer return layer restoration exceeds the original sale assignment';
            END IF;
          END IF;
          IF (SELECT COALESCE(sum(quantite),0) FROM stock_retours_clients_provenance_couches
               WHERE organisation_id=NEW.organisation_id AND quarantaine_id=NEW.quarantaine_id)+NEW.quantite>quarantine_qty
             OR (SELECT COALESCE(sum(quantite),0) FROM stock_retours_clients_provenance_couches
               WHERE organisation_id=NEW.organisation_id AND mouvement_id=NEW.mouvement_id)+NEW.quantite>move_delta THEN
            RAISE EXCEPTION 'P3 customer return layer provenance exceeds the existing release movement';
          END IF;
          RETURN NEW;
        END $$
        """)
        op.execute("CREATE TRIGGER p3_customer_return_provenance_validate BEFORE INSERT ON stock_retours_clients_provenance_couches FOR EACH ROW EXECUTE FUNCTION p3_validate_customer_return_provenance()")
        op.execute("""
        CREATE FUNCTION p3_customer_return_provenance_complete() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE expected_qty bigint; actual_qty bigint;
        BEGIN
          SELECT quantite INTO expected_qty FROM stock_quarantaine
           WHERE id=NEW.quarantaine_id AND organisation_id=NEW.organisation_id;
          SELECT COALESCE(sum(quantite),0) INTO actual_qty FROM stock_retours_clients_provenance_couches
           WHERE organisation_id=NEW.organisation_id AND quarantaine_id=NEW.quarantaine_id;
          IF expected_qty IS NULL OR actual_qty<>expected_qty THEN
            RAISE EXCEPTION 'P3 customer return provenance must account for the full released quarantine quantity';
          END IF;
          RETURN NULL;
        END $$
        """)
        op.execute("CREATE CONSTRAINT TRIGGER p3_customer_return_provenance_complete AFTER INSERT ON stock_retours_clients_provenance_couches DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION p3_customer_return_provenance_complete()")
    elif op.get_bind().dialect.name == "sqlite":
        for table in ("stock_mouvements_vente_lignes", "stock_retours_clients_provenance_couches"):
            op.execute(f"CREATE TRIGGER {table}_immutable_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'P3 customer return provenance is append-only'); END")
            op.execute(f"CREATE TRIGGER {table}_immutable_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'P3 customer return provenance is append-only'); END")


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM stock_mouvements_vente_lignes) OR EXISTS (SELECT 1 FROM stock_retours_clients_provenance_couches)")).scalar_one():
        raise RuntimeError("Refus du downgrade : la provenance des ventes/retours contient des éléments historiques.")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p3_customer_return_provenance_validate ON stock_retours_clients_provenance_couches")
        op.execute("DROP TRIGGER IF EXISTS p3_customer_return_provenance_complete ON stock_retours_clients_provenance_couches")
        op.execute("DROP FUNCTION IF EXISTS p3_customer_return_provenance_complete()")
        op.execute("DROP FUNCTION IF EXISTS p3_validate_customer_return_provenance()")
        op.execute("DROP TRIGGER IF EXISTS p3_sale_movement_line_validate ON stock_mouvements_vente_lignes")
        op.execute("DROP FUNCTION IF EXISTS p3_validate_sale_movement_line()")
        op.execute("DROP FUNCTION IF EXISTS p3_customer_return_provenance_immutable()")
    elif bind.dialect.name == "sqlite":
        for table in ("stock_mouvements_vente_lignes", "stock_retours_clients_provenance_couches"):
            op.execute(f"DROP TRIGGER IF EXISTS {table}_immutable_update")
            op.execute(f"DROP TRIGGER IF EXISTS {table}_immutable_delete")
    op.drop_table("stock_retours_clients_provenance_couches")
    op.drop_table("stock_mouvements_vente_lignes")
