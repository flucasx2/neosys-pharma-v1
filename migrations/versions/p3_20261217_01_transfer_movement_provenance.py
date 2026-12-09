"""Persist source/destination movement provenance for P3 stock transfers.

Revision ID: p3_20261217_01
Revises: p3_20261216_01
"""
import sqlalchemy as sa
from alembic import op


revision = "p3_20261217_01"
down_revision = "p3_20261216_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stock_transferts_provenance_mouvements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("transfert_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_transfert_id", sa.Uuid(), nullable=False),
        sa.Column("type_evenement", sa.String(16), nullable=False),
        sa.Column("source_event_id", sa.Uuid(), nullable=True),
        sa.Column("mouvement_source_id", sa.Uuid(), nullable=True),
        sa.Column("mouvement_destination_id", sa.Uuid(), nullable=True),
        sa.Column("site_source_id", sa.Uuid(), nullable=False),
        sa.Column("site_destination_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("quantite", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=True),
        sa.Column("couche_id", sa.Uuid(), nullable=True),
        sa.Column("statut_provenance", sa.String(16), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("quantite > 0", name="ck_stock_transfer_provenance_quantity"),
        sa.CheckConstraint("type_evenement IN ('SOURCE','DESTINATION')", name="ck_stock_transfer_provenance_event"),
        sa.CheckConstraint("statut_provenance IN ('TRACE','PARTIEL','INDETERMINE')", name="ck_stock_transfer_provenance_status"),
        sa.CheckConstraint("length(trim(cle_idempotence)) > 0", name="ck_stock_transfer_provenance_idempotency"),
        sa.CheckConstraint(
            "(type_evenement='SOURCE' AND mouvement_source_id IS NOT NULL AND mouvement_destination_id IS NULL AND source_event_id IS NULL AND couche_id IS NULL) OR "
            "(type_evenement='DESTINATION' AND mouvement_destination_id IS NOT NULL AND "
            "((source_event_id IS NULL AND mouvement_source_id IS NULL AND couche_id IS NULL AND statut_provenance='INDETERMINE') OR "
            "(source_event_id IS NOT NULL AND mouvement_source_id IS NOT NULL)))",
            name="ck_stock_transfer_provenance_shape"),
        sa.CheckConstraint("couche_id IS NULL OR (type_evenement='DESTINATION' AND statut_provenance='TRACE' AND unite_stock IS NOT NULL)",
                           name="ck_stock_transfer_provenance_layer"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_stock_transfer_provenance_org"),
        sa.ForeignKeyConstraint(["transfert_id", "organisation_id"], ["stock_transferts.id", "stock_transferts.organisation_id"], name="fk_stock_transfer_provenance_transfer"),
        sa.ForeignKeyConstraint(["ligne_transfert_id", "organisation_id"], ["stock_lignes_transfert.id", "stock_lignes_transfert.organisation_id"], name="fk_stock_transfer_provenance_line"),
        sa.ForeignKeyConstraint(["site_source_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_stock_transfer_provenance_source_site"),
        sa.ForeignKeyConstraint(["site_destination_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_stock_transfer_provenance_destination_site"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_stock_transfer_provenance_lot"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_stock_transfer_provenance_product"),
        sa.ForeignKeyConstraint(["mouvement_source_id"], ["stock_mouvements.id"], name="fk_stock_transfer_provenance_source_move"),
        sa.ForeignKeyConstraint(["mouvement_destination_id"], ["stock_mouvements.id"], name="fk_stock_transfer_provenance_destination_move"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_stock_transfer_provenance_layer"),
        sa.ForeignKeyConstraint(["source_event_id", "organisation_id"], ["stock_transferts_provenance_mouvements.id", "stock_transferts_provenance_mouvements.organisation_id"], name="fk_stock_transfer_provenance_source_event"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_stock_transfer_provenance_actor"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organisation_id", name="uq_stock_transfer_provenance_org"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_stock_transfer_provenance_key"),
    )
    op.create_index("ix_stock_transfer_provenance_transfer_line", "stock_transferts_provenance_mouvements", ["organisation_id", "transfert_id", "ligne_transfert_id"])
    op.create_index("ix_stock_transfer_provenance_source_move", "stock_transferts_provenance_mouvements", ["organisation_id", "mouvement_source_id"])
    op.create_index("ix_stock_transfer_provenance_destination_move", "stock_transferts_provenance_mouvements", ["organisation_id", "mouvement_destination_id"])
    op.create_index("ix_stock_transfer_provenance_source_event", "stock_transferts_provenance_mouvements", ["organisation_id", "source_event_id"])
    op.create_index("uq_stock_transfer_provenance_source_move", "stock_transferts_provenance_mouvements", ["organisation_id", "mouvement_source_id"], unique=True, postgresql_where=sa.text("type_evenement='SOURCE'"))
    op.execute("""
    CREATE FUNCTION p3_transfer_provenance_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'P3 transfer provenance is append-only'; END $$
    """)
    op.execute("""
    CREATE TRIGGER p3_transfer_provenance_append_only BEFORE UPDATE OR DELETE
      ON stock_transferts_provenance_mouvements FOR EACH ROW EXECUTE FUNCTION p3_transfer_provenance_immutable()
    """)
    op.execute("""
    CREATE FUNCTION p3_validate_transfer_provenance() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE request_source uuid; request_dest uuid; line_lot uuid; line_quantity bigint; transfer_demand uuid;
            move_org uuid; move_delta bigint; move_type text; move_origin text; move_site uuid;
            move_lot uuid; move_product uuid; source_qty bigint; assigned_qty bigint;
            layer_assigned bigint; already_linked bigint; already_on_move bigint; source_total bigint; destination_total bigint;
    BEGIN
      SELECT t.demande_id,d.source_site_id,d.destination_site_id,l.lot_id,l.quantite
        INTO transfer_demand,request_source,request_dest,line_lot,line_quantity
        FROM stock_transferts t JOIN stock_demandes_transfert d ON d.id=t.demande_id AND d.organisation_id=t.organisation_id
        JOIN stock_lignes_transfert l ON l.transfert_id=t.id AND l.organisation_id=t.organisation_id
        WHERE t.id=NEW.transfert_id AND t.organisation_id=NEW.organisation_id
          AND l.id=NEW.ligne_transfert_id AND l.organisation_id=NEW.organisation_id
        FOR UPDATE OF t,l;
      IF transfer_demand IS NULL OR request_source IS DISTINCT FROM NEW.site_source_id
         OR request_dest IS DISTINCT FROM NEW.site_destination_id OR line_lot IS DISTINCT FROM NEW.lot_id THEN
        RAISE EXCEPTION 'P3 transfer provenance line/site/lot scope mismatch';
      END IF;
      IF NEW.type_evenement='SOURCE' THEN
        SELECT m.organisation_id,m.delta_physique,m.type,m.origine,b.site_id,b.lot_id,c.produit_id
          INTO move_org,move_delta,move_type,move_origin,move_site,move_lot,move_product
          FROM stock_mouvements m JOIN stock_emplacements b ON b.id=m.stock_id AND b.organisation_id=m.organisation_id
          JOIN stock_lots lot ON lot.id=b.lot_id AND lot.organisation_id=b.organisation_id
          JOIN catalogue_conditionnements c ON c.id_conditionnement=lot.conditionnement_id AND c.organisation_id=lot.organisation_id
          WHERE m.id=NEW.mouvement_source_id AND m.organisation_id=NEW.organisation_id FOR UPDATE OF m,b;
        IF move_org IS NULL OR move_delta>=0 OR move_site IS DISTINCT FROM request_source OR move_lot IS DISTINCT FROM line_lot
           OR move_product IS DISTINCT FROM NEW.produit_id OR move_origin IS DISTINCT FROM ('Transfert '||transfer_demand::text)
           OR NEW.quantite<>abs(move_delta) THEN
          RAISE EXCEPTION 'P3 transfer source movement does not match the physical line';
        END IF;
        SELECT COALESCE(sum(quantite),0) INTO source_total FROM stock_transferts_provenance_mouvements
          WHERE organisation_id=NEW.organisation_id AND type_evenement='SOURCE'
            AND transfert_id=NEW.transfert_id AND ligne_transfert_id=NEW.ligne_transfert_id;
        IF source_total+NEW.quantite>line_quantity THEN RAISE EXCEPTION 'P3 transfer source provenance exceeds transfer line quantity'; END IF;
        SELECT COALESCE(sum(CASE WHEN type_evenement='AFFECTATION' THEN quantite ELSE -quantite END),0)
          INTO assigned_qty FROM p3_affectations_couche_mouvement
          WHERE organisation_id=NEW.organisation_id AND mouvement_id=NEW.mouvement_source_id;
        IF (NEW.statut_provenance='TRACE' AND assigned_qty<>abs(move_delta))
           OR (NEW.statut_provenance='PARTIEL' AND (assigned_qty<=0 OR assigned_qty>=abs(move_delta)))
           OR (NEW.statut_provenance='INDETERMINE' AND assigned_qty<>0) THEN
          RAISE EXCEPTION 'P3 transfer source provenance status does not match layer allocations';
        END IF;
        RETURN NEW;
      END IF;
      SELECT m.organisation_id,m.delta_physique,m.type,m.origine,b.site_id,b.lot_id,c.produit_id
        INTO move_org,move_delta,move_type,move_origin,move_site,move_lot,move_product
        FROM stock_mouvements m JOIN stock_emplacements b ON b.id=m.stock_id AND b.organisation_id=m.organisation_id
        JOIN stock_lots lot ON lot.id=b.lot_id AND lot.organisation_id=b.organisation_id
        JOIN catalogue_conditionnements c ON c.id_conditionnement=lot.conditionnement_id AND c.organisation_id=lot.organisation_id
        WHERE m.id=NEW.mouvement_destination_id AND m.organisation_id=NEW.organisation_id FOR UPDATE OF m,b;
      IF move_org IS NULL OR move_delta<=0 OR move_site IS DISTINCT FROM request_dest OR move_lot IS DISTINCT FROM line_lot
         OR move_product IS DISTINCT FROM NEW.produit_id OR move_origin IS DISTINCT FROM ('Transfert '||transfer_demand::text) THEN
        RAISE EXCEPTION 'P3 transfer destination movement does not match the physical line';
      END IF;
      SELECT COALESCE(sum(quantite),0) INTO already_on_move FROM stock_transferts_provenance_mouvements
        WHERE organisation_id=NEW.organisation_id AND type_evenement='DESTINATION'
          AND mouvement_destination_id=NEW.mouvement_destination_id;
      IF already_on_move+NEW.quantite>move_delta THEN RAISE EXCEPTION 'Transfer provenance exceeds destination movement quantity'; END IF;
      SELECT COALESCE(sum(quantite),0) INTO destination_total FROM stock_transferts_provenance_mouvements
        WHERE organisation_id=NEW.organisation_id AND type_evenement='DESTINATION'
          AND transfert_id=NEW.transfert_id AND ligne_transfert_id=NEW.ligne_transfert_id;
      IF destination_total+NEW.quantite>line_quantity THEN RAISE EXCEPTION 'P3 transfer destination provenance exceeds transfer line quantity'; END IF;
      IF NEW.source_event_id IS NULL THEN
        IF NEW.couche_id IS NOT NULL OR NEW.statut_provenance<>'INDETERMINE' THEN
          RAISE EXCEPTION 'Unlinked transfer destination cannot claim a source layer';
        END IF;
        RETURN NEW;
      END IF;
      SELECT quantite,mouvement_source_id INTO source_qty,move_org
        FROM stock_transferts_provenance_mouvements WHERE id=NEW.source_event_id
          AND organisation_id=NEW.organisation_id AND type_evenement='SOURCE'
          AND transfert_id=NEW.transfert_id AND ligne_transfert_id=NEW.ligne_transfert_id
          AND lot_id=NEW.lot_id AND site_source_id=NEW.site_source_id AND site_destination_id=NEW.site_destination_id
        FOR UPDATE;
      IF source_qty IS NULL OR move_org IS DISTINCT FROM NEW.mouvement_source_id THEN
        RAISE EXCEPTION 'P3 destination provenance has no matching source event';
      END IF;
      SELECT COALESCE(sum(quantite),0) INTO already_linked FROM stock_transferts_provenance_mouvements
        WHERE organisation_id=NEW.organisation_id AND type_evenement='DESTINATION' AND source_event_id=NEW.source_event_id;
      IF already_linked+NEW.quantite>source_qty THEN RAISE EXCEPTION 'P3 transfer destination exceeds source quantity'; END IF;
      IF NEW.couche_id IS NOT NULL THEN
        SELECT COALESCE(sum(CASE WHEN type_evenement='AFFECTATION' THEN quantite ELSE -quantite END),0)
          INTO layer_assigned FROM p3_affectations_couche_mouvement
          WHERE organisation_id=NEW.organisation_id AND mouvement_id=NEW.mouvement_source_id AND couche_id=NEW.couche_id;
        SELECT COALESCE(sum(quantite),0) INTO already_linked FROM stock_transferts_provenance_mouvements
          WHERE organisation_id=NEW.organisation_id AND type_evenement='DESTINATION'
            AND source_event_id=NEW.source_event_id AND couche_id=NEW.couche_id;
        IF NEW.statut_provenance<>'TRACE' OR layer_assigned<already_linked+NEW.quantite THEN
          RAISE EXCEPTION 'P3 transfer destination claims layer quantity not assigned to its source movement';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    """)
    op.execute("""
    CREATE TRIGGER p3_transfer_provenance_validate BEFORE INSERT ON stock_transferts_provenance_mouvements
      FOR EACH ROW EXECUTE FUNCTION p3_validate_transfer_provenance()
    """)
    op.execute("ALTER FUNCTION p3_validate_layer_movement_assignment() RENAME TO p3_validate_layer_movement_assignment_pre_transfer")
    op.execute("DROP TRIGGER p3_layer_assignment_validate ON p3_affectations_couche_mouvement")
    op.execute("""
    CREATE FUNCTION p3_validate_layer_movement_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE move_delta bigint; move_sequence bigint; move_type text; move_stock uuid; move_origin text;
            balance_site uuid; balance_lot uuid; pack_id uuid; pack_product uuid;
            layer_product uuid; layer_pack uuid; layer_site uuid; layer_unit text;
            candidate_count bigint; linked_lot_count bigint; active_move_qty bigint;
            original_type text; original_move uuid; original_layer uuid; original_qty bigint;
            original_active bigint; available_qty bigint; untraced bigint;
            is_transfer_in boolean; transfer_source uuid; source_layer_qty bigint; prior_transfer_qty bigint;
    BEGIN
      SELECT m.delta_physique,m.sequence,m.type,m.stock_id,m.origine,b.site_id,b.lot_id,l.conditionnement_id,c.produit_id
        INTO move_delta,move_sequence,move_type,move_stock,move_origin,balance_site,balance_lot,pack_id,pack_product
        FROM stock_mouvements m JOIN stock_emplacements b ON b.id=m.stock_id AND b.organisation_id=m.organisation_id
        JOIN stock_lots l ON l.id=b.lot_id AND l.organisation_id=b.organisation_id
        JOIN catalogue_conditionnements c ON c.id_conditionnement=l.conditionnement_id AND c.organisation_id=l.organisation_id
        WHERE m.id=NEW.mouvement_id AND m.organisation_id=NEW.organisation_id
          AND b.id=NEW.stock_id AND b.site_id=NEW.site_id AND b.lot_id=NEW.lot_id FOR UPDATE OF m,b;
      SELECT produit_id,conditionnement_id,site_id,unite_stock INTO layer_product,layer_pack,layer_site,layer_unit
        FROM p3_couches_acquisition WHERE id_couche=NEW.couche_id AND organisation_id=NEW.organisation_id FOR UPDATE;
      SELECT count(*) INTO linked_lot_count FROM p3_couches_acquisition_mouvements
        WHERE organisation_id=NEW.organisation_id AND couche_id=NEW.couche_id AND lot_id=NEW.lot_id;
      SELECT EXISTS(SELECT 1 FROM stock_transferts_provenance_mouvements e
        WHERE e.organisation_id=NEW.organisation_id AND e.type_evenement='DESTINATION'
          AND e.mouvement_destination_id=NEW.mouvement_id AND e.couche_id=NEW.couche_id
          AND e.quantite=NEW.quantite AND e.statut_provenance='TRACE'
          AND e.source_event_id IS NOT NULL AND e.mouvement_source_id IS NOT NULL)
        INTO is_transfer_in;
      IF move_delta IS NULL OR move_delta=0 OR move_type IS DISTINCT FROM NEW.nature_mouvement
         OR (move_delta>0 AND NEW.sens<>'ENTREE') OR (move_delta<0 AND NEW.sens<>'SORTIE')
         OR layer_product IS DISTINCT FROM NEW.produit_id OR pack_product IS DISTINCT FROM NEW.produit_id
         OR layer_pack IS DISTINCT FROM pack_id OR layer_unit IS DISTINCT FROM NEW.unite_stock
         OR linked_lot_count=0
         OR (layer_site IS DISTINCT FROM NEW.site_id AND NOT is_transfer_in) THEN
        RAISE EXCEPTION 'P3 movement and acquisition layer have incompatible organization, site, product, lot, unit, nature or direction';
      END IF;
      IF (move_type='TRANSFERT_ENTREE' OR move_origin LIKE 'Transfert %') AND NOT is_transfer_in THEN
        RAISE EXCEPTION 'P3 transfer-in allocation requires a persisted source movement and layer link';
      END IF;
      IF is_transfer_in AND NEW.methode_provenance<>'EXPLICITE' THEN
        RAISE EXCEPTION 'P3 transfer-in provenance must be copied explicitly from its source movement';
      END IF;
      IF NEW.methode_provenance='UNIVOQUE' THEN
        SELECT count(DISTINCT layer.id_couche) INTO candidate_count
          FROM p3_couches_acquisition layer JOIN p3_couches_acquisition_mouvements link
            ON link.couche_id=layer.id_couche AND link.organisation_id=layer.organisation_id
          WHERE layer.organisation_id=NEW.organisation_id AND layer.produit_id=NEW.produit_id
            AND layer.unite_stock=NEW.unite_stock AND link.lot_id=NEW.lot_id
            AND (layer.site_id=NEW.site_id OR is_transfer_in);
        IF candidate_count<>1 THEN RAISE EXCEPTION 'UNIVOQUE provenance requires exactly one eligible acquisition layer'; END IF;
      END IF;
      IF NEW.type_evenement='CONTREPASSATION' THEN
        SELECT type_evenement,mouvement_id,couche_id,quantite INTO original_type,original_move,original_layer,original_qty
          FROM p3_affectations_couche_mouvement WHERE id_affectation=NEW.affectation_origine_id
            AND organisation_id=NEW.organisation_id FOR UPDATE;
        IF original_type IS DISTINCT FROM 'AFFECTATION' OR original_move IS DISTINCT FROM NEW.mouvement_id
           OR original_layer IS DISTINCT FROM NEW.couche_id THEN
          RAISE EXCEPTION 'P3 reversal must target an original assignment on the same movement and layer';
        END IF;
        SELECT COALESCE(sum(quantite),0) INTO original_active FROM p3_affectations_couche_mouvement
          WHERE organisation_id=NEW.organisation_id AND type_evenement='CONTREPASSATION'
            AND affectation_origine_id=NEW.affectation_origine_id;
        IF original_active+NEW.quantite>original_qty THEN RAISE EXCEPTION 'P3 assignment reversal exceeds its original quantity'; END IF;
      END IF;
      SELECT COALESCE(sum(CASE WHEN type_evenement='AFFECTATION' THEN quantite ELSE -quantite END),0)
        INTO active_move_qty FROM p3_affectations_couche_mouvement
        WHERE organisation_id=NEW.organisation_id AND mouvement_id=NEW.mouvement_id;
      IF NEW.type_evenement='AFFECTATION' AND active_move_qty+NEW.quantite>abs(move_delta) THEN
        RAISE EXCEPTION 'P3 layer assignments exceed the physical movement quantity';
      ELSIF NEW.type_evenement='CONTREPASSATION' AND active_move_qty-NEW.quantite<0 THEN
        RAISE EXCEPTION 'P3 reversal exceeds active movement assignments';
      END IF;
      IF is_transfer_in AND NEW.type_evenement='AFFECTATION' THEN
        SELECT e.mouvement_source_id INTO transfer_source FROM stock_transferts_provenance_mouvements e
          WHERE e.organisation_id=NEW.organisation_id AND e.type_evenement='DESTINATION'
            AND e.mouvement_destination_id=NEW.mouvement_id AND e.couche_id=NEW.couche_id
            AND e.quantite=NEW.quantite AND e.statut_provenance='TRACE' FOR UPDATE;
        SELECT COALESCE(sum(CASE WHEN type_evenement='AFFECTATION' THEN quantite ELSE -quantite END),0)
          INTO source_layer_qty FROM p3_affectations_couche_mouvement
          WHERE organisation_id=NEW.organisation_id AND mouvement_id=transfer_source AND couche_id=NEW.couche_id;
        SELECT COALESCE(sum(CASE WHEN a.type_evenement='AFFECTATION' THEN a.quantite ELSE -a.quantite END),0)
          INTO prior_transfer_qty
          FROM p3_affectations_couche_mouvement a
          JOIN stock_transferts_provenance_mouvements e ON e.organisation_id=a.organisation_id
            AND e.mouvement_destination_id=a.mouvement_id AND e.couche_id=a.couche_id
          WHERE a.organisation_id=NEW.organisation_id AND e.type_evenement='DESTINATION'
            AND e.source_event_id=(SELECT e2.source_event_id FROM stock_transferts_provenance_mouvements e2
              WHERE e2.organisation_id=NEW.organisation_id AND e2.type_evenement='DESTINATION'
                AND e2.mouvement_destination_id=NEW.mouvement_id AND e2.couche_id=NEW.couche_id
                AND e2.quantite=NEW.quantite AND e2.statut_provenance='TRACE')
            AND e.mouvement_destination_id<>NEW.mouvement_id;
        IF transfer_source IS NULL OR source_layer_qty<prior_transfer_qty+NEW.quantite THEN
          RAISE EXCEPTION 'P3 transfer destination layer exceeds its source assignment';
        END IF;
      END IF;
      IF NEW.sens='SORTIE' AND NEW.type_evenement='AFFECTATION' THEN
        SELECT count(*) INTO untraced FROM stock_mouvements m
          WHERE m.organisation_id=NEW.organisation_id AND m.stock_id=NEW.stock_id
            AND m.delta_physique<>0 AND m.sequence<move_sequence
            AND abs(m.delta_physique)>COALESCE((SELECT sum(link.quantite_stock)
              FROM p3_couches_acquisition_mouvements link WHERE link.organisation_id=NEW.organisation_id
                AND link.mouvement_id=m.id),0)+COALESCE((SELECT sum(CASE WHEN a.type_evenement='AFFECTATION'
              THEN a.quantite ELSE -a.quantite END) FROM p3_affectations_couche_mouvement a
              WHERE a.organisation_id=NEW.organisation_id AND a.mouvement_id=m.id),0);
        IF untraced>0 THEN RAISE EXCEPTION 'Layer availability is not demonstrable: prior physical movements remain unassigned'; END IF;
        SELECT COALESCE(sum(link.quantite_stock),0) INTO available_qty
          FROM p3_couches_acquisition_mouvements link JOIN stock_mouvements receipt_move
            ON receipt_move.id=link.mouvement_id AND receipt_move.organisation_id=link.organisation_id
          WHERE link.organisation_id=NEW.organisation_id AND link.couche_id=NEW.couche_id
            AND receipt_move.stock_id=NEW.stock_id AND receipt_move.sequence<move_sequence;
        SELECT available_qty+COALESCE(sum(CASE WHEN (a.type_evenement='AFFECTATION' AND a.sens='ENTREE')
          OR (a.type_evenement='CONTREPASSATION' AND a.sens='SORTIE') THEN a.quantite ELSE -a.quantite END),0)
          INTO available_qty FROM p3_affectations_couche_mouvement a
          WHERE a.organisation_id=NEW.organisation_id AND a.couche_id=NEW.couche_id AND a.stock_id=NEW.stock_id
            AND EXISTS(SELECT 1 FROM stock_mouvements prior_move WHERE prior_move.id=a.mouvement_id
              AND prior_move.organisation_id=a.organisation_id AND prior_move.sequence<move_sequence);
        IF available_qty<NEW.quantite THEN RAISE EXCEPTION 'P3 acquisition layer does not have demonstrable available quantity'; END IF;
      END IF;
      RETURN NEW;
    END $$
    """)
    op.execute("""
    CREATE TRIGGER p3_layer_assignment_validate BEFORE INSERT ON p3_affectations_couche_mouvement
      FOR EACH ROW EXECUTE FUNCTION p3_validate_layer_movement_assignment()
    """)


def downgrade():
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM stock_transferts_provenance_mouvements)"
    )).scalar_one():
        raise RuntimeError("Refus du downgrade : l'historique de provenance de transferts n'est pas vide.")
    op.execute("DROP TRIGGER IF EXISTS p3_layer_assignment_validate ON p3_affectations_couche_mouvement")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_layer_movement_assignment()")
    op.execute("ALTER FUNCTION p3_validate_layer_movement_assignment_pre_transfer RENAME TO p3_validate_layer_movement_assignment")
    op.execute("""
    CREATE TRIGGER p3_layer_assignment_validate BEFORE INSERT ON p3_affectations_couche_mouvement
      FOR EACH ROW EXECUTE FUNCTION p3_validate_layer_movement_assignment()
    """)
    op.execute("DROP TRIGGER IF EXISTS p3_transfer_provenance_validate ON stock_transferts_provenance_mouvements")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_transfer_provenance()")
    op.execute("DROP TRIGGER IF EXISTS p3_transfer_provenance_append_only ON stock_transferts_provenance_mouvements")
    op.execute("DROP FUNCTION IF EXISTS p3_transfer_provenance_immutable()")
    op.drop_table("stock_transferts_provenance_mouvements")
