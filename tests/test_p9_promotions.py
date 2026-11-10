from datetime import date, datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from test_authentification import account, db, login
from test_catalogue import basic, grant, post, root
from test_p1_vertical import raw_client
from neosys_pharma.domain.promotions import Promotion, money, periods_overlap, promotion_rate
from neosys_pharma.infrastructure.catalogue_models import CategorieProduitModel, ProduitModel
from neosys_pharma.infrastructure.database import Base
from neosys_pharma.infrastructure.organisation_models import OrganisationModel, SiteModel
from neosys_pharma.infrastructure.promotion_models import PromotionEventModel, PromotionModel, PromotionVersionModel
from neosys_pharma.infrastructure.securite_models import (
    AffectationRoleModel, AffectationSiteModel, RoleModel, RolePermissionModel,
)
from neosys_pharma.domain.organisation.permissions_systeme import permission_id

DAY = date(2026, 11, 5)
PROMO_PERMISSIONS = (
    "catalogue.consulter", "catalogue.gerer", "promotion.consulter", "promotion.gerer", "promotion.plafond.gerer",
)


def promo_root(a):
    return f'/api/promotions/organisations/{a["org"]}'


def add_second_site_right(c, a):
    gen = db(c); session = next(gen)
    try:
        site = session.get(SiteModel, a["other"])
        assignment = AffectationSiteModel(
            id_affectation_site=uuid4(), utilisateur_id=a["user"], site_id=site.id_site,
            organisation_id=a["org"], date_debut=date(2020, 1, 1), date_fin=None, actif=True,
        )
        session.add(assignment); session.flush()
        role = session.scalar(select(RoleModel).where(RoleModel.organisation_id == a["org"], RoleModel.code == "CATALOGUE_P9"))
        session.add(AffectationRoleModel(affectation_site_id=assignment.id_affectation_site,
            role_id=role.id_role, organisation_id=a["org"], role_scope=role.scope_id))
        session.commit()
    finally:
        gen.close()


def p9_setup(c, a):
    grant(c, a, PROMO_PERMISSIONS)
    login_result = login(c, a)
    assert login_result.status_code == 200, login_result.text
    category, data, product = basic(c, a)
    assert c.post(promo_root(a), json={}).status_code == 422
    gen = db(c); session = next(gen)
    try:
        category_row = session.get(CategorieProduitModel, UUID(product["categorie_id"])) if product.get("categorie_id") else session.scalar(select(CategorieProduitModel).where(CategorieProduitModel.organisation_id == a["org"], CategorieProduitModel.code == "MED"))
        category_row.promotion_autorisee = True
        product_row = session.get(ProduitModel, UUID(product["id_produit"]))
        product_row.regime_tva_code = "P9_TVA"
        session.commit()
    finally:
        gen.close()
    product_root = root(a)
    assert c.post(product_root + "/tarification/tva", json={"code":"P9_TVA", "nom":"TVA P9 test", "taux":"10", "debut":"2020-01-01"}).status_code == 201
    pack_id = product["conditionnements"][0]["id_conditionnement"]
    tariff = c.post(product_root + "/tarification/references", json={
        "conditionnement_id": pack_id, "montant_ht":"10000", "devise":"XAF", "debut":"2020-01-01",
    })
    assert tariff.status_code == 201, tariff.text
    second_product = c.post(product_root + "/produits", json={
        "nom":"Produit P9 secondaire", "categorie_id":category["id_categorie"],
        "premier_conditionnement":{"code":"P9B", "libelle":"Boîte secondaire"},
    })
    assert second_product.status_code == 201, second_product.text
    gen = db(c); session = next(gen)
    try:
        session.get(ProduitModel, UUID(second_product.json()["id_produit"])).regime_tva_code = "P9_TVA"
        session.commit()
    finally: gen.close()
    pack2 = second_product.json()["conditionnements"][0]["id_conditionnement"]
    assert c.post(product_root + "/tarification/references", json={
        "conditionnement_id":pack2, "montant_ht":"5000", "devise":"XAF", "debut":"2020-01-01",
    }).status_code == 201
    # The user receives promotion administration on both authorized sites.
    gen = db(c); session = next(gen)
    try:
        role = RoleModel( id_role=uuid4(), organisation_id=a["org"], code="CATALOGUE_P9", nom="Catalogue et promotions P9", type_role="PERSONNALISE", actif=True)
        session.add(role); session.flush()
        for code in PROMO_PERMISSIONS:
            session.add(RolePermissionModel(role_id=role.id_role, permission_id=permission_id(code)))
        first_assignment = session.scalar(select(AffectationSiteModel).where(AffectationSiteModel.utilisateur_id == a["user"], AffectationSiteModel.site_id == a["site"]))
        session.add(AffectationRoleModel(affectation_site_id=first_assignment.id_affectation_site, role_id=role.id_role, organisation_id=a["org"], role_scope=role.scope_id))
        session.commit()
    finally: gen.close()
    add_second_site_right(c, a)
    return {"category":category, "product":product, "pack":pack_id,
            "product2":second_product.json(), "pack2":pack2, "tariff":tariff.json()}


