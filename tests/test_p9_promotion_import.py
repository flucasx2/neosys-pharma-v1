import base64
import csv
from io import BytesIO, StringIO
from uuid import UUID, uuid4

from openpyxl import Workbook
import pytest
from sqlalchemy import func, select, text

from test_authentification import account, db, login
from test_p1_vertical import raw_client
from test_p9_promotions import p9_setup, promo_root, payload
from neosys_pharma.domain.organisation.permissions_systeme import permission_id
from neosys_pharma.infrastructure.catalogue_models import ProduitModel, ReferenceProduitModel
from neosys_pharma.infrastructure.database import Base
from neosys_pharma.infrastructure.promotion_models import (
    ImportPromotionLineModel, ImportPromotionModel, PromotionModel, PromotionVersionModel,
)
from neosys_pharma.infrastructure.securite_models import RolePermissionModel
from neosys_pharma.infrastructure.securite_models import RoleModel

HEADERS = ["code_promotion", "nom_promotion", "type_reference", "reference_produit",
           "code_conditionnement", "date_debut", "date_fin", "taux_reduction"]
IMPORT_PERMISSION = "promotion.importer"


def prepare(c, a):
    setup = p9_setup(c, a)
    gen = db(c); session = next(gen)
    try:
        role = session.scalar(select(RoleModel).where(
            RoleModel.organisation_id == a["org"], RoleModel.code == "CATALOGUE"))
        session.add(RolePermissionModel(role_id=role.id_role, permission_id=permission_id(IMPORT_PERMISSION)))
        session.commit()
    finally:
        gen.close()
    assert login(c, a).status_code == 200
    pack_id = UUID(setup["pack"])
    gen = db(c); session = next(gen)
    try:
        session.add(ReferenceProduitModel(id_reference=uuid4(), organisation_id=a["org"],
            conditionnement_id=pack_id, type_reference="CIP7", valeur="0001234", actif=True))
        session.add(ReferenceProduitModel(id_reference=uuid4(), organisation_id=a["org"],
            conditionnement_id=UUID(setup["pack2"]), type_reference="CIP7", valeur="0005678", actif=True))
        session.commit()
    finally:
        gen.close()
    return setup


def csv_content(rows):
    output = StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(HEADERS)
    writer.writerows(rows)
    return base64.b64encode(("\ufeff" + output.getvalue()).encode("utf-8")).decode("ascii")


def xlsx_content(rows):
    workbook = Workbook(); sheet = workbook.active; sheet.title = "Promotions"
    sheet.append(HEADERS)
    for row in rows: sheet.append(row)
    output = BytesIO(); workbook.save(output); workbook.close()
    return base64.b64encode(output.getvalue()).decode("ascii")


def line(*, code="ETE-2027", name="Offre été", reference="0001234", ref_type="CIP7",
         pack="B20", start="2027-06-01", end="2027-06-30", rate="10"):
    return [code, name, ref_type, reference, pack, start, end, rate]


def request_body(a, encoded, *, filename="promotions.csv", format="CSV", sites=None, sheet=None):
    return {"nom_fichier":filename, "format":format, "contenu_base64":encoded,
            "feuille":sheet, "sites_ids":sites or [str(a["site"])]}


