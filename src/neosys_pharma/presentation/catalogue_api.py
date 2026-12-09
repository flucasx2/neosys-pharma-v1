from neosys_pharma.domain.catalogue import NatureMedicament, PrincipeActif, ClasseTherapeutique, GroupeSubstitution, ModeDelivrance, CompositionProduit, ClassificationProduit, SubstitutionProduit
from dataclasses import asdict
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from neosys_pharma.application.catalogue_service import CatalogueService
from neosys_pharma.application.catalogue_qualification import CatalogueQualificationService, IncompleteQualification
from neosys_pharma.application.controle_acces import ControleAcces
from neosys_pharma.domain.catalogue import CategorieProduit, FormePharmaceutique, Laboratoire, Produit, Conditionnement, ReferenceProduit, TypeReference, OperationAdmissibilite
from neosys_pharma.infrastructure.catalogue_repository import SqlAlchemyCatalogueRepository
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.monnaie_models import DeviseModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel, ProduitFournisseurModel, TarifFournisseurModel
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import utilisateur_courant, jour_courant


def catalogue_access(request: Request, organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    permission = {'GET': 'catalogue.consulter', 'POST': 'catalogue.gerer', 'PUT': 'catalogue.gerer'}.get(request.method)
    if request.method == 'POST' and request.url.path.endswith('/qualification/valider'):
        permission = 'catalogue.qualifier'
    try:
        if not permission:
            raise PermissionError('Action Catalogue non autorisée.')
        site = UUID(request.headers.get('X-Site-ID', ''))
        controle = ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant())
        controle.organisation(permission, organisation_id, site)
        location = request.headers.get('X-Emplacement-ID')
        if location:
            controle.verifier(permission, site, UUID(location))
    except (ValueError, PermissionError) as exc:
        raise HTTPException(403, str(exc) or 'Site courant autorisé requis.') from exc


router = APIRouter(prefix='/api/catalogue/organisations/{organisation_id}', tags=['Catalogue'], dependencies=[Depends(catalogue_access)])


@router.get('/devises')
def devises_catalogue(session: Session = Depends(get_db_session)):
    """Read-only monetary metadata needed to format P2 values by currency."""
    return [
        {"code": row.code, "code_numerique": row.code_numerique,
         "nom": row.nom, "unites_mineures": row.unites_mineures,
         "active": row.active}
        for row in session.scalars(select(DeviseModel).order_by(DeviseModel.code))
    ]


@router.get('/fournisseurs-actifs')
def fournisseurs_actifs_catalogue(organisation_id: UUID, session: Session = Depends(get_db_session)):
    """Expose only existing active supplier identities for explicit P2 association."""
    return [
        {"id_fournisseur": row.id_fournisseur, "code": row.code, "nom": row.nom}
        for row in session.scalars(
            select(FournisseurModel)
            .where(FournisseurModel.organisation_id == organisation_id, FournisseurModel.actif.is_(True))
            .order_by(FournisseurModel.nom, FournisseurModel.code)
        )
    ]


@router.get('/conditionnements/{identifiant}/historique-fournisseur')
def historique_fournisseur_conditionnement(
    organisation_id: UUID, identifiant: UUID, session: Session = Depends(get_db_session),
):
    """Expose existing P6 offers; never infer P7/P8 purchase history."""
    catalogue = CatalogueService(SqlAlchemyCatalogueRepository(session))
    pack = executer(lambda: catalogue.obtenir(Conditionnement, identifiant, organisation_id))
    offers = list(session.scalars(
        select(ProduitFournisseurModel).where(
            ProduitFournisseurModel.organisation_id == organisation_id,
            ProduitFournisseurModel.conditionnement_id == pack.id_conditionnement,
        ).order_by(ProduitFournisseurModel.date_debut.desc(), ProduitFournisseurModel.id_offre)
    ))
    result = []
    for offer in offers:
        supplier = session.scalar(select(FournisseurModel).where(
            FournisseurModel.id_fournisseur == offer.fournisseur_id,
            FournisseurModel.organisation_id == organisation_id,
        ))
        if supplier is None:
            continue
        tariffs = session.scalars(select(TarifFournisseurModel).where(
            TarifFournisseurModel.organisation_id == organisation_id,
            TarifFournisseurModel.offre_id == offer.id_offre,
        ).order_by(TarifFournisseurModel.version.desc())).all()
        result.append({
            "id_offre": offer.id_offre,
            "fournisseur": {"id_fournisseur": supplier.id_fournisseur,
                            "code": supplier.code, "nom": supplier.nom,
                            "actif": supplier.actif},
            "reference_fournisseur": offer.reference_fournisseur,
            "date_debut": offer.date_debut,
            "date_fin": offer.date_fin,
            "actif": offer.actif,
            "tarifs": [{"version": tariff.version,
                        "date_debut": tariff.date_debut,
                        "date_fin": tariff.date_fin,
                        "montant": tariff.montant,
                        "devise": tariff.devise} for tariff in tariffs],
        })
    return {
        "conditionnement_id": pack.id_conditionnement,
        "offres": result,
        "historique_achats": {
            "statut": "DIFFERE_P7_P8",
            "message": "Les commandes, réceptions et factures ne sont pas disponibles dans les sources P7/P8 de cette qualification; aucun achat n’est inféré.",
        },
    }


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class NommeInput(Input):
    code: str = Field(min_length=1, max_length=80)
    nom: str = Field(min_length=1, max_length=200)
    actif: bool = True