def payload(a, setup, *, code="P9-TEST", active=False, rate="10"):
    return {
        "code":code, "nom":"Promotion test P9", "taux":rate, "debut":DAY.isoformat(), "fin":"2026-11-30",
        "active":active, "sites_ids":[str(a["site"]), str(a["other"])],
        "lignes":[{"produit_id":setup["product"]["id_produit"], "conditionnement_id":setup["pack"]},
                  {"produit_id":setup["product2"]["id_produit"], "conditionnement_id":setup["pack2"]}],
    }


def test_p9_permissions_and_no_implicit_access(raw_client, account):
    c, a = raw_client, account
    assert c.get(promo_root(a)).status_code == 401
    assert login(c, a).status_code == 200
    assert c.get(promo_root(a)).status_code == 403


def test_p9_product_search_filters_accents_and_organization_scope(raw_client, account):
    c, a = raw_client, account
    assert login(c, a).status_code == 200
    foreign_org = uuid4()
    foreign_category = uuid4()
    foreign_product = uuid4()
    gen = db(c); session = next(gen)
    try:
        session.add(OrganisationModel(id_organisation=foreign_org, nom_commercial="Organisation privée P9",
                                      raison_sociale="Organisation privée P9 SARL", actif=True))
        session.flush()
        session.add(CategorieProduitModel(id_categorie=foreign_category, organisation_id=foreign_org,
                                          code="PRIVE", nom="Catalogue privé", promotion_autorisee=True, actif=True))
        session.flush()
        session.add(ProduitModel(id_produit=foreign_product, organisation_id=foreign_org,
                                 categorie_id=foreign_category, nom="Produit confidentiel interorganisation",
                                 actif=True))
        session.commit()
    finally:
        gen.close()
    foreign_response = c.get(f"/api/promotions/organisations/{foreign_org}/produits", params={"q": "Préparation"})
    assert foreign_response.status_code == 403
    assert "items" not in foreign_response.json()
    assert "Produit confidentiel interorganisation" not in foreign_response.text
    denied = c.get(promo_root(a) + "/produits", params={"q": "Préparation"})
    assert denied.status_code == 403
    assert "items" not in denied.json()

    setup = p9_setup(c, a)
    gen = db(c); session = next(gen)
    try:
        product = session.get(ProduitModel, UUID(setup["product"]["id_produit"]))
        product.nom = "Préparation pharmaceutique"
        session.commit()
    finally:
        gen.close()

    path = promo_root(a) + "/produits"
    all_products = c.get(path, params={"q": ""})
    assert all_products.status_code == 200, all_products.text
    assert any(item["id_produit"] == setup["product"]["id_produit"] for item in all_products.json()["items"])

    matching = c.get(path, params={"q": "Préparation"})
    assert matching.status_code == 200, matching.text
    assert [item["id_produit"] for item in matching.json()["items"]] == [setup["product"]["id_produit"]]

    accent_match = c.get(path, params={"q": "pharmaceutique"})
    assert accent_match.status_code == 200, accent_match.text
    assert [item["id_produit"] for item in accent_match.json()["items"]] == [setup["product"]["id_produit"]]

    no_match = c.get(path, params={"q": "aucun-produit-correspondant"})
    assert no_match.status_code == 200, no_match.text
    assert no_match.json()["items"] == []