def preview(c, a, body):
    response = c.post(promo_root(a) + "/imports/previsualiser", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def counts(c, *, model, org):
    gen = db(c); session = next(gen)
    try: return session.scalar(select(func.count()).select_from(model).where(model.organisation_id == org))
    finally: gen.close()


def test_csv_import_preview_is_read_only_and_confirm_is_traceable(raw_client, account):
    c, a = raw_client, account; setup = prepare(c, a)
    before_promotions = counts(c, model=PromotionModel, org=a["org"])
    before_batches = counts(c, model=ImportPromotionModel, org=a["org"])
    body = request_body(a, csv_content([line()]))
    result = preview(c, a, body)
    assert result["confirmation_possible"] is True
    assert result["compteurs"] == {"VALIDEE":1, "REJETEE":0, "AMBIGUE":0}
    assert result["lignes"][0]["reference_produit"] == "0001234"
    assert result["lignes"][0]["designation"] == setup["product"]["nom"]
    assert counts(c, model=PromotionModel, org=a["org"]) == before_promotions
    assert counts(c, model=ImportPromotionModel, org=a["org"]) == before_batches
    response = c.post(promo_root(a) + "/imports/confirmer", json=body | {
        "empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["total"] == 1 and saved["promotions_creees"] == 1
    assert counts(c, model=PromotionModel, org=a["org"]) == before_promotions + 1
    gen = db(c); session = next(gen)
    try:
        batch = session.scalar(select(ImportPromotionModel).where(ImportPromotionModel.empreinte_fichier == result["empreinte"]))
        promotion = session.scalar(select(PromotionModel).where(PromotionModel.code == "ETE-2027"))
        detail = session.scalar(select(ImportPromotionLineModel).where(ImportPromotionLineModel.import_id == batch.id_import))
        assert batch.nom_fichier == "promotions.csv" and batch.auteur_id == a["user"]
        assert batch.total_lignes == 1 and batch.compteurs["VALIDEE"] == 1
        assert not promotion.active and promotion.version == 1
        assert detail.statut == "VALIDEE" and detail.promotion_id == promotion.id_promotion
        assert session.scalar(select(func.count()).select_from(PromotionVersionModel).where(PromotionVersionModel.promotion_id == promotion.id_promotion)) == 1
        report = c.get(promo_root(a) + f"/imports/{batch.id_import}")
        assert report.status_code == 200 and report.json()["lignes"][0]["reference_produit"] == "0001234"
    finally:
        gen.close()


def test_xlsx_import_and_template_exports(raw_client, account):
    c, a = raw_client, account; prepare(c, a)
    body = request_body(a, xlsx_content([line(code="EXCEL-27")]), filename="promotions.xlsx", format="XLSX")
    result = preview(c, a, body)
    assert result["confirmation_possible"] and result["lignes"][0]["statut"] == "VALIDEE"
    response = c.post(promo_root(a) + "/imports/confirmer", json=body | {"empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert response.status_code == 200 and response.json()["compteurs"]["VALIDEE"] == 1
    csv_template = c.get(promo_root(a) + "/imports/modele?format=CSV")
    excel_template = c.get(promo_root(a) + "/imports/modele?format=XLSX")
    assert csv_template.status_code == excel_template.status_code == 200
    assert "code_promotion" in csv_template.content.decode("utf-8-sig")
    from openpyxl import load_workbook
    workbook = load_workbook(BytesIO(excel_template.content), read_only=True)
    assert tuple(cell.value for cell in next(workbook.active.iter_rows())) == tuple(HEADERS)
    workbook.close()


@pytest.mark.parametrize(("rows", "expected_status", "reason"), [
    ([line(reference="ABSENT")], "REJETEE", "Produit inconnu"),
    ([line(start="2027-07-01", end="2027-06-01")], "REJETEE", "fin"),
    ([line(rate="101")], "REJETEE", "taux"),
    ([line(rate="NaN")], "REJETEE", "taux"),
    ([line(), line()], "REJETEE", "répété"),
    ([line(name="Offre A"), line(name="Offre B", reference="0005678", pack="P9B")], "AMBIGUE", "plusieurs noms"),
])
def test_invalid_rows_block_the_whole_import(raw_client, account, rows, expected_status, reason):
    c, a = raw_client, account; prepare(c, a)
    before_promotions = counts(c, model=PromotionModel, org=a["org"])
    body = request_body(a, csv_content(rows))
    result = preview(c, a, body)
    assert not result["confirmation_possible"]
    assert any(row["statut"] == expected_status and reason.lower() in (row["motif"] or "").lower() for row in result["lignes"])
    confirm = c.post(promo_root(a) + "/imports/confirmer", json=body | {
        "empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert confirm.status_code == 422
    assert counts(c, model=PromotionModel, org=a["org"]) == before_promotions
    assert counts(c, model=ImportPromotionModel, org=a["org"]) == 0


def test_product_forbidden_and_active_overlap_are_rejected(raw_client, account):
    c, a = raw_client, account; setup = prepare(c, a)
    gen = db(c); session = next(gen)
    try:
        product = session.get(ProduitModel, UUID(setup["product"]["id_produit"]))
        product.promotion_autorisee = False; session.commit()
    finally: gen.close()
    denied = preview(c, a, request_body(a, csv_content([line(code="FORBIDDEN")])))
    assert denied["lignes"][0]["statut"] == "REJETEE" and "n’autorise pas" in denied["lignes"][0]["motif"]
    gen = db(c); session = next(gen)
    try:
        session.get(ProduitModel, UUID(setup["product"]["id_produit"])).promotion_autorisee = True
        session.commit()
    finally: gen.close()
    existing = c.post(promo_root(a), json=payload(a, setup, code="ACTIVE"))
    assert existing.status_code == 201, existing.text
    assert c.put(promo_root(a) + "/plafond", json={
        "plafond_taux": "20", "cle_idempotence": str(uuid4()),
    }).status_code == 200
    approved = c.post(promo_root(a) + f'/{existing.json()["id_promotion"]}/versions/1/valider', json={
        "debut_local": None, "fin_local": None, "zone_reference": "UTC",
        "effet_immediat": True, "cle_idempotence": str(uuid4()),
    })
    assert approved.status_code == 200, approved.text
    overlapping = preview(c, a, request_body(a, csv_content([line(code="OVERLAP", start="2026-11-05", end="2027-06-10")])))
    assert overlapping["lignes"][0]["statut"] == "REJETEE"
    assert "promotion active ACTIVE" in overlapping["lignes"][0]["motif"]


def test_import_respects_configured_organization_ceiling(raw_client, account):
    c, a = raw_client, account
    prepare(c, a)
    ceiling = c.put(promo_root(a) + "/plafond", json={
        "plafond_taux": "5", "cle_idempotence": str(uuid4()),
    })
    assert ceiling.status_code == 200, ceiling.text
    body = request_body(a, csv_content([line(code="OVER-CEILING", rate="10")]))
    result = preview(c, a, body)
    assert not result["confirmation_possible"]
    assert result["lignes"][0]["statut"] == "REJETEE"
    assert "plafond promotionnel courant" in result["lignes"][0]["motif"]
    before = counts(c, model=PromotionModel, org=a["org"])
    rejected = c.post(promo_root(a) + "/imports/confirmer", json=body | {
        "empreinte_attendue": result["empreinte_confirmation"], "confirmer": True,
    })
    assert rejected.status_code == 422
    assert counts(c, model=PromotionModel, org=a["org"]) == before


def test_reimport_confirmation_hash_and_false_confirmation_are_refused(raw_client, account):
    c, a = raw_client, account; prepare(c, a)
    body = request_body(a, csv_content([line(code="IDEMPOTENT")]))
    result = preview(c, a, body)
    not_confirmed = c.post(promo_root(a) + "/imports/confirmer", json=body | {
        "empreinte_attendue":result["empreinte_confirmation"], "confirmer":False})
    assert not_confirmed.status_code == 422
    done = c.post(promo_root(a) + "/imports/confirmer", json=body | {"empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert done.status_code == 200
    repeated = preview(c, a, body)
    assert not repeated["confirmation_possible"] and "déjà été importé" in repeated["lignes"][0]["motif"]
    second = c.post(promo_root(a) + "/imports/confirmer", json=body | {"empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert second.status_code == 422
    changed = request_body(a, csv_content([line(code="IDEMPOTENT", rate="20")]))
    stale = c.post(promo_root(a) + "/imports/confirmer", json=changed | {"empreinte_attendue":result["empreinte_confirmation"], "confirmer":True})
    assert stale.status_code == 409
    assert counts(c, model=PromotionModel, org=a["org"]) == 1 and counts(c, model=ImportPromotionModel, org=a["org"]) == 1


def test_interorganisation_site_and_permission_guards(raw_client, account):
    c, a = raw_client, account; prepare(c, a)
    body = request_body(a, csv_content([line()]))
    other_site = c.post(promo_root(a) + "/imports/previsualiser", json=body | {"sites_ids":[str(a["other"])]})
    assert other_site.status_code == 403
    other_org = c.post(f'/api/promotions/organisations/{uuid4()}/imports/previsualiser', json=body)
    assert other_org.status_code == 403
    gen = db(c); session = next(gen)
    try:
        org_roles = select(RoleModel.id_role).where(RoleModel.organisation_id == a["org"])
        session.execute(RolePermissionModel.__table__.delete().where(
            RolePermissionModel.role_id.in_(org_roles),
            RolePermissionModel.permission_id == permission_id(IMPORT_PERMISSION)))
        session.commit()
    finally: gen.close()
    no_permission = c.post(promo_root(a) + "/imports/previsualiser", json=body)
    assert no_permission.status_code == 403


def test_import_postgres_migration_constraints_and_catalogue_integrity(raw_client):
    from test_database_fixture import validate_p9_target
    import os
    database_url = os.getenv("P9_TEST_DATABASE_URL")
    if not database_url:
        if os.getenv("NEOSYS_SQLITE_JOB") == "1":
            pytest.skip("PostgreSQL-only migration contract; executed by the PostgreSQL CI job.")
        raise RuntimeError("P9_TEST_DATABASE_URL is required outside the explicitly marked SQLite job.")
    validate_p9_target(database_url, os.environ)
    assert {"p9_import_promotions", "p9_import_promotion_lines"} <= set(Base.metadata.tables)
    c = raw_client; gen = db(c); session = next(gen)
    try:
        constraints = session.execute(text("""SELECT count(*) FROM pg_constraint
            WHERE conname IN ('uq_p9_import_promotion_file','fk_p9_import_line_promotion_org','fk_p9_import_line_product_org','fk_p9_import_line_pack_product_org')""")).scalar_one()
        assert constraints == 4
    finally: gen.close()

test_import_postgres_migration_constraints_and_catalogue_integrity.__neosys_native_postgres__ = True
