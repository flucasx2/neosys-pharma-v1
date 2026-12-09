"""Prepare append-only links from physical P3 movements to acquisition layers.

Revision ID: p3_20261216_01
Revises: p8_20261215_01
"""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op


revision = "p3_20261216_01"
down_revision = "p8_20261215_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSION = ("stock.cout.couche.affecter",
               "Affecter explicitement les mouvements aux couches d’acquisition avec traçabilité")


def _permission():
    code, label = _PERMISSION
    expected = uuid5(_NAMESPACE, "permission:" + code)
    bind = op.get_bind()
    bind.execute(sa.text("""INSERT INTO permissions (id_permission, code, nom)
      VALUES (:id,:code,:label) ON CONFLICT (code) DO NOTHING""").bindparams(
          id=expected, code=code, label=label))
    actual = bind.execute(sa.text(
        "SELECT id_permission FROM permissions WHERE code=:code").bindparams(code=code)).scalar_one()
    if actual != expected:
        raise RuntimeError("Permission P3 d’affectation de couche déjà présente avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p3_affectations_couche_mouvement",
        sa.Column("id_affectation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False),
        sa.Column("stock_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("couche_id", sa.Uuid(), nullable=False),
        sa.Column("quantite", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=False),
        sa.Column("sens", sa.String(8), nullable=False),
        sa.Column("nature_mouvement", sa.String(40), nullable=False),
        sa.Column("methode_provenance", sa.String(16), nullable=False),
        sa.Column("type_evenement", sa.String(20), nullable=False, server_default="AFFECTATION"),
        sa.Column("affectation_origine_id", sa.Uuid(), nullable=True),
        sa.Column("reference_operation", sa.String(200), nullable=False),
        sa.Column("motif", sa.String(2000), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id_affectation", name="pk_p3_affectations_couche_mouvement"),
        sa.UniqueConstraint("id_affectation", "organisation_id", name="uq_p3_layer_assignment_org"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", "position",
                            name="uq_p3_layer_assignment_idempotency_position"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"],
                                name="fk_p3_layer_assignment_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"],
                                name="fk_p3_layer_assignment_site_scope"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"],
                                name="fk_p3_layer_assignment_movement"),
        sa.ForeignKeyConstraint(["stock_id", "organisation_id"], ["stock_emplacements.id", "stock_emplacements.organisation_id"],
                                name="fk_p3_layer_assignment_stock_scope"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"],
                                name="fk_p3_layer_assignment_lot_scope"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"],
                                name="fk_p3_layer_assignment_product_scope"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"],
                                name="fk_p3_layer_assignment_layer_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
                                name="fk_p3_layer_assignment_actor_scope"),
        sa.ForeignKeyConstraint(["affectation_origine_id", "organisation_id"],
                                ["p3_affectations_couche_mouvement.id_affectation", "p3_affectations_couche_mouvement.organisation_id"],
                                name="fk_p3_layer_assignment_reversal_scope"),
        sa.CheckConstraint("quantite > 0", name="ck_p3_layer_assignment_quantity"),
        sa.CheckConstraint("sens IN ('ENTREE','SORTIE')", name="ck_p3_layer_assignment_direction"),
        sa.CheckConstraint("type_evenement IN ('AFFECTATION','CONTREPASSATION')", name="ck_p3_layer_assignment_event"),
        sa.CheckConstraint("methode_provenance IN ('EXPLICITE','UNIVOQUE')", name="ck_p3_layer_assignment_provenance"),
        sa.CheckConstraint("position >= 0 AND length(trim(cle_idempotence)) > 0 AND length(trim(reference_operation)) > 0",
                           name="ck_p3_layer_assignment_idempotency_operation"),
        sa.CheckConstraint("(type_evenement='AFFECTATION' AND affectation_origine_id IS NULL) OR "
                           "(type_evenement='CONTREPASSATION' AND affectation_origine_id IS NOT NULL "
                           "AND COALESCE(length(trim(motif)),0) > 0)", name="ck_p3_layer_assignment_reversal_shape"),
    )
    for column in ("organisation_id", "site_id", "mouvement_id", "stock_id", "lot_id", "produit_id", "couche_id"):
        op.create_index(f"ix_p3_layer_assignment_{column}", "p3_affectations_couche_mouvement", [column])
    op.create_index("ix_p3_layer_assignment_movement", "p3_affectations_couche_mouvement",
                    ["organisation_id", "site_id", "mouvement_id"])
    op.create_index("ix_p3_layer_assignment_layer_stock", "p3_affectations_couche_mouvement",
                    ["organisation_id", "couche_id", "stock_id"])
    op.create_index("ix_p3_layer_assignment_operation", "p3_affectations_couche_mouvement",
                    ["organisation_id", "reference_operation"])

    op.execute("""
    CREATE FUNCTION p3_validate_layer_movement_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE move_delta bigint; move_sequence bigint; move_type text; move_stock uuid; balance_site uuid; balance_lot uuid;
            pack_id uuid; pack_product uuid; layer_product uuid; layer_pack uuid; layer_site uuid;
            layer_unit text; candidate_count bigint; linked_lot_count bigint; active_move_qty bigint;
            original_type text; original_move uuid; original_layer uuid; original_qty bigint;
            original_active bigint; available_qty bigint; untraced bigint;
    BEGIN
      SELECT m.delta_physique,m.sequence,m.type,m.stock_id,b.site_id,b.lot_id,l.conditionnement_id,c.produit_id
        INTO move_delta,move_sequence,move_type,move_stock,balance_site,balance_lot,pack_id,pack_product
        FROM stock_mouvements m
        JOIN stock_emplacements b ON b.id=m.stock_id AND b.organisation_id=m.organisation_id
        JOIN stock_lots l ON l.id=b.lot_id AND l.organisation_id=b.organisation_id
        JOIN catalogue_conditionnements c ON c.id_conditionnement=l.conditionnement_id AND c.organisation_id=l.organisation_id
        WHERE m.id=NEW.mouvement_id AND m.organisation_id=NEW.organisation_id
          AND b.id=NEW.stock_id AND b.site_id=NEW.site_id AND b.lot_id=NEW.lot_id
        FOR UPDATE OF m,b;
      SELECT produit_id,conditionnement_id,site_id,unite_stock INTO layer_product,layer_pack,layer_site,layer_unit
        FROM p3_couches_acquisition WHERE id_couche=NEW.couche_id AND organisation_id=NEW.organisation_id
        FOR UPDATE;
      SELECT count(*) INTO linked_lot_count FROM p3_couches_acquisition_mouvements
        WHERE organisation_id=NEW.organisation_id AND couche_id=NEW.couche_id AND lot_id=NEW.lot_id;
      IF move_delta IS NULL OR move_delta=0 OR move_type IS DISTINCT FROM NEW.nature_mouvement
         OR (move_delta>0 AND NEW.sens<>'ENTREE') OR (move_delta<0 AND NEW.sens<>'SORTIE')
         OR layer_product IS DISTINCT FROM NEW.produit_id OR pack_product IS DISTINCT FROM NEW.produit_id
         OR layer_pack IS DISTINCT FROM pack_id OR layer_unit IS DISTINCT FROM NEW.unite_stock
         OR linked_lot_count=0
         OR (layer_site IS DISTINCT FROM NEW.site_id AND move_type<>'TRANSFERT_ENTREE') THEN
        RAISE EXCEPTION 'P3 movement and acquisition layer have incompatible organization, site, product, lot, unit, nature or direction';
      END IF;
      IF move_type='TRANSFERT_ENTREE' THEN
        RAISE EXCEPTION 'P3 transfer-in provenance requires a persisted source movement link, not available in this lot';
      END IF;

      IF NEW.methode_provenance='UNIVOQUE' THEN
        SELECT count(DISTINCT layer.id_couche) INTO candidate_count
          FROM p3_couches_acquisition layer
          JOIN p3_couches_acquisition_mouvements link ON link.couche_id=layer.id_couche
            AND link.organisation_id=layer.organisation_id
          WHERE layer.organisation_id=NEW.organisation_id AND layer.produit_id=NEW.produit_id
            AND layer.unite_stock=NEW.unite_stock AND link.lot_id=NEW.lot_id
            AND (layer.site_id=NEW.site_id OR move_type='TRANSFERT_ENTREE');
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

      IF NEW.sens='SORTIE' AND NEW.type_evenement='AFFECTATION' THEN
        SELECT count(*) INTO untraced FROM stock_mouvements m
          WHERE m.organisation_id=NEW.organisation_id AND m.stock_id=NEW.stock_id
            AND m.delta_physique<>0 AND m.sequence<move_sequence
            AND abs(m.delta_physique) >
              COALESCE((SELECT sum(link.quantite_stock) FROM p3_couches_acquisition_mouvements link
                        WHERE link.organisation_id=NEW.organisation_id AND link.mouvement_id=m.id),0)
              + COALESCE((SELECT sum(CASE WHEN a.type_evenement='AFFECTATION' THEN a.quantite ELSE -a.quantite END)
                          FROM p3_affectations_couche_mouvement a
                          WHERE a.organisation_id=NEW.organisation_id AND a.mouvement_id=m.id),0);
        IF untraced>0 THEN RAISE EXCEPTION 'Layer availability is not demonstrable: prior physical movements remain unassigned'; END IF;
        SELECT COALESCE(sum(link.quantite_stock),0) INTO available_qty
          FROM p3_couches_acquisition_mouvements link
          JOIN stock_mouvements receipt_move ON receipt_move.id=link.mouvement_id
            AND receipt_move.organisation_id=link.organisation_id
          WHERE link.organisation_id=NEW.organisation_id AND link.couche_id=NEW.couche_id
            AND receipt_move.stock_id=NEW.stock_id AND receipt_move.sequence<move_sequence;
        SELECT available_qty + COALESCE(sum(CASE
          WHEN (a.type_evenement='AFFECTATION' AND a.sens='ENTREE') OR (a.type_evenement='CONTREPASSATION' AND a.sens='SORTIE') THEN a.quantite
          ELSE -a.quantite END),0) INTO available_qty
          FROM p3_affectations_couche_mouvement a
          WHERE a.organisation_id=NEW.organisation_id AND a.couche_id=NEW.couche_id
            AND a.stock_id=NEW.stock_id AND EXISTS (
              SELECT 1 FROM stock_mouvements prior_move
              WHERE prior_move.id=a.mouvement_id AND prior_move.organisation_id=a.organisation_id
                AND prior_move.sequence<move_sequence);
        IF available_qty<NEW.quantite THEN RAISE EXCEPTION 'P3 acquisition layer does not have demonstrable available quantity'; END IF;
      END IF;
      RETURN NEW;
    END $$;
    """)
    op.execute("""
    CREATE TRIGGER p3_layer_assignment_validate BEFORE INSERT ON p3_affectations_couche_mouvement
      FOR EACH ROW EXECUTE FUNCTION p3_validate_layer_movement_assignment()
    """)
    op.execute("""
    CREATE FUNCTION p3_layer_assignment_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'P3 layer movement assignments are append-only'; END $$
    """)
    op.execute("""
    CREATE TRIGGER p3_layer_assignment_append_only BEFORE UPDATE OR DELETE ON p3_affectations_couche_mouvement
      FOR EACH ROW EXECUTE FUNCTION p3_layer_assignment_immutable()
    """)
    _permission()


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS p3_layer_assignment_append_only ON p3_affectations_couche_mouvement")
    op.execute("DROP FUNCTION IF EXISTS p3_layer_assignment_immutable()")
    op.execute("DROP TRIGGER IF EXISTS p3_layer_assignment_validate ON p3_affectations_couche_mouvement")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_layer_movement_assignment()")
    op.drop_table("p3_affectations_couche_mouvement")
    permission = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    op.execute(sa.delete(permission).where(
        permission.c.id_permission == uuid5(_NAMESPACE, "permission:" + _PERMISSION[0])))
