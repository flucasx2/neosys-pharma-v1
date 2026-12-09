"""Commandes fournisseurs, snapshots, transitions et permissions P6-03.

Revision ID: intp6_20261111_03
Revises: intp6_20261111_02
"""
from uuid import UUID, uuid5
from alembic import op
import sqlalchemy as sa

revision = "intp6_20261111_03"
down_revision = "intp6_20261111_02"
branch_labels = None
depends_on = None

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
PERMISSIONS = (
    ("commande_fournisseur.consulter", "Consulter les commandes fournisseurs"),
    ("commande_fournisseur.preparer", "Préparer et modifier les commandes fournisseurs"),
    ("commande_fournisseur.valider", "Valider les commandes fournisseurs"),
    ("commande_fournisseur.transmettre", "Attester la transmission manuelle des commandes fournisseurs"),
    ("commande_fournisseur.annuler", "Annuler les commandes fournisseurs non réceptionnées"),
    ("commande_fournisseur.prix_deroger", "Saisir un prix d’achat dérogatoire avec motif"),
)


def upgrade():
    op.create_table(
        "p6_commandes_fournisseur",
        sa.Column("id_commande", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("liste_source_id", sa.Uuid(), nullable=True),
        sa.Column("reference", sa.String(40), nullable=False),
        sa.Column("statut", sa.String(24), server_default="EN_PREPARATION", nullable=False),
        sa.Column("date_livraison_souhaitee", sa.Date(), nullable=True),
        sa.Column("total", sa.Numeric(16, 2), nullable=True),
        sa.Column("devise", sa.String(3), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("instantane_commercial", sa.JSON(), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("validee_par", sa.Uuid(), nullable=True),
        sa.Column("validee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transmise_par", sa.Uuid(), nullable=True),
        sa.Column("transmise_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reference_externe", sa.String(200), nullable=True),
        sa.Column("annulee_par", sa.Uuid(), nullable=True),
        sa.Column("annulee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_annulation", sa.String(1000), nullable=True),
        sa.CheckConstraint("statut IN ('EN_PREPARATION','VALIDEE','TRANSMISE','ANNULEE')", name="ck_p6_commande_statut"),
        sa.CheckConstraint("revision > 0", name="ck_p6_commande_revision"),
        sa.CheckConstraint("total IS NULL OR total >= 0", name="ck_p6_commande_total"),
        sa.CheckConstraint("(statut NOT IN ('VALIDEE','TRANSMISE')) OR (validee_par IS NOT NULL AND validee_le IS NOT NULL AND instantane_commercial IS NOT NULL)", name="ck_p6_commande_validation_snapshot"),
        sa.CheckConstraint("statut <> 'TRANSMISE' OR (transmise_par IS NOT NULL AND transmise_le IS NOT NULL)", name="ck_p6_commande_transmission_attestee"),
        sa.CheckConstraint("statut <> 'ANNULEE' OR (annulee_par IS NOT NULL AND annulee_le IS NOT NULL AND motif_annulation IS NOT NULL)", name="ck_p6_commande_annulation_motivee"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_commande_organisation"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p6_commande_site_org"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p6_commande_fournisseur_org"),
        sa.ForeignKeyConstraint(["liste_source_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_commande_liste_source_org"),
        sa.ForeignKeyConstraint(["cree_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_commande_createur"),
        sa.ForeignKeyConstraint(["validee_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_commande_validateur"),
        sa.ForeignKeyConstraint(["transmise_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_commande_transmetteur"),
        sa.ForeignKeyConstraint(["annulee_par"], ["utilisateurs.id_utilisateur"], name="fk_p6_commande_annulateur"),
        sa.PrimaryKeyConstraint("id_commande", name="pk_p6_commandes_fournisseur"),
        sa.UniqueConstraint("id_commande", "organisation_id", name="uq_p6_commande_org"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p6_commande_org_reference"),
    )
    op.create_index("ix_p6_commandes_fournisseur_organisation_id", "p6_commandes_fournisseur", ["organisation_id"])
    op.create_index("ix_p6_commandes_fournisseur_site_id", "p6_commandes_fournisseur", ["site_id"])
    op.create_index("ix_p6_commandes_fournisseur_fournisseur_id", "p6_commandes_fournisseur", ["fournisseur_id"])
    op.create_index("ix_p6_commandes_fournisseur_liste_source_id", "p6_commandes_fournisseur", ["liste_source_id"])
    op.create_index("ix_p6_commande_org_site_date", "p6_commandes_fournisseur", ["organisation_id", "site_id", "cree_le"])
    op.create_index("ix_p6_commande_org_site_statut", "p6_commandes_fournisseur", ["organisation_id", "site_id", "statut"])

    op.create_table(
        "p6_lignes_commande_fournisseur",
        sa.Column("id_ligne", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=False),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=False),
        sa.Column("quantite", sa.Integer(), nullable=False),
        sa.Column("prix_unitaire", sa.Numeric(14, 2), nullable=True),
        sa.Column("devise", sa.String(3), nullable=True),
        sa.Column("montant_ligne", sa.Numeric(16, 2), nullable=True),
        sa.Column("tarif_id", sa.Uuid(), nullable=True),
        sa.Column("tarif_version", sa.Integer(), nullable=True),
        sa.Column("prix_derogatoire", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("motif_derogation", sa.String(1000), nullable=True),
        sa.Column("reference_fournisseur_snapshot", sa.String(200), nullable=True),
        sa.Column("quantite_ug_attendue", sa.Integer(), nullable=True),
        sa.Column("source_liste_id", sa.Uuid(), nullable=True),
        sa.Column("source_ligne_id", sa.Uuid(), nullable=True),
        sa.Column("quantite_suggeree_initiale", sa.Integer(), nullable=True),
        sa.Column("instantane_commercial", sa.JSON(), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("quantite > 0", name="ck_p6_ligne_commande_quantite"),
        sa.CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_p6_ligne_commande_prix"),
        sa.CheckConstraint("montant_ligne IS NULL OR montant_ligne >= 0", name="ck_p6_ligne_commande_montant"),
        sa.CheckConstraint("(source_liste_id IS NULL) = (source_ligne_id IS NULL)", name="ck_p6_ligne_source_complete"),
        sa.CheckConstraint("(source_ligne_id IS NULL) = (quantite_suggeree_initiale IS NULL)", name="ck_p6_ligne_source_quantite"),
        sa.CheckConstraint("quantite_suggeree_initiale IS NULL OR quantite_suggeree_initiale > 0", name="ck_p6_ligne_source_quantite_positive"),
        sa.CheckConstraint("quantite_ug_attendue IS NULL OR quantite_ug_attendue >= 0", name="ck_p6_ligne_ug"),
        sa.CheckConstraint("devise IS NULL OR length(devise) = 3", name="ck_p6_ligne_devise"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_ligne_organisation"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p6_ligne_commande_org"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_p6_ligne_produit_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "produit_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.produit_id", "catalogue_conditionnements.organisation_id"], name="fk_p6_ligne_conditionnement_produit_org"),
        sa.ForeignKeyConstraint(["source_liste_id", "organisation_id"], ["p6_listes_commande.id_liste", "p6_listes_commande.organisation_id"], name="fk_p6_ligne_source_liste_org"),
        sa.ForeignKeyConstraint(["tarif_id"], ["tarifs_fournisseur.id_tarif"], name="fk_p6_ligne_tarif"),
        sa.PrimaryKeyConstraint("id_ligne", name="pk_p6_lignes_commande_fournisseur"),
        sa.UniqueConstraint("commande_id", "conditionnement_id", name="uq_p6_commande_ligne_conditionnement"),
    )
    for column in ("organisation_id", "commande_id", "produit_id", "conditionnement_id", "source_liste_id", "source_ligne_id"):
        op.create_index(f"ix_p6_lignes_commande_fournisseur_{column}", "p6_lignes_commande_fournisseur", [column])
    op.create_index("ix_p6_ligne_commande_org", "p6_lignes_commande_fournisseur", ["organisation_id", "commande_id"])
    op.create_index("ix_p6_ligne_source", "p6_lignes_commande_fournisseur", ["source_ligne_id"])

    op.create_table(
        "p6_evenements_commande_fournisseur",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("type_objet", sa.String(40), nullable=False),
        sa.Column("id_objet", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("avant", sa.JSON(), nullable=True),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p6_event_commande_organisation"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p6_event_commande_org"),
        sa.ForeignKeyConstraint(["acteur_id"], ["utilisateurs.id_utilisateur"], name="fk_p6_event_commande_acteur"),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p6_evenements_commande_fournisseur"),
    )
    for column in ("organisation_id", "commande_id", "id_objet"):
        op.create_index(f"ix_p6_evenements_commande_fournisseur_{column}", "p6_evenements_commande_fournisseur", [column])
    op.create_index("ix_p6_event_commande_date", "p6_evenements_commande_fournisseur", ["organisation_id", "commande_id", "cree_le"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
    CREATE FUNCTION p6_commande_proteger_historique() RETURNS trigger AS $$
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
               OR NEW.instantane_commercial IS DISTINCT FROM OLD.instantane_commercial THEN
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
    CREATE TRIGGER p6_commande_historique_guard BEFORE UPDATE OR DELETE ON p6_commandes_fournisseur
        FOR EACH ROW EXECUTE FUNCTION p6_commande_proteger_historique();
    CREATE TRIGGER p6_ligne_commande_historique_guard BEFORE UPDATE OR DELETE ON p6_lignes_commande_fournisseur
        FOR EACH ROW EXECUTE FUNCTION p6_commande_proteger_historique();
        """)

    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    bind = op.get_bind()
    for code, name in PERMISSIONS:
        if not bind.execute(sa.select(permissions.c.id_permission).where(permissions.c.code == code)).first():
            bind.execute(sa.insert(permissions).values(id_permission=uuid5(NAMESPACE, "permission:" + code), code=code, nom=name))


def downgrade():
    bind = op.get_bind()
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()))
    links = sa.table("roles_permissions", sa.column("permission_id", sa.Uuid()))
    ids = [uuid5(NAMESPACE, "permission:" + code) for code, _ in PERMISSIONS]
    bind.execute(sa.delete(links).where(links.c.permission_id.in_(ids)))
    bind.execute(sa.delete(permissions).where(permissions.c.code.in_([code for code, _ in PERMISSIONS])))
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p6_ligne_commande_historique_guard ON p6_lignes_commande_fournisseur")
        op.execute("DROP TRIGGER IF EXISTS p6_commande_historique_guard ON p6_commandes_fournisseur")
        op.execute("DROP FUNCTION IF EXISTS p6_commande_proteger_historique()")
    for table in ("p6_evenements_commande_fournisseur", "p6_lignes_commande_fournisseur", "p6_commandes_fournisseur"):
        op.drop_table(table)
