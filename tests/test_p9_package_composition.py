from datetime import date, datetime
from uuid import UUID, uuid4
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from test_authentification import account, db, login
from test_p1_vertical import raw_client
from test_catalogue import grant, root
from test_p9_promotions import p9_setup
from neosys_pharma.infrastructure.catalogue_models import ProduitModel
from neosys_pharma.infrastructure.package_models import PackageCompositionVersionModel
from neosys_pharma.infrastructure.stock_models import MouvementStockModel

PERMISSION="paquetage.composition.gerer"

def package_root(a):return f'/api/paquetages/organisations/{a["org"]}'

def composition(product, component, *, start="2026-11-05", quantity=2):
    return {"produit_id":product["id_produit"],"debut":start,"fin":None,"lignes":[{"produit_id":component["id_produit"],"conditionnement_id":component["conditionnements"][0]["id_conditionnement"],"quantite":quantity}]}

def setup(c,a):
    data=p9_setup(c,a)
    from neosys_pharma.domain.organisation.permissions_systeme import permission_id
    from neosys_pharma.infrastructure.securite_models import RoleModel,RolePermissionModel
    gen=db(c);session=next(gen)
    try:
        role=session.scalar(select(RoleModel).where(RoleModel.organisation_id==a["org"],RoleModel.code=="CATALOGUE"))
        session.add(RolePermissionModel(role_id=role.id_role,permission_id=permission_id(PERMISSION)));session.commit()
    finally:gen.close()
    assert login(c,a).status_code==200
    return data

