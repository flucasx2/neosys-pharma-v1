from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from test_authentification import account, db, login
from test_catalogue import root as catalogue_root
from test_p9_promotions import p9_setup
from test_stock import entry, lot, post as stock_post, root as stock_root
from test_p1_vertical import raw_client
from neosys_pharma.domain.organisation.permissions_systeme import permission_id
from neosys_pharma.infrastructure.catalogue_models import CategorieProduitModel, ProduitModel
from neosys_pharma.infrastructure.securite_models import RoleModel, RolePermissionModel
from neosys_pharma.infrastructure.stock_models import (
    LotModel, MouvementStockModel, OperationStockModel, ReservationStockModel,
    StockEmplacementModel,
)


def package_root(account):
    return f'/api/paquetages/organisations/{account["org"]}'


def test_assembly_is_atomic_fefo_and_idempotent(raw_client, account):
    client, a = raw_client, account
    setup = p9_setup(client, a)
    assert login(client, a).status_code == 200
    gen = db(client); session = next(gen)
    try:
        category = session.scalar(select(CategorieProduitModel).where(
            CategorieProduitModel.organisation_id == a["org"],
            CategorieProduitModel.id_categorie == UUID(setup["category"]["id_categorie"]),
        ))
        category.gestion_lot = True; category.gestion_peremption = True; category.fefo = True
        output_product = session.get(ProduitModel, UUID(setup["product"]["id_produit"]))
        # The output itself does not impose expiry; the component policy must do so.
        output_product.gestion_lot = False
        output_product.gestion_peremption = False
        role = session.scalar(select(RoleModel).where(
            RoleModel.organisation_id == a["org"], RoleModel.code == "CATALOGUE_P9"))
        codes = ("paquetage.composition.gerer", "paquetage.assembler", "stock.gerer", "stock.consulter")
        for code in codes:
            if not session.scalar(select(RolePermissionModel.permission_id).where(
                    RolePermissionModel.role_id == role.id_role,
                    RolePermissionModel.permission_id == permission_id(code))):
                session.add(RolePermissionModel(role_id=role.id_role, permission_id=permission_id(code)))
        session.commit()
    finally:
        gen.close()

    components = setup["product2"]
    component_pack = setup["pack2"]
    package = setup["product"]
    output_pack = setup["pack"]
    composition = client.post(package_root(a), json={
        "produit_id": package["id_produit"], "debut": date.today().isoformat(), "fin": None,
        "lignes": [{"produit_id": components["id_produit"], "conditionnement_id": component_pack, "quantite": 3}],
    })
    assert composition.status_code == 201, composition.text
    composition_id = composition.json()["id"]
    activated = client.post(package_root(a) + f'/{composition_id}/activer', json={})
    assert activated.status_code == 200, activated.text

    earliest = lot(client, a, component_pack, "COMP-NEAR", str(date.today() + timedelta(days=10)))
    latest = lot(client, a, component_pack, "COMP-LATE", str(date.today() + timedelta(days=50)))
    entry(client, a, earliest["id"], 4)
    entry(client, a, latest["id"], 8)

    body = {
        "cle": str(uuid4()), "composition_id": composition_id,
        "conditionnement_id": output_pack, "emplacement_id": str(a["location"]),
        "quantite_paquetages": 2, "numero_lot": "FINI-P9-001",
        "peremption": str(date.today() + timedelta(days=10)), "justification": "Assemblage de recette P9",
    }
    path = package_root(a) + "/assemblages"

    # A physically present but undated source lot is not vendable when its
    # component requires expiry. If the remaining dated FEFO stock is short,
    # the attempted assembly must leave no reservation or movement behind.
    gen = db(client); session = next(gen)
    try:
        session.get(LotModel, UUID(earliest["id"])).peremption = None
        session.commit()
    finally:
        gen.close()
    missing_source_expiry = {**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-MISSING-SOURCE-DATE",
                             "quantite_paquetages": 3}
    missing_source = client.post(path, json=missing_source_expiry)
    assert missing_source.status_code == 409, missing_source.text
    gen = db(client); session = next(gen)
    try:
        assert session.scalar(select(func.count()).select_from(MouvementStockModel).where(
            MouvementStockModel.organisation_id == a["org"],
            MouvementStockModel.type == "ASSEMBLAGE_P9")) == 0
        assert session.scalar(select(func.count()).select_from(ReservationStockModel).where(
            ReservationStockModel.organisation_id == a["org"],
            ReservationStockModel.origine == f"Assemblage P9 {missing_source_expiry['cle']}")) == 0
        assert session.scalar(select(func.count()).select_from(OperationStockModel).where(
            OperationStockModel.organisation_id == a["org"],
            OperationStockModel.cle == UUID(missing_source_expiry["cle"]))) == 0
        assert session.scalar(select(func.count()).select_from(LotModel).where(
            LotModel.organisation_id == a["org"],
            LotModel.numero == missing_source_expiry["numero_lot"])) == 0
        session.get(LotModel, UUID(earliest["id"])).peremption = date.today() + timedelta(days=10)
        session.commit()
    finally:
        gen.close()

    # Component expiry policy requires a finished-lot expiry even when the
    # output product itself has no such catalogue policy.
    missing_expiry = {**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-NO-DATE", "peremption": None}
    missing = client.post(path, json=missing_expiry)
    assert missing.status_code == 422, missing.text

    # The earliest source allocation expires at J+10; J+11 must roll back
    # all component reservations/movements and leave no finished lot.
    too_late = {**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-LATE",
                "peremption": str(date.today() + timedelta(days=11))}
    refused = client.post(path, json=too_late)
    assert refused.status_code == 422, refused.text
    refusal_detail = refused.json()["detail"]
    assert "COMP-NEAR" in refusal_detail
    assert (date.today() + timedelta(days=10)).isoformat() in refusal_detail
    gen = db(client); session = next(gen)
    try:
        assert session.scalar(select(func.count()).select_from(MouvementStockModel).where(
            MouvementStockModel.organisation_id == a["org"],
            MouvementStockModel.type == "ASSEMBLAGE_P9")) == 0
        for rejected in (missing_expiry, too_late):
            assert session.scalar(select(func.count()).select_from(LotModel).where(
                LotModel.organisation_id == a["org"],
                LotModel.numero == rejected["numero_lot"])) == 0
            assert session.scalar(select(func.count()).select_from(ReservationStockModel).where(
                ReservationStockModel.organisation_id == a["org"],
                ReservationStockModel.origine == f"Assemblage P9 {rejected['cle']}")) == 0
            assert session.scalar(select(func.count()).select_from(OperationStockModel).where(
                OperationStockModel.organisation_id == a["org"],
                OperationStockModel.cle == UUID(rejected["cle"]))) == 0
        balances = session.scalars(select(StockEmplacementModel).where(
            StockEmplacementModel.organisation_id == a["org"],
            StockEmplacementModel.emplacement_id == a["location"]))
        assert sorted(row.physique for row in balances) == [4, 8]
        assert all(row.reserve == 0 for row in session.scalars(select(StockEmplacementModel).where(
            StockEmplacementModel.organisation_id == a["org"],
            StockEmplacementModel.emplacement_id == a["location"])))
    finally:
        gen.close()

    assembled = client.post(path, json=body)
    assert assembled.status_code == 201, assembled.text
    result = assembled.json()
    assert result["version"] == 1 and result["quantite_paquetages"] == 2
    allocations = result["composants"][0]["allocations"]
    lot_order = [item["lot"] for item in allocations]
    assert lot_order == ["COMP-NEAR", "COMP-LATE"]
    assert [item["quantite"] for item in allocations] == [4, 2]
    assert result["peremption_limite_composants"] == (date.today() + timedelta(days=10)).isoformat()
    assert result["lot_source_limite_peremption"] == {
        "lot_id": earliest["id"], "lot": "COMP-NEAR",
        "peremption": (date.today() + timedelta(days=10)).isoformat(),
        "quantite_allouee": 4,
    }
    assert allocations[0]["lot_id"] == earliest["id"]
    assert allocations[0]["peremption"] == (date.today() + timedelta(days=10)).isoformat()
    assert allocations[1]["lot_id"] == latest["id"]
    assert allocations[1]["peremption"] == (date.today() + timedelta(days=50)).isoformat()

    replay = client.post(path, json=body)
    assert replay.status_code == 201 and replay.json() == result

    earlier_expiry = {**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-EARLY",
                      "quantite_paquetages": 1,
                      "peremption": str(date.today() + timedelta(days=9))}
    accepted_earlier = client.post(path, json=earlier_expiry)
    assert accepted_earlier.status_code == 201, accepted_earlier.text
    assert accepted_earlier.json()["peremption_limite_composants"] == (
        date.today() + timedelta(days=50)
    ).isoformat()
    assert accepted_earlier.json()["composants"][0]["allocations"][0]["lot_id"] == latest["id"]

    changed = client.post(path, json={**body, "quantite_paquetages": 1})
    assert changed.status_code == 409
    insufficient = client.post(path, json={**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-002", "quantite_paquetages": 3})
    assert insufficient.status_code == 409

    gen = db(client); session = next(gen)
    try:
        movements = session.scalars(select(MouvementStockModel).where(
            MouvementStockModel.organisation_id == a["org"],
            MouvementStockModel.type == "ASSEMBLAGE_P9",
        )).all()
        # The first assembly consumes two source lots; the second consumes one.
        assert len(movements) == 5
        assert sum(row.delta_physique for row in movements) == 3 - 9
        package_lot = session.get(LotModel, UUID(result["lot_paquetage_id"]))
        package_balance = session.scalar(select(StockEmplacementModel).where(
            StockEmplacementModel.lot_id == package_lot.id,
            StockEmplacementModel.emplacement_id == a["location"],
        ))
        assert package_balance.physique == 2 and package_balance.reserve == 0
    finally:
        gen.close()


def test_assembly_requires_package_and_stock_permissions(raw_client, account):
    client, a = raw_client, account
    setup = p9_setup(client, a)
    assert login(client, a).status_code == 200
    payload = {"cle": str(uuid4()), "composition_id": str(uuid4()),
        "conditionnement_id": setup["pack"], "emplacement_id": str(a["location"]),
        "quantite_paquetages": 1, "numero_lot": "NO-AUTH", "peremption": None,
        "justification": "Permission test"}
    assert client.post(package_root(a) + "/assemblages", json=payload).status_code == 403


def test_assembly_without_mandatory_component_expiry_keeps_existing_optional_behavior(raw_client, account):
    client, a = raw_client, account
    setup = p9_setup(client, a)
    assert login(client, a).status_code == 200
    gen = db(client); session = next(gen)
    try:
        category = session.get(CategorieProduitModel, UUID(setup["category"]["id_categorie"]))
        category.gestion_lot = True
        category.gestion_peremption = False
        category.fefo = False
        output_product = session.get(ProduitModel, UUID(setup["product"]["id_produit"]))
        output_product.gestion_lot = True
        output_product.gestion_peremption = False
        role = session.scalar(select(RoleModel).where(
            RoleModel.organisation_id == a["org"], RoleModel.code == "CATALOGUE_P9"))
        for code in ("paquetage.composition.gerer", "paquetage.assembler", "stock.gerer", "stock.consulter"):
            if not session.scalar(select(RolePermissionModel.permission_id).where(
                    RolePermissionModel.role_id == role.id_role,
                    RolePermissionModel.permission_id == permission_id(code))):
                session.add(RolePermissionModel(role_id=role.id_role, permission_id=permission_id(code)))
        session.commit()
    finally:
        gen.close()

    composition = client.post(package_root(a), json={
        "produit_id": setup["product"]["id_produit"], "debut": date.today().isoformat(), "fin": None,
        "lignes": [{"produit_id": setup["product2"]["id_produit"],
                    "conditionnement_id": setup["pack2"], "quantite": 1}],
    })
    assert composition.status_code == 201, composition.text
    composition_id = composition.json()["id"]
    assert client.post(package_root(a) + f"/{composition_id}/activer", json={}).status_code == 200
    source = lot(client, a, setup["pack2"], "COMP-NO-EXPIRY", None)
    entry(client, a, source["id"], 1)
    body = {
        "cle": str(uuid4()), "composition_id": composition_id,
        "conditionnement_id": setup["pack"], "emplacement_id": str(a["location"]),
        "quantite_paquetages": 1, "numero_lot": "FINI-P9-NO-EXPIRY",
        "peremption": None, "justification": "Composants sans péremption obligatoire",
    }
    # A stricter output-catalogue policy still rejects an undated finished lot.
    gen = db(client); session = next(gen)
    try:
        session.get(ProduitModel, UUID(setup["product"]["id_produit"])).gestion_peremption = True
        session.commit()
    finally:
        gen.close()
    stricter = {**body, "cle": str(uuid4()), "numero_lot": "FINI-P9-STRICT-EXPIRY"}
    refused = client.post(package_root(a) + "/assemblages", json=stricter)
    assert refused.status_code == 422, refused.text
    gen = db(client); session = next(gen)
    try:
        assert session.scalar(select(func.count()).select_from(MouvementStockModel).where(
            MouvementStockModel.organisation_id == a["org"],
            MouvementStockModel.type == "ASSEMBLAGE_P9")) == 0
        session.get(ProduitModel, UUID(setup["product"]["id_produit"])).gestion_peremption = False
        session.commit()
    finally:
        gen.close()
    response = client.post(package_root(a) + "/assemblages", json=body)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["peremption"] is None
    assert result["peremption_limite_composants"] is None
    allocation = result["composants"][0]["allocations"][0]
    assert allocation["lot_id"] == source["id"] and allocation["peremption"] is None