class CategorieInput(NommeInput):
    gestion_lot: bool = False
    gestion_peremption: bool = False
    fefo: bool = False
    promotion_autorisee: bool = False
    parent_id: UUID | None = None


class ConditionnementInput(Input):
    code: str = Field(min_length=1, max_length=80)
    libelle: str = Field(min_length=1, max_length=200)
    actif: bool = True


class ProduitInput(Input):
    nom: str = Field(min_length=1, max_length=200)
    categorie_id: UUID
    forme_id: UUID | None = None
    laboratoire_id: UUID | None = None
    nature_id: UUID | None = None
    mode_delivrance_id: UUID | None = None
    regime_tva_code: str | None = Field(default=None, max_length=80)
    gestion_lot: bool | None = None
    gestion_peremption: bool | None = None
    fefo: bool | None = None
    promotion_autorisee: bool | None = None
    description: str | None = Field(default=None, max_length=2000)
    caracteristiques_techniques: str | None = Field(default=None, max_length=2000)
    actif: bool = True


class ProduitCreation(ProduitInput):
    premier_conditionnement: ConditionnementInput


class ReferenceInput(Input):
    type_reference: TypeReference
    valeur: str = Field(min_length=1, max_length=200)
    actif: bool = True


def service(session: Session = Depends(get_db_session)):
    return CatalogueService(SqlAlchemyCatalogueRepository(session))


def executer(action):
    try:
        return action()
    except IncompleteQualification as exc:
        raise HTTPException(422, detail=exc.detail) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(409, 'Code ou référence déjà utilisé dans ce périmètre.') from exc


def sauver(s, classe, data, org, identifiant=None, id_field=None, acteur_id=None):
    def action():
        attrs = data.model_dump()
        if identifiant:
            s.obtenir(classe, identifiant, org)
            attrs[id_field] = identifiant
        item = classe(organisation_id=org, **attrs)
        return asdict(s.enregistrer(item, acteur_id=acteur_id))
    return executer(action)


@router.get('/categories')
def categories(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(CategorieProduit, organisation_id)]


@router.post('/categories', status_code=201)
def creer_categorie(organisation_id: UUID, data: CategorieInput, s=Depends(service)):
    return sauver(s, CategorieProduit, data, organisation_id)


@router.put('/categories/{identifiant}')
def modifier_categorie(organisation_id: UUID, identifiant: UUID, data: CategorieInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, CategorieProduit, data, organisation_id, identifiant, 'id_categorie', user.id_utilisateur)


@router.get('/formes')
def formes(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(FormePharmaceutique, organisation_id)]


@router.post('/formes', status_code=201)
def creer_forme(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, FormePharmaceutique, data, organisation_id)


@router.put('/formes/{identifiant}')
def modifier_forme(organisation_id: UUID, identifiant: UUID, data: NommeInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, FormePharmaceutique, data, organisation_id, identifiant, 'id_forme', user.id_utilisateur)


@router.get('/laboratoires')
def laboratoires(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(Laboratoire, organisation_id)]