def test_package_composition_versions_cycles_scope_and_no_p3_or_p2_price_change(raw_client,account):
    c,a=raw_client,account;data=setup(c,a);path=package_root(a);products=root(a)
    price_before=c.get(products+f'/prix/{data["pack"]}',params={"jour":"2026-11-05"})
    assert price_before.status_code==200
    third=c.post(products+"/produits",json={"nom":"Produit P9 troisième","categorie_id":data["category"]["id_categorie"],"premier_conditionnement":{"code":"P9C","libelle":"Unité troisième"}})
    assert third.status_code==201,third.text
    before_movements=None
    gen=db(c);session=next(gen)
    try:before_movements=session.scalar(select(func.count()).select_from(MouvementStockModel).where(MouvementStockModel.organisation_id==a["org"]))
    finally:gen.close()
    payload=composition(data["product"],data["product2"])
    payload["lignes"].append({"produit_id":third.json()["id_produit"],"conditionnement_id":third.json()["conditionnements"][0]["id_conditionnement"],"quantite":1})
    created=c.post(path,json=payload);assert created.status_code==201,created.text
    item=created.json();assert item["est_paquetage"] and item["versions"][0]["statut"]=="PREPARATION"
    assert len(item["versions"][0]["lignes"])==2 and item["versions"][0]["lignes"][0]["quantite"]==2
    # Empty activation, self inclusion, zero quantity and duplicate component are rejected.
    empty_product=c.post(products+"/produits",json={"nom":"Paquetage vide","categorie_id":data["category"]["id_categorie"],"premier_conditionnement":{"code":"EMPTY","libelle":"Unité"}}).json()
    empty=c.post(path,json={**composition(empty_product,data["product2"]),"lignes":[]})
    assert empty.status_code==201
    assert c.post(path+f'/{empty.json()["id"]}/activer',json={}).status_code==422
    self_line={"produit_id":empty_product["id_produit"],"conditionnement_id":empty_product["conditionnements"][0]["id_conditionnement"],"quantite":1}
    assert c.post(path+f'/{empty.json()["id"]}/versions',json={"debut":"2026-11-05","fin":None,"lignes":[self_line]}).status_code==422
    assert c.post(path,json={**composition(data["product2"],data["product"]),"lignes":[{**self_line,"produit_id":data["product"]["id_produit"],"conditionnement_id":data["pack"],"quantite":0}]}).status_code==422
    assert c.post(path,json={**composition(data["product2"],data["product"]),"lignes":[{**self_line,"produit_id":data["product"]["id_produit"],"conditionnement_id":data["pack"]},{**self_line,"produit_id":data["product"]["id_produit"],"conditionnement_id":data["pack"]}]}).status_code==422
    unknown=c.post(path,json={**composition(data["product2"],data["product"]),"lignes":[{"produit_id":str(uuid4()),"conditionnement_id":str(uuid4()),"quantite":1}]})
    assert unknown.status_code==404
    invalid_period=c.post(path,json={**composition(data["product2"],data["product"]),"debut":"2026-12-02","fin":"2026-12-01"})
    assert invalid_period.status_code==422
    first=c.post(path+f'/{item["id"]}/activer',json={});assert first.status_code==200,first.text
    # Append a new preparation; the activated snapshot stays intact.
    edited=c.post(path+f'/{item["id"]}/versions',json={"debut":"2026-12-01","fin":None,"lignes":[{**self_line,"produit_id":data["product2"]["id_produit"],"conditionnement_id":data["pack2"],"quantite":3}]})
    assert edited.status_code==200,edited.text
    assert [v["statut"] for v in edited.json()["versions"]]==["PREPARATION","ACTIVE"]
    assert edited.json()["versions"][1]["lignes"][0]["quantite"]==2
    assert len(c.get(path).json())==2
    # A second composition that points back to the first is a cycle.
    cycle=c.post(path,json=composition(data["product2"],data["product"]))
    assert cycle.status_code==422 and "circulaire" in cycle.json()["detail"].lower()
    # Organization scoping hides the object from foreign paths; foreign components are rejected.
    headers={"X-Site-ID":str(a["other"])}
    assert c.get(path,headers=headers).status_code==403
    assert c.get(path+"/produits").status_code==200
    assert c.get(products+f'/prix/{data["pack"]}',params={"jour":"2026-11-05"}).json()["montant_ht"]==price_before.json()["montant_ht"]
    gen=db(c);session=next(gen)
    try:
        pkg=session.get(ProduitModel,UUID(data["product"]["id_produit"]));assert pkg.est_paquetage is True
        historic=session.scalar(select(PackageCompositionVersionModel).where(PackageCompositionVersionModel.composition_id==UUID(item["id"]),PackageCompositionVersionModel.numero_version==1))
        assert historic.empreinte==item["versions"][0]["empreinte"]
        if session.bind.dialect.name == "postgresql":
            with pytest.raises(DBAPIError):
                session.query(PackageCompositionVersionModel).filter_by(id_version=historic.id_version).update({"empreinte":"0"*64})
            session.rollback()
        else:
            assert session.bind.dialect.name == "sqlite"
        # P9 composition tables are isolated from P3 movement tables.
        assert session.scalar(select(func.count()).select_from(PackageCompositionVersionModel))>=3
        assert session.scalar(select(func.count()).select_from(MouvementStockModel).where(MouvementStockModel.organisation_id==a["org"]))==before_movements
    finally:gen.close()

def test_package_permission_is_required(raw_client,account):
    c,a=raw_client,account;p9_setup(c,a);assert login(c,a).status_code==200
    assert c.get(package_root(a)).status_code==403