def test_p9_rates_and_period_domain():
    assert money(Decimal("9000.005")) == Decimal("9000.01")
    assert periods_overlap(DAY, DAY, DAY, None)
    assert promotion_rate("100.0000") == Decimal("100.0000")
    for invalid in ("0", "100.0001", "NaN", "Infinity", "0.00001"):
        with pytest.raises((ValueError, ArithmeticError)):
            promotion_rate(invalid)
    with pytest.raises(ValueError, match="fin"):
        Promotion(organisation_id=uuid4(), code="P", nom="P", debut=DAY, fin=date(2026, 1, 1), taux=10)


def test_p9_crud_scope_dates_preview_conflict_history_and_tariff_isolation(raw_client, account):
    c, a = raw_client, account
    setup = p9_setup(c, a)
    path = promo_root(a)
    before = c.get(root(a) + f'/prix/{setup["pack"]}', params={"jour":DAY.isoformat()})
    assert before.status_code == 200, before.text
    assert Decimal(before.json()["montant_ht"]) == Decimal("10000")
    no_promotion = c.post(path + "/previsualisation", json={
        "produit_id":setup["product"]["id_produit"], "conditionnement_id":setup["pack"], "quantite":1, "jour":DAY.isoformat(),
    })
    assert no_promotion.status_code == 200, no_promotion.text
    assert no_promotion.json()["promotion_applicable"] is False
    assert Decimal(no_promotion.json()["prix_net_ht"]) == Decimal("10000.00")

    created = c.post(path, json=payload(a, setup))
    assert created.status_code == 201, created.text
    promo = created.json()
    assert promo["version"] == 1 and len(promo["sites"]) == 2 and len(promo["lignes"]) == 2
    initial_history = promo["versions"][0]
    expected_hash = sha256(json.dumps(initial_history["snapshot"], sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")).hexdigest()
    assert initial_history["version"] == 1
    assert initial_history["snapshot_hash"] == expected_hash
    assert len(initial_history["evenements"]) == 1
    initial_event = initial_history["evenements"][0]
    assert initial_event["type"] == "BROUILLON" and initial_event["effective_le"] is None
    assert initial_event["donnees"] == {"snapshot_hash": expected_hash, "version": 1}
    gen = db(c); session = next(gen)
    try:
        persisted_event = session.scalar(select(PromotionEventModel).where(
            PromotionEventModel.organisation_id == a["org"],
            PromotionEventModel.promotion_id == UUID(promo["id_promotion"]),
            PromotionEventModel.type_evenement == "BROUILLON"))
        assert persisted_event is not None
        assert persisted_event.version_id == UUID(initial_history["id"])
    finally:
        gen.close()
    assert c.get(path + "?q=P9-TEST&statut=inactive").json()["total"] == 1
    assert c.get(path + f'/{promo["id_promotion"]}').json()["versions"][0]["snapshot"]["version"] == 1

    preview = c.post(path + "/previsualisation", json={
        "promotion_id":promo["id_promotion"], "produit_id":setup["product"]["id_produit"],
        "conditionnement_id":setup["pack"], "quantite":1, "jour":DAY.isoformat(),
    })
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert result["promotion_applicable"] is True
    assert result["promotion"]["id_promotion"] == promo["id_promotion"] and result["promotion"]["version"] == 1
    assert Decimal(result["prix_unitaire_catalogue_ht"]) == Decimal("10000")
    assert Decimal(result["montant_reduction_ht"]) == Decimal("1000.00")
    assert Decimal(result["prix_net_ht"]) == Decimal("9000.00")
    assert Decimal(result["montant_tva"]) == Decimal("900.00")
    assert Decimal(result["montant_ttc"]) == Decimal("9900.00")
    assert c.get(root(a) + f'/prix/{setup["pack"]}', params={"jour":DAY.isoformat()}).json()["montant_ht"] == "10000.00"

    no_policy = c.post(path + f'/{promo["id_promotion"]}/versions/1/valider', json={
        "debut_local":(datetime.now(timezone.utc)+timedelta(hours=2)).replace(tzinfo=None).isoformat(timespec="minutes"),
        "fin_local":None,"zone_reference":"UTC","cle_idempotence":str(uuid4()),
    })
    assert no_policy.status_code == 422
    policy = c.put(path + "/plafond", json={"plafond_taux":"20","cle_idempotence":str(uuid4())})
    assert policy.status_code == 200 and policy.json()["configure"]
    start_local=(datetime.now(timezone.utc)+timedelta(hours=2)).replace(tzinfo=None).isoformat(timespec="minutes")
    approval={"debut_local":start_local,"fin_local":None,"zone_reference":"UTC","cle_idempotence":str(uuid4())}
    scheduled=c.post(path + f'/{promo["id_promotion"]}/versions/1/valider',json=approval)
    assert scheduled.status_code==200,scheduled.text
    assert scheduled.json()["statut"]=="PROGRAMMEE"
    # A repeated command is idempotent and a different transition key cannot revalidate.
    assert c.post(path + f'/{promo["id_promotion"]}/versions/1/valider',json=approval).status_code==200
    update={**payload(a,setup,rate="10"),"description":"Libellé d’aide","version":1}
    edited=c.put(path+f'/{promo["id_promotion"]}',json=update)
    assert edited.status_code==200,edited.text
    assert edited.json()["version"]==1 and edited.json()["versions"][0]["statut"]=="PROGRAMMEE"
    assert any(event["type"]=="CHANGEMENT_EDITORIAL" for event in edited.json()["versions"][0]["evenements"])
    forbidden_status=c.put(path+f'/{promo["id_promotion"]}',json={**update,"active":True,"version":1})
    assert forbidden_status.status_code==422

    # A lower ceiling grandfathers the scheduled version and reports it.
    lower=c.put(path+"/plafond",json={"plafond_taux":"5","cle_idempotence":str(uuid4())})
    assert lower.status_code==200
    overages=c.get(path+"/plafond/depassements")
    assert overages.status_code==200 and overages.json()["items"][0]["version"]==1

    conflict = c.post(path, json=payload(a, setup, code="P9-CONFLICT", rate="5"))
    assert conflict.status_code == 201
    conflict_approval={**approval,"cle_idempotence":str(uuid4())}
    blocked=c.post(path+f'/{conflict.json()["id_promotion"]}/versions/1/valider',json=conflict_approval)
    assert blocked.status_code==422 and "chevauche" in blocked.json()["detail"].lower()
    cancel_key=str(uuid4());cancel_body={"motif":"Planification annulée","cle_idempotence":cancel_key}
    cancelled=c.post(path+f'/{promo["id_promotion"]}/versions/1/annuler',json=cancel_body)
    assert cancelled.status_code==200 and cancelled.json()["statut"]=="ANNULEE"
    assert c.post(path+f'/{promo["id_promotion"]}/versions/1/annuler',json=cancel_body).status_code==200
    stoppable=c.post(path,json=payload(a,setup,code="P9-STOP",rate="5"))
    assert stoppable.status_code==201,stoppable.text
    started=c.post(path+f'/{stoppable.json()["id_promotion"]}/versions/1/valider',json={
        "debut_local":None,"fin_local":None,"zone_reference":"UTC","effet_immediat":True,"cle_idempotence":str(uuid4())})
    assert started.status_code==200,started.text
    stop_key=str(uuid4());stop_body={"motif":"Arrêt de contrôle","cle_idempotence":stop_key}
    stopped=c.post(path+f'/{stoppable.json()["id_promotion"]}/versions/1/arreter',json=stop_body)
    assert stopped.status_code==200 and stopped.json()["statut"]=="ARRETEE"
    resume_key=str(uuid4());resume_body={"motif":"Nouvelle programmation approuvée","cle_idempotence":resume_key}
    resumed=c.post(path+f'/{stoppable.json()["id_promotion"]}/versions/1/reprendre',json=resume_body)
    assert resumed.status_code==200 and resumed.json()["version"]==2 and resumed.json()["statut"]=="BROUILLON"
    assert c.post(path+f'/{stoppable.json()["id_promotion"]}/versions/1/reprendre',json=resume_body).json()==resumed.json()
    history=c.get(path+f'/{stoppable.json()["id_promotion"]}').json()["versions"]
    assert [row["statut"] for row in history]==["BROUILLON","ARRETEE"]
    # An explicitly selected product-level forbidden override blocks configuration.
    gen = db(c); session = next(gen)
    try:
        session.get(ProduitModel, UUID(setup["product"]["id_produit"])).promotion_autorisee = False
        session.commit()
    finally: gen.close()
    forbidden = c.post(path, json=payload(a, setup, code="P9-FORBIDDEN"))
    assert forbidden.status_code == 422
    gen = db(c); session = next(gen)
    try:
        row = session.scalar(select(PromotionVersionModel).where(PromotionVersionModel.promotion_id == UUID(promo["id_promotion"]), PromotionVersionModel.version == 1))
        if session.bind.dialect.name == "postgresql":
            with pytest.raises(DBAPIError):
                row.snapshot = {"changed":True}; session.commit()
            session.rollback()
        else:
            assert session.bind.dialect.name == "sqlite"
    finally: gen.close()
    cross_org = c.post(path, json={**payload(a, setup, code="P9-OUTSIDE"), "lignes":[{"produit_id":str(uuid4()),"conditionnement_id":str(uuid4())}]})
    assert cross_org.status_code == 422


def test_p9_promotion_creation_rolls_back_if_initial_audit_fails(raw_client, account, monkeypatch):
    from neosys_pharma.application.promotions_service import PromotionsService

    c, a = raw_client, account
    setup = p9_setup(c, a)
    values = payload(a, setup, code="P9-ATOMIC-ROLLBACK")
    values["sites_ids"] = [UUID(str(site_id)) for site_id in values["sites_ids"]]
    values["lignes"] = [{**line,
                         "produit_id": UUID(str(line["produit_id"])),
                         "conditionnement_id": UUID(str(line["conditionnement_id"]))}
                        for line in values["lignes"]]
    values["debut"] = date.fromisoformat(values["debut"])
    values["fin"] = date.fromisoformat(values["fin"])
    captured = {}

    append_event = PromotionsService._append_draft_event

    def flush_event_then_fail(service, promotion, version, author, **kwargs):
        captured["promotion_id"] = promotion.id_promotion
        captured["version_id"] = version.id
        append_event(service, promotion, version, author, **kwargs)
        service.session.flush()
        raise RuntimeError("synthetic initial audit failure")

    monkeypatch.setattr(PromotionsService, "_append_draft_event", flush_event_then_fail)
    gen = db(c)
    session = next(gen)
    try:
        with pytest.raises(RuntimeError, match="synthetic initial audit failure"):
            PromotionsService(session).creer(a["org"], a["user"], values)
        assert session.scalar(select(func.count()).select_from(PromotionModel).where(
            PromotionModel.organisation_id == a["org"],
            PromotionModel.id_promotion == captured["promotion_id"])) == 0
        assert session.scalar(select(func.count()).select_from(PromotionVersionModel).where(
            PromotionVersionModel.organisation_id == a["org"],
            PromotionVersionModel.id == captured["version_id"])) == 0
        assert session.scalar(select(func.count()).select_from(PromotionEventModel).where(
            PromotionEventModel.organisation_id == a["org"],
            PromotionEventModel.promotion_id == captured["promotion_id"])) == 0
    finally:
        gen.close()


def test_p9_postgres_schema_and_history_trigger(raw_client):
    # raw_client's P9 PostgreSQL preflight proves this fixture is the dedicated migrated DB.
    from test_database_fixture import validate_p9_target
    import os
    database_url = os.getenv("P9_TEST_DATABASE_URL")
    if not database_url:
        if os.getenv("NEOSYS_SQLITE_JOB") == "1":
            pytest.skip("PostgreSQL-only trigger contract; executed by the PostgreSQL CI job.")
        raise RuntimeError("P9_TEST_DATABASE_URL is required outside the explicitly marked SQLite job.")
    validate_p9_target(database_url, os.environ)
    assert "p9_promotions" in Base.metadata.tables
    assert "p9_promotion_versions" in Base.metadata.tables
    gen = db(raw_client); session = next(gen)
    try:
        trigger_count = session.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'p9_promotion_versions_immutable' AND NOT tgisinternal")).scalar_one()
        function_count = session.execute(text("SELECT count(*) FROM pg_proc WHERE proname = 'p9_promotion_versions_immutable'")).scalar_one()
        assert trigger_count == 1 and function_count == 1
    finally:
        gen.close()


def test_p9_reference_zone_refuses_ambiguous_and_nonexistent_local_times():
    from neosys_pharma.application.promotion_lifecycle_service import _local_to_utc
    assert _local_to_utc("2026-01-15T12:30", "Africa/Libreville", "Début").isoformat()=="2026-01-15T11:30:00+00:00"
    with pytest.raises(ValueError,match="inexistante"):
        _local_to_utc("2026-03-29T02:30", "Europe/Paris", "Début")
    with pytest.raises(ValueError,match="ambiguë"):
        _local_to_utc("2026-10-25T02:30", "Europe/Paris", "Début")


def test_p9_concurrent_overlapping_validations_have_one_winner(raw_client,account):
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    c,a=raw_client,account
    setup=p9_setup(c,a);path=promo_root(a)
    assert c.put(path+"/plafond",json={"plafond_taux":"20","cle_idempotence":str(uuid4())}).status_code==200
    first=c.post(path,json=payload(a,setup,code="P9-RACE-A"));second=c.post(path,json=payload(a,setup,code="P9-RACE-B"))
    assert first.status_code==second.status_code==201
    engine=getattr(c,"_p4p5_native_engine",None);publish=getattr(c,"_p4p5_commit_fixture_state",None)
    if engine is None or engine.dialect.name!="postgresql" or publish is None:
        pytest.skip("La concurrence des validations exige deux connexions PostgreSQL natives jetables.")
    publish()
    start=(datetime.now(timezone.utc)+timedelta(minutes=2)).replace(tzinfo=None).isoformat(timespec="minutes")
    barrier=Barrier(2)
    def validate(ident):
        with Session(engine) as session:
            backend=session.scalar(text("SELECT pg_backend_pid()"));barrier.wait(timeout=10)
            try:
                result=PromotionLifecycleService(session).valider(a["org"],a["user"],UUID(ident),1,{
                    "debut_local":start,"fin_local":None,"zone_reference":"UTC","effet_immediat":False,
                    "cle_idempotence":uuid4(),
                })
                return ("OK",result["promotion_id"],backend)
            except (ValueError,RuntimeError) as exc:
                return ("REFUSEE",str(exc),backend)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(validate,[first.json()["id_promotion"],second.json()["id_promotion"]]))
    assert len({row[2] for row in outcomes})==2
    print(f"PG_P9_VALIDATION_BACKENDS: {outcomes[0][2]} {outcomes[1][2]}",flush=True)
    assert sorted(row[0] for row in outcomes)==["OK","REFUSEE"]