@router.post('/laboratoires', status_code=201)
def creer_laboratoire(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, Laboratoire, data, organisation_id)


@router.put('/laboratoires/{identifiant}')
def modifier_laboratoire(organisation_id: UUID, identifiant: UUID, data: NommeInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, Laboratoire, data, organisation_id, identifiant, 'id_laboratoire', user.id_utilisateur)


@router.get('/produits')
def produits(organisation_id: UUID, q: str = Query(default='', max_length=200), etat_qualification: str | None = Query(default=None), page: int = Query(default=1, ge=1, le=1_000_000), page_size: int = Query(default=25, ge=1, le=100), s=Depends(service)):
    qualification = CatalogueQualificationService(s.repo.session)
    produit_ids = None
    if etat_qualification:
        if etat_qualification not in {'A_QUALIFIER', 'PRET_A_VALIDER', 'QUALIFIE', 'A_REQUALIFIER'}:
            raise HTTPException(422, 'État de qualification invalide.')
        from neosys_pharma.infrastructure.catalogue_models import ProduitModel
        identifiers = s.repo.session.scalars(select(ProduitModel.id_produit).where(ProduitModel.organisation_id == organisation_id)).all()
        produit_ids = [ident for ident in identifiers if qualification.product_status(ident, organisation_id)['etat'] == etat_qualification]
        if not produit_ids:
            return {'items': [], 'total': 0, 'page': page, 'page_size': page_size}
    result = s.repo.rechercher_produits(organisation_id, q, page, page_size, produit_ids=produit_ids)
    for item in result['items']:
        item['etat_qualification'] = qualification.product_status(item['id_produit'], organisation_id)['etat']
    return result


@router.get('/produits/{identifiant}')
def produit(organisation_id: UUID, identifiant: UUID, s=Depends(service)):
    def action():
        result = s.detail_produit(identifiant, organisation_id)
        result['qualification'] = CatalogueQualificationService(s.repo.session).detail(identifiant, organisation_id)
        return result
    return executer(action)


class ApplicabiliteInput(Input):
    applicable: bool
    motif: str | None = Field(default=None, max_length=500)