def test_activation_journal_states_actor_replacement_and_append_only(raw_client, account):
    from datetime import datetime
    from neosys_pharma.infrastructure.package_models import PackageCompositionActivationEventModel

    c, a = raw_client, account
    data = setup(c, a)
    path = package_root(a)
    initial = c.post(path, json=composition(data["product"], data["product2"]))
    assert initial.status_code == 201, initial.text
    item = initial.json()
    assert item["versions"][0]["statut"] == "PREPARATION"
    assert item["versions"][0]["activation"] is None

    first = c.post(path + f'/{item["id"]}/activer', json={})
    assert first.status_code == 200, first.text
    v1 = first.json()["versions"][0]
    assert v1["statut"] == "ACTIVE"
    assert v1["activation"]["auteur"] == "alice"
    assert datetime.fromisoformat(v1["activation"]["activee_le"]).utcoffset().total_seconds() == 0
    assert v1["activation"]["version_remplacee"] is None
    first_hash = v1["empreinte"]

    v2_response = c.post(path + f'/{item["id"]}/versions', json={
        "debut": "2026-12-01", "fin": None,
        "lignes": [{"produit_id": data["product2"]["id_produit"],
                    "conditionnement_id": data["pack2"], "quantite": 3}],
    })
    assert v2_response.status_code == 200, v2_response.text
    prepared = v2_response.json()["versions"]
    assert [(v["numero"], v["statut"]) for v in prepared] == [(2, "PREPARATION"), (1, "ACTIVE")]
    assert prepared[1]["empreinte"] == first_hash

    second = c.post(path + f'/{item["id"]}/activer', json={})
    assert second.status_code == 200, second.text
    latest, replaced = second.json()["versions"]
    assert (latest["numero"], latest["statut"]) == (2, "ACTIVE")
    assert latest["activation"]["auteur"] == "alice"
    assert latest["activation"]["version_remplacee"] == 1
    assert (replaced["numero"], replaced["statut"]) == (1, "REMPLACEE")
    assert replaced["activation"]["auteur"] == "alice"
    assert replaced["remplacement"]["remplacee_par"] == 2
    assert replaced["empreinte"] == first_hash

    gen = db(c)
    session = next(gen)
    try:
        events_before = session.scalar(select(func.count()).select_from(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == UUID(item["id"]),
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        ))
        assert events_before == 2
        with pytest.raises(DBAPIError):
            session.query(PackageCompositionActivationEventModel).filter_by(
                composition_id=UUID(item["id"]), type_evenement="ACTIVATION"
            ).update({"activee_le": datetime.now()})
        session.rollback()
        event_row = session.scalar(select(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == UUID(item["id"]),
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        ))
        with pytest.raises(DBAPIError):
            session.delete(event_row)
            session.flush()
        session.rollback()
        assert session.scalar(select(func.count()).select_from(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == UUID(item["id"]),
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        )) == 2
    finally:
        gen.close()

    repeated = c.post(path + f'/{item["id"]}/activer', json={})
    assert repeated.status_code == 200, repeated.text
    repeated_versions = repeated.json()["versions"]
    assert repeated_versions[0]["statut"] == "ACTIVE"
    assert repeated_versions[0]["activation"]["auteur"] == "alice"
    assert repeated_versions[1]["statut"] == "REMPLACEE"
    gen = db(c)
    session = next(gen)
    try:
        assert session.scalar(select(func.count()).select_from(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == UUID(item["id"]),
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        )) == 2
    finally:
        gen.close()


def test_cutover_marks_older_unlogged_versions_unknown(raw_client, account):
    from datetime import datetime, timezone
    from neosys_pharma.infrastructure.package_models import (
        PackageCompositionActivationEventModel, PackageCompositionModel,
    )

    c, a = raw_client, account
    data = setup(c, a)
    path = package_root(a)
    created = c.post(path, json=composition(data["product"], data["product2"]))
    assert created.status_code == 201, created.text
    item = created.json()
    second = c.post(path + f'/{item["id"]}/versions', json={
        "debut": "2026-12-01", "fin": None,
        "lignes": [{"produit_id": data["product2"]["id_produit"],
                    "conditionnement_id": data["pack2"], "quantite": 3}],
    })
    assert second.status_code == 200, second.text
    before = second.json()["versions"]
    gen = db(c)
    session = next(gen)
    try:
        composition_row = session.get(PackageCompositionModel, UUID(item["id"]))
        composition_row.version_active = 2
        session.add(PackageCompositionActivationEventModel(
            id_evenement=uuid4(), organisation_id=a["org"], composition_id=UUID(item["id"]),
            version_id=UUID(before[0]["id_version"]) if "id_version" in before[0] else session.scalar(select(PackageCompositionVersionModel.id_version).where(
                PackageCompositionVersionModel.composition_id == UUID(item["id"]),
                PackageCompositionVersionModel.numero_version == 2,
            )),
            version_remplacee_id=None, auteur_id=None, type_evenement="BASELINE",
            activee_le=None, enregistre_le=datetime.now(timezone.utc),
        ))
        session.commit()
    finally:
        gen.close()

    detail = c.get(path + f'/{item["id"]}').json()
    v2, v1 = detail["versions"]
    assert (v2["statut"], v2["activation_historique_inconnue"]) == ("ACTIVE", True)
    assert v2["activation"] is None
    assert v1["statut"] == "HISTORIQUE_INCONNU"
    assert v1["activation"] is None and v1["activation_historique_inconnue"]


