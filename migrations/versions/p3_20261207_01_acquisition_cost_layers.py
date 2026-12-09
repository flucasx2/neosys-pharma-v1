"""Add immutable P3 acquisition cost layers sourced from confirmed P7 receipts."""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "p3_20261207_01"
down_revision = "intp6_20261204_02"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSION = "stock.cout.corriger"


def upgrade() -> None:
    # Composite keys let the new evidence enforce tenant scope at the database boundary.
    op.create_unique_constraint("uq_p6_ligne_org", "p6_lignes_commande_fournisseur", ["id_ligne", "organisation_id"])
    op.drop_constraint("fk_p7_ligne_commande", "p7_lignes_bon_reception", type_="foreignkey")
    op.create_foreign_key(
        "fk_p7_ligne_commande", "p7_lignes_bon_reception", "p6_lignes_commande_fournisseur",
        ["ligne_commande_id", "organisation_id"], ["id_ligne", "organisation_id"],
    )
    op.create_unique_constraint("uq_p7_detail_bon_scope", "p7_details_lots_reception", ["id_detail", "organisation_id", "bon_id"])

    op.create_table(
        "p3_couches_acquisition",
        sa.Column("id_couche", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_reception_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_commande_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_payante", sa.BigInteger(), nullable=False),
        sa.Column("quantite_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_stock", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=False),
        sa.Column("facteur_numerateur", sa.BigInteger(), nullable=False),
        sa.Column("facteur_denominateur", sa.BigInteger(), nullable=False),
        sa.Column("prix_unitaire_source", sa.Numeric(16, 4), nullable=True),
        sa.Column("devise", sa.String(3), nullable=True),
        sa.Column("base_prix", sa.String(16), server_default="NON_PRECISEE", nullable=False),
        sa.Column("statut_cout", sa.String(12), nullable=False),
        sa.Column("mode_approvisionnement", sa.String(16), nullable=False),
        sa.Column("provenance", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_stock > 0 AND facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p3_couche_quantities"),
        sa.CheckConstraint("statut_cout IN ('CONNU','INCONNU')", name="ck_p3_couche_cost_status"),
        sa.CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p3_couche_price_basis"),
        sa.CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p3_couche_supply_mode"),
        sa.CheckConstraint("prix_unitaire_source IS NULL OR prix_unitaire_source >= 0", name="ck_p3_couche_source_price"),
        sa.CheckConstraint("(statut_cout = 'CONNU') = (prix_unitaire_source IS NOT NULL AND devise IS NOT NULL)", name="ck_p3_couche_known_cost_complete"),
        sa.CheckConstraint("devise IS NULL OR (length(devise) = 3 AND devise = upper(devise))", name="ck_p3_couche_currency"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p3_couche_org"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p3_couche_reception_line_scope"),
        sa.ForeignKeyConstraint(["bon_id", "organisation_id", "site_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"], name="fk_p3_couche_bon_site_scope"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p3_couche_p6_line_scope"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p3_couche_product_scope"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p3_couche_pack_product_scope"),
        sa.PrimaryKeyConstraint("id_couche", name="pk_p3_couches_acquisition"),
        sa.UniqueConstraint("id_couche", "organisation_id", name="uq_p3_couche_org"),
        sa.UniqueConstraint("ligne_reception_id", "organisation_id", name="uq_p3_couche_reception_line"),
    )
    for col in ("organisation_id", "site_id", "bon_id", "ligne_reception_id", "ligne_commande_id", "produit_id", "conditionnement_id"):
        op.create_index(f"ix_p3_couches_acquisition_{col}", "p3_couches_acquisition", [col])
    op.create_index("ix_p3_couche_org_site_product", "p3_couches_acquisition", ["organisation_id", "site_id", "produit_id"])
    op.create_index("ix_p3_couche_p6_line", "p3_couches_acquisition", ["organisation_id", "ligne_commande_id"])

    op.create_table(
        "p3_couches_acquisition_mouvements",
        sa.Column("id_liaison", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("couche_id", sa.Uuid(), nullable=False),
        sa.Column("detail_reception_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_stock", sa.BigInteger(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("quantite_stock > 0", name="ck_p3_couche_movement_quantity"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p3_couche_movement_org"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p3_couche_movement_layer_scope"),
        sa.ForeignKeyConstraint(["detail_reception_id", "organisation_id", "bon_id"], ["p7_details_lots_reception.id_detail", "p7_details_lots_reception.organisation_id", "p7_details_lots_reception.bon_id"], name="fk_p3_couche_movement_detail_scope"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p3_couche_movement_site_scope"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p3_couche_movement_lot_scope"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p3_couche_movement_stock_movement"),
        sa.PrimaryKeyConstraint("id_liaison", name="pk_p3_couches_acquisition_mouvements"),
        sa.UniqueConstraint("detail_reception_id", "organisation_id", name="uq_p3_couche_movement_detail"),
        sa.UniqueConstraint("mouvement_id", "organisation_id", name="uq_p3_couche_movement_stock_movement"),
    )
    for col in ("organisation_id", "couche_id", "detail_reception_id"):
        op.create_index(f"ix_p3_couches_acquisition_mouvements_{col}", "p3_couches_acquisition_mouvements", [col])
    op.create_index("ix_p3_couche_movement_scope", "p3_couches_acquisition_mouvements", ["organisation_id", "bon_id", "site_id"])

    op.create_table(
        "p3_corrections_couche_acquisition",
        sa.Column("id_correction", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("couche_id", sa.Uuid(), nullable=False),
        sa.Column("correction_precedente_id", sa.Uuid(), nullable=True),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("type_correction", sa.String(32), nullable=False),
        sa.Column("statut_cout", sa.String(12), nullable=False),
        sa.Column("prix_unitaire_source", sa.Numeric(16, 4), nullable=True),
        sa.Column("devise", sa.String(3), nullable=True),
        sa.Column("base_prix", sa.String(16), nullable=False),
        sa.Column("provenance", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("justification", sa.String(2000), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("type_correction IN ('COUT_DOCUMENTE','COUT_CORRIGE','COUT_REQUALIFIE_INCONNU')", name="ck_p3_cost_correction_type"),
        sa.CheckConstraint("statut_cout IN ('CONNU','INCONNU')", name="ck_p3_cost_correction_status"),
        sa.CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p3_cost_correction_basis"),
        sa.CheckConstraint("prix_unitaire_source IS NULL OR prix_unitaire_source >= 0", name="ck_p3_cost_correction_price"),
        sa.CheckConstraint("(statut_cout = 'CONNU') = (prix_unitaire_source IS NOT NULL AND devise IS NOT NULL)", name="ck_p3_cost_correction_known_complete"),
        sa.CheckConstraint("revision > 0", name="ck_p3_cost_correction_revision"),
        sa.CheckConstraint("length(trim(justification)) > 0", name="ck_p3_cost_correction_reason"),
        sa.CheckConstraint("devise IS NULL OR (length(devise) = 3 AND devise = upper(devise))", name="ck_p3_cost_correction_currency"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p3_cost_correction_org"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p3_cost_correction_layer_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p3_cost_correction_actor_scope"),
        sa.ForeignKeyConstraint(["correction_precedente_id", "organisation_id"], ["p3_corrections_couche_acquisition.id_correction", "p3_corrections_couche_acquisition.organisation_id"], name="fk_p3_cost_correction_previous_scope"),
        sa.PrimaryKeyConstraint("id_correction", name="pk_p3_corrections_couche_acquisition"),
        sa.UniqueConstraint("id_correction", "organisation_id", name="uq_p3_cost_correction_org"),
        sa.UniqueConstraint("couche_id", "revision", name="uq_p3_cost_correction_revision"),
    )
    for col in ("organisation_id", "couche_id"):
        op.create_index(f"ix_p3_corrections_couche_acquisition_{col}", "p3_corrections_couche_acquisition", [col])
    op.create_index("ix_p3_cost_correction_layer", "p3_corrections_couche_acquisition", ["organisation_id", "couche_id", "revision"])

    permission = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    op.bulk_insert(permission, [{
        "id_permission": uuid5(_NAMESPACE, "permission:" + _PERMISSION),
        "code": _PERMISSION,
        "nom": "Corriger les informations de coût d’acquisition avec justification",
    }])

    # A direct SQL insert cannot create cost before confirmation or alter evidence later.
    op.execute("""
    CREATE FUNCTION p3_validate_acquisition_layer() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE bon_status text; bon_mode text; bon_command uuid; line_bon uuid; line_org uuid;
            p6_command uuid; p6_product uuid; p6_pack uuid; p6_mode text;
    BEGIN
      SELECT statut, mode_approvisionnement, commande_id INTO bon_status, bon_mode, bon_command
      FROM p7_bons_reception WHERE id_bon=NEW.bon_id AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id;
      SELECT bon_id, organisation_id INTO line_bon, line_org
      FROM p7_lignes_bon_reception WHERE id_ligne_reception=NEW.ligne_reception_id;
      SELECT line.commande_id, line.produit_id, line.conditionnement_id, command.mode_approvisionnement
      INTO p6_command, p6_product, p6_pack, p6_mode
      FROM p6_lignes_commande_fournisseur AS line
      JOIN p6_commandes_fournisseur AS command ON command.id_commande=line.commande_id AND command.organisation_id=line.organisation_id
      WHERE line.id_ligne=NEW.ligne_commande_id AND line.organisation_id=NEW.organisation_id;
      IF bon_status IS DISTINCT FROM 'CONFIRME' OR NEW.mode_approvisionnement IS DISTINCT FROM bon_mode
         OR line_bon IS DISTINCT FROM NEW.bon_id OR line_org IS DISTINCT FROM NEW.organisation_id
         OR p6_command IS DISTINCT FROM bon_command OR p6_product IS DISTINCT FROM NEW.produit_id
         OR p6_pack IS DISTINCT FROM NEW.conditionnement_id OR p6_mode IS DISTINCT FROM bon_mode THEN
        RAISE EXCEPTION 'P3 acquisition layer requires its confirmed, same-scope P7 receipt';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER p3_acquisition_confirmed_guard BEFORE INSERT ON p3_couches_acquisition
      FOR EACH ROW EXECUTE FUNCTION p3_validate_acquisition_layer();
    """)
    op.execute("""
    CREATE FUNCTION p3_validate_acquisition_movement() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE layer_line uuid; layer_site uuid; detail_line uuid; detail_qty bigint;
            detail_movement uuid; detail_site uuid; detail_lot uuid;
    BEGIN
      SELECT ligne_reception_id, site_id INTO layer_line, layer_site FROM p3_couches_acquisition
      WHERE id_couche=NEW.couche_id AND organisation_id=NEW.organisation_id AND bon_id=NEW.bon_id AND site_id=NEW.site_id;
      SELECT ligne_reception_id, quantite_acceptee_stock, mouvement_id, site_id, lot_id
      INTO detail_line, detail_qty, detail_movement, detail_site, detail_lot
      FROM p7_details_lots_reception WHERE id_detail=NEW.detail_reception_id AND organisation_id=NEW.organisation_id AND bon_id=NEW.bon_id;
      IF layer_line IS NULL OR detail_line IS DISTINCT FROM layer_line OR detail_qty IS DISTINCT FROM NEW.quantite_stock
         OR detail_movement IS DISTINCT FROM NEW.mouvement_id OR detail_site IS DISTINCT FROM NEW.site_id
         OR detail_lot IS DISTINCT FROM NEW.lot_id OR layer_site IS DISTINCT FROM NEW.site_id THEN
        RAISE EXCEPTION 'P3 acquisition movement must match its P7 detail and layer';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER p3_acquisition_movement_scope_guard BEFORE INSERT ON p3_couches_acquisition_mouvements
      FOR EACH ROW EXECUTE FUNCTION p3_validate_acquisition_movement();
    """)
    op.execute("""
    CREATE FUNCTION p3_validate_acquisition_movement_sum() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE target_layer uuid; expected_qty bigint; linked_qty bigint; link_count bigint;
    BEGIN
      IF TG_TABLE_NAME = 'p3_couches_acquisition' THEN target_layer := NEW.id_couche; ELSE target_layer := NEW.couche_id; END IF;
      SELECT quantite_stock INTO expected_qty FROM p3_couches_acquisition WHERE id_couche=target_layer;
      SELECT count(*), COALESCE(sum(quantite_stock),0) INTO link_count, linked_qty
      FROM p3_couches_acquisition_mouvements WHERE couche_id=target_layer;
      IF expected_qty IS NULL OR link_count = 0 OR linked_qty <> expected_qty THEN
        RAISE EXCEPTION 'P3 acquisition movement links must equal the confirmed received stock quantity';
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER p3_acquisition_layer_movement_sum AFTER INSERT ON p3_couches_acquisition
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION p3_validate_acquisition_movement_sum();
    CREATE CONSTRAINT TRIGGER p3_acquisition_links_movement_sum AFTER INSERT ON p3_couches_acquisition_mouvements
      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION p3_validate_acquisition_movement_sum();
    """)
    for table in ("p3_couches_acquisition", "p3_couches_acquisition_mouvements", "p3_corrections_couche_acquisition"):
        op.execute(f"""
        CREATE FUNCTION {table}_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'P3 acquisition evidence is append-only'; END $$;
        CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
          FOR EACH ROW EXECUTE FUNCTION {table}_immutable();
        """)


def downgrade() -> None:
    for table in ("p3_couches_acquisition", "p3_couches_acquisition_mouvements", "p3_corrections_couche_acquisition"):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
        op.execute(f"DROP FUNCTION IF EXISTS {table}_immutable()")
    op.execute("DROP TRIGGER IF EXISTS p3_acquisition_links_movement_sum ON p3_couches_acquisition_mouvements")
    op.execute("DROP TRIGGER IF EXISTS p3_acquisition_layer_movement_sum ON p3_couches_acquisition")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_acquisition_movement_sum()")
    op.execute("DROP TRIGGER IF EXISTS p3_acquisition_movement_scope_guard ON p3_couches_acquisition_mouvements")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_acquisition_movement()")
    op.execute("DROP TRIGGER IF EXISTS p3_acquisition_confirmed_guard ON p3_couches_acquisition")
    op.execute("DROP FUNCTION IF EXISTS p3_validate_acquisition_layer()")
    op.drop_table("p3_corrections_couche_acquisition")
    op.drop_table("p3_couches_acquisition_mouvements")
    op.drop_table("p3_couches_acquisition")
    op.drop_constraint("uq_p7_detail_bon_scope", "p7_details_lots_reception", type_="unique")
    op.drop_constraint("fk_p7_ligne_commande", "p7_lignes_bon_reception", type_="foreignkey")
    op.create_foreign_key("fk_p7_ligne_commande", "p7_lignes_bon_reception", "p6_lignes_commande_fournisseur", ["ligne_commande_id"], ["id_ligne"])
    op.drop_constraint("uq_p6_ligne_org", "p6_lignes_commande_fournisseur", type_="unique")
    permission = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    op.execute(sa.delete(permission).where(permission.c.id_permission == uuid5(_NAMESPACE, "permission:" + _PERMISSION)))
