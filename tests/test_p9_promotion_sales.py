from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, func

from test_authentification import account, db
from test_p1_vertical import raw_client
from test_vente import setup as vente_setup, create as vente_create, line as vente_line, act as vente_act, root as vente_root
from neosys_pharma.domain.organisation.permissions_systeme import permission_id
from neosys_pharma.infrastructure.catalogue_models import CategorieProduitModel, ProduitModel
from neosys_pharma.infrastructure.securite_models import RoleModel, RolePermissionModel
from neosys_pharma.infrastructure.vente_models import DemandeRemiseModel


def promotion_root(a):
    return f'/api/promotions/organisations/{a["org"]}'


def grant_promotion_controls(client, a, product_id):
    gen=db(client);session=next(gen)
    try:
        role=session.scalar(select(RoleModel).where(
            RoleModel.organisation_id==a["org"], RoleModel.code=="CATALOGUE"))
        for code in ("promotion.consulter","promotion.gerer","promotion.plafond.gerer"):
            if not session.scalar(select(RolePermissionModel.permission_id).where(
                    RolePermissionModel.role_id==role.id_role,
                    RolePermissionModel.permission_id==permission_id(code))):
                session.add(RolePermissionModel(role_id=role.id_role,permission_id=permission_id(code)))
        product=session.get(ProduitModel,UUID(product_id))
        category=session.get(CategorieProduitModel,product.categorie_id)
        category.promotion_autorisee=True
        session.commit()
    finally:gen.close()


def test_promotion_snapshot_at_p4_confirmation_and_no_manual_cumulative_discount(raw_client, account):
    client,a=raw_client,account
    product_id,pack_id,post_id,_=vente_setup(client,a)
    grant_promotion_controls(client,a,product_id)
    path=promotion_root(a)
    created=client.post(path,json={
        "code":"P9-CAISSE","nom":"Promotion caisse","description":None,
        "taux":"10","debut":date.today().isoformat(),"fin":None,"active":False,
        "sites_ids":[str(a["site"])],
        "lignes":[{"produit_id":str(product_id),"conditionnement_id":str(pack_id)}],
    })
    assert created.status_code==201,created.text
    promotion=created.json()
    ceiling=client.put(path+"/plafond",json={"plafond_taux":"15","cle_idempotence":str(uuid4())})
    assert ceiling.status_code==200,ceiling.text
    approved=client.post(path+f'/{promotion["id_promotion"]}/versions/1/valider',json={
        "debut_local":None,"fin_local":None,"zone_reference":"Africa/Libreville",
        "effet_immediat":True,"cle_idempotence":str(uuid4()),
    })
    assert approved.status_code==200,approved.text
    assert approved.json()["statut"]=="APPLICABLE"

    sale=vente_line(client,a,vente_create(client,a,post_id),product_id,pack_id,3)
    manual=client.post(vente_root(a)+f'/{sale["id"]}/remises',json={
        "cle":str(uuid4()),"revision":sale["revision"],"type":"POURCENTAGE",
        "valeur":"5","justification":"Tentative de cumul",
    })
    assert manual.status_code==409
    assert client.get(vente_root(a)+f'/{sale["id"]}').json()["revision"]==sale["revision"]
    gen=db(client);session=next(gen)
    try:
        assert session.scalar(select(func.count()).select_from(DemandeRemiseModel).where(
            DemandeRemiseModel.vente_id==UUID(sale["id"])))==0
    finally:gen.close()

    confirmed=vente_act(client,a,sale,"valider")
    line=confirmed["lignes"][0]
    applied=line["promotion_appliquee"]
    assert applied["promotion_id"]==promotion["id_promotion"]
    assert applied["version"]==1 and applied["taux"]=="10.0000"
    assert applied["snapshot_hash"]
    assert Decimal(line["montants_appliques"]["ttc_initial"]) < Decimal(line["montants"]["ttc"])