def test_failed_activation_rolls_back_pointer_and_event(raw_client, account):
    from neosys_pharma.application.package_composition_service import PackageCompositionService
    from neosys_pharma.infrastructure.package_models import (
        PackageCompositionActivationEventModel, PackageCompositionModel,
    )
    from sqlalchemy.exc import IntegrityError

    c, a = raw_client, account
    data = setup(c, a)
    path = package_root(a)
    created = c.post(path, json=composition(data["product"], data["product2"]))
    assert created.status_code == 201, created.text
    composition_id = UUID(created.json()["id"])
    gen = db(c)
    session = next(gen)
    try:
        service = PackageCompositionService(session)
        with pytest.raises(IntegrityError):
            service.activer(a["org"], composition_id, uuid4())
        assert session.get(PackageCompositionModel, composition_id).version_active is None
        assert session.scalar(select(func.count()).select_from(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == composition_id,
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        )) == 0
    finally:
        gen.close()


def test_concurrent_activation_is_serialized_and_idempotent(raw_client, account):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from neosys_pharma.application.package_composition_service import PackageCompositionService
    from neosys_pharma.infrastructure.package_models import PackageCompositionActivationEventModel

    c, a = raw_client, account
    engine = getattr(c, "_p4p5_native_engine", None)
    commit_fixture_state = getattr(c, "_p4p5_commit_fixture_state", None)
    if engine is None or engine.dialect.name != "postgresql" or commit_fixture_state is None:
        pytest.skip("L’activation concurrente exige deux connexions PostgreSQL natives de la campagne jetable.")

    data = setup(c, a)
    created = c.post(package_root(a), json=composition(data["product"], data["product2"]))
    assert created.status_code == 201, created.text
    composition_id = UUID(created.json()["id"])
    # Publish only this disposable campaign's setup rows to independent workers.
    commit_fixture_state()
    barrier = Barrier(2)

    def activate():
        with Session(engine) as worker:
            backend_pid = worker.scalar(text("SELECT pg_backend_pid()"))
            barrier.wait(timeout=10)
            result = PackageCompositionService(worker).activer(a["org"], composition_id, a["user"])
            return result, backend_pid

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: activate(), range(2)))

    results = [result for result, _ in outcomes]
    backend_pids = [pid for _, pid in outcomes]
    assert len(set(backend_pids)) == 2, "Workers must use independent PostgreSQL backend connections."
    print(f"PG_P9_ACTIVATION_BACKENDS: {backend_pids[0]} {backend_pids[1]}", flush=True)
    assert results[0]["id"] == results[1]["id"] == str(composition_id)
    assert results[0]["versions"][0]["statut"] == results[1]["versions"][0]["statut"] == "ACTIVE"
    assert results[0]["versions"][0]["activation"] == results[1]["versions"][0]["activation"]

    verify = db(c)
    session = next(verify)
    try:
        assert session.scalar(select(func.count()).select_from(PackageCompositionActivationEventModel).where(
            PackageCompositionActivationEventModel.composition_id == composition_id,
            PackageCompositionActivationEventModel.type_evenement == "ACTIVATION",
        )) == 1
    finally:
        verify.close()