class QualificationValidationInput(Input):
    empreinte: str = Field(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')
    applicabilite: dict[str, ApplicabiliteInput] = Field(default_factory=dict)


@router.get('/produits/{identifiant}/qualification')
def qualification_produit(organisation_id: UUID, identifiant: UUID, s=Depends(service)):
    return executer(lambda: CatalogueQualificationService(s.repo.session).detail(identifiant, organisation_id))


@router.get('/produits/{identifiant}/qualification/historique')
def historique_qualification_produit(organisation_id: UUID, identifiant: UUID, s=Depends(service)):
    return executer(lambda: CatalogueQualificationService(s.repo.session).historique(
        identifiant, organisation_id,
    ))


@router.post('/produits/{identifiant}/qualification/valider')
def valider_qualification_produit(organisation_id: UUID, identifiant: UUID, data: QualificationValidationInput,
                                   user=Depends(utilisateur_courant), s=Depends(get_db_session)):
    service_qualification = CatalogueQualificationService(s)
    decisions = {key: value.model_dump() for key, value in data.applicabilite.items()}
    try:
        result = service_qualification.valider_produit(
            identifiant, organisation_id, user.id_utilisateur, data.empreinte, decisions,
        )
        s.commit()
        return result
    except IncompleteQualification as exc:
        s.rollback()
        raise HTTPException(422, detail=exc.detail) from exc
    except LookupError as exc:
        s.rollback()
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        s.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Conflit concurrent pendant la qualification.") from exc


@router.post('/conditionnements/{identifiant}/qualification/valider')
def valider_qualification_conditionnement(organisation_id: UUID, identifiant: UUID, data: QualificationValidationInput,
                                          user=Depends(utilisateur_courant), s=Depends(get_db_session)):
    service_qualification = CatalogueQualificationService(s)
    try:
        result = service_qualification.valider_conditionnement(
            identifiant, organisation_id, user.id_utilisateur, data.empreinte,
        )
        s.commit()
        return result
    except IncompleteQualification as exc:
        s.rollback()
        raise HTTPException(422, detail=exc.detail) from exc
    except LookupError as exc:
        s.rollback()
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        s.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Conflit concurrent pendant la qualification.") from exc


@router.get('/conditionnements/{identifiant}/admissibilite')
def admissibilite_conditionnement(
        organisation_id: UUID, identifiant: UUID,
        operation: OperationAdmissibilite = Query(default=OperationAdmissibilite.EXPLOITATION_COMMERCIALE_NORMALE),
        s=Depends(service)):
    def action():
        qualification = CatalogueQualificationService(s.repo.session)
        pack = qualification._pack(identifiant, organisation_id)
        return qualification.admissibility(pack.produit_id, identifiant, organisation_id, operation)
    return executer(action)


@router.post('/produits', status_code=201)
def creer_produit(organisation_id: UUID, data: ProduitCreation, s=Depends(service)):
    def action():
        item = Produit(organisation_id=organisation_id, **data.model_dump(exclude={'premier_conditionnement'}))
        packaging = Conditionnement(organisation_id=organisation_id, produit_id=item.id_produit, **data.premier_conditionnement.model_dump())
        s.enregistrer(item, nouveau=True, premier_conditionnement=packaging)
        return s.detail_produit(item.id_produit, organisation_id)
    return executer(action)


@router.put('/produits/{identifiant}')
def modifier_produit(organisation_id: UUID, identifiant: UUID, data: ProduitInput, user=Depends(utilisateur_courant), s=Depends(service)):
    sauver(s, Produit, data, organisation_id, identifiant, 'id_produit', user.id_utilisateur)
    return s.detail_produit(identifiant, organisation_id)


@router.post('/produits/{identifiant}/conditionnements', status_code=201)
def creer_conditionnement(organisation_id: UUID, identifiant: UUID, data: ConditionnementInput, s=Depends(service)):
    return executer(lambda: asdict(s.enregistrer(Conditionnement(organisation_id=organisation_id, produit_id=identifiant, **data.model_dump()))))


@router.put('/conditionnements/{identifiant}')
def modifier_conditionnement(organisation_id: UUID, identifiant: UUID, data: ConditionnementInput, user=Depends(utilisateur_courant), s=Depends(service)):
    def action():
        old = s.obtenir(Conditionnement, identifiant, organisation_id)
        item = Conditionnement(organisation_id=organisation_id, produit_id=old.produit_id, id_conditionnement=identifiant, **data.model_dump())
        return asdict(s.enregistrer(item, acteur_id=user.id_utilisateur))
    return executer(action)


@router.post('/conditionnements/{identifiant}/references', status_code=201)
def creer_reference(organisation_id: UUID, identifiant: UUID, data: ReferenceInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return executer(lambda: asdict(s.enregistrer(ReferenceProduit(organisation_id=organisation_id, conditionnement_id=identifiant, **data.model_dump()), acteur_id=user.id_utilisateur)))


@router.put('/references/{identifiant}')
def modifier_reference(organisation_id: UUID, identifiant: UUID, data: ReferenceInput, user=Depends(utilisateur_courant), s=Depends(service)):
    def action():
        old = s.obtenir(ReferenceProduit, identifiant, organisation_id)
        item = ReferenceProduit(organisation_id=organisation_id, conditionnement_id=old.conditionnement_id, id_reference=identifiant, **data.model_dump())
        return asdict(s.enregistrer(item, acteur_id=user.id_utilisateur))
    return executer(action)


@router.get('/natures')
def lister_natures(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(NatureMedicament, organisation_id)]


@router.post('/natures', status_code=201)
def creer_natures(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, NatureMedicament, data, organisation_id)


@router.put('/natures/{identifiant}')
def modifier_natures(organisation_id: UUID, identifiant: UUID, data: NommeInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, NatureMedicament, data, organisation_id, identifiant, 'id_nature', user.id_utilisateur)


@router.get('/principes')
def lister_principes(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(PrincipeActif, organisation_id)]


@router.post('/principes', status_code=201)
def creer_principes(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, PrincipeActif, data, organisation_id)


@router.put('/principes/{identifiant}')
def modifier_principes(organisation_id: UUID, identifiant: UUID, data: NommeInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, PrincipeActif, data, organisation_id, identifiant, 'id_principe', user.id_utilisateur)


@router.get('/classes')
def lister_classes(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(ClasseTherapeutique, organisation_id)]


@router.post('/classes', status_code=201)
def creer_classes(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, ClasseTherapeutique, data, organisation_id)


@router.put('/classes/{identifiant}')
def modifier_classes(organisation_id: UUID, identifiant: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, ClasseTherapeutique, data, organisation_id, identifiant, 'id_classe')


@router.get('/groupes')
def lister_groupes(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(GroupeSubstitution, organisation_id)]


@router.post('/groupes', status_code=201)
def creer_groupes(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, GroupeSubstitution, data, organisation_id)


@router.put('/groupes/{identifiant}')
def modifier_groupes(organisation_id: UUID, identifiant: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, GroupeSubstitution, data, organisation_id, identifiant, 'id_groupe')


@router.get('/modes')
def lister_modes(organisation_id: UUID, s=Depends(service)):
    return [asdict(x) for x in s.repo.lister(ModeDelivrance, organisation_id)]


@router.post('/modes', status_code=201)
def creer_modes(organisation_id: UUID, data: NommeInput, s=Depends(service)):
    return sauver(s, ModeDelivrance, data, organisation_id)


@router.put('/modes/{identifiant}')
def modifier_modes(organisation_id: UUID, identifiant: UUID, data: NommeInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return sauver(s, ModeDelivrance, data, organisation_id, identifiant, 'id_mode', user.id_utilisateur)


class CompositionProduitInput(Input):
    principe_id: UUID
    actif: bool = True
    dosage: str | None = Field(default=None, min_length=1, max_length=200)


@router.post('/produits/{identifiant}/compositions', status_code=201)
def creer_composition(organisation_id: UUID, identifiant: UUID, data: CompositionProduitInput, user=Depends(utilisateur_courant), s=Depends(service)):
    return executer(lambda: asdict(s.enregistrer(CompositionProduit(organisation_id=organisation_id, produit_id=identifiant, **data.model_dump()), acteur_id=user.id_utilisateur)))


@router.put('/compositions/{identifiant}')
def modifier_composition(organisation_id: UUID, identifiant: UUID, data: CompositionProduitInput, user=Depends(utilisateur_courant), s=Depends(service)):
    def action():
        old = s.obtenir(CompositionProduit, identifiant, organisation_id)
        return asdict(s.enregistrer(CompositionProduit(organisation_id=organisation_id, produit_id=old.produit_id, id_composition=identifiant, **data.model_dump()), acteur_id=user.id_utilisateur))
    return executer(action)


class ClassificationProduitInput(Input):
    classe_id: UUID
    actif: bool = True


@router.post('/produits/{identifiant}/classifications', status_code=201)
def creer_classification(organisation_id: UUID, identifiant: UUID, data: ClassificationProduitInput, s=Depends(service)):
    return executer(lambda: asdict(s.enregistrer(ClassificationProduit(organisation_id=organisation_id, produit_id=identifiant, **data.model_dump()))))


@router.put('/classifications/{identifiant}')
def modifier_classification(organisation_id: UUID, identifiant: UUID, data: ClassificationProduitInput, s=Depends(service)):
    def action():
        old = s.obtenir(ClassificationProduit, identifiant, organisation_id)
        return asdict(s.enregistrer(ClassificationProduit(organisation_id=organisation_id, produit_id=old.produit_id, id_classification=identifiant, **data.model_dump())))
    return executer(action)


class SubstitutionProduitInput(Input):
    groupe_id: UUID
    actif: bool = True


@router.post('/produits/{identifiant}/substitutions', status_code=201)
def creer_substitution(organisation_id: UUID, identifiant: UUID, data: SubstitutionProduitInput, s=Depends(service)):
    return executer(lambda: asdict(s.enregistrer(SubstitutionProduit(organisation_id=organisation_id, produit_id=identifiant, **data.model_dump()))))


@router.put('/substitutions/{identifiant}')
def modifier_substitution(organisation_id: UUID, identifiant: UUID, data: SubstitutionProduitInput, s=Depends(service)):
    def action():
        old = s.obtenir(SubstitutionProduit, identifiant, organisation_id)
        return asdict(s.enregistrer(SubstitutionProduit(organisation_id=organisation_id, produit_id=old.produit_id, id_substitution=identifiant, **data.model_dump())))
    return executer(action)
