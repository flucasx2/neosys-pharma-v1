"""Plafonds explicites et décisions de remise dans la transaction Vente/P3."""
from datetime import datetime,timezone
from decimal import Decimal
from types import SimpleNamespace
from sqlalchemy import select
from neosys_pharma.domain.remises import calculer,montant_remise
from neosys_pharma.domain.stock import ConflitStock
from neosys_pharma.infrastructure.vente_models import PlafondRemiseModel,DemandeRemiseModel,VenteModel
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.application.controle_acces import ControleAcces
from neosys_pharma.infrastructure.securite_models import RoleModel,UtilisateurModel
from neosys_pharma.application.stock_service import serial

class RemisesService:
    remise_model=DemandeRemiseModel
    permission_remise="vente.remise.autoriser"
    def finance(self,v,exclude=None):
        return calculer(self._finance_lines(v),[x for x in self.stock.lignes(self.remise_model,vente_id=v.id) if x.id!=exclude])

    def _finance_lines(self,v):
        result=[]
        for line in self.lignes(v):
            if not line.actif:continue
            amounts=(getattr(line,"promotion_appliquee",None) or {}).get("montants")
            result.append(SimpleNamespace(
                id=line.id, actif=line.actif, montants=amounts or line.montants,
                instantane_tarif=line.instantane_tarif,
            ))
        return result

    def eligible(self,v,r):
        requests=[x for x in self.stock.lignes(self.remise_model,vente_id=v.id) if x.ligne_id!=r.ligne_id and (r.ligne_id is None or x.ligne_id is not None)]
        finance=calculer(self._finance_lines(v),requests)
        if r.ligne_id:return Decimal(finance['lignes'][str(r.ligne_id)]['ttc_initial'])
        return sum((Decimal(x['ttc_initial'])-Decimal(x['remise_ligne']) for x in finance['lignes'].values()),Decimal(0))

    def plafond_applicable(self,v,approver,r,amount,eligible):
        repo=SqlAlchemySecuriteRepository(self.s);user=repo.utilisateur(approver)
        if not user or user.organisation_id!=self.org:raise PermissionError('Responsable hors organisation.')
        ControleAcces(repo,user,self.stock.jour).verifier('vente.remise.autoriser',v.site_id,v.emplacement_id)
        rights=SecuriteService(repo).droits(approver,v.site_id,self.stock.jour)
        candidates=[]
        checked_amount=amount;checked_base=eligible
        if r.ligne_id is None:
            before=self.finance(v)
            individual=Decimal(before['totaux']['remise_ligne'])
            checked_amount+=individual;checked_base=Decimal(before['totaux']['ttc_initial'])
        for right in rights:
            if not right.autorise('vente.remise.autoriser',v.emplacement_id):continue
            for role in repo.roles_affectation(right.affectation_site_id):
                if not role.actif or not any(p.code=='vente.remise.autoriser' for p in repo.permissions_role(role.id_role)):continue
                cap=self.s.scalar(select(PlafondRemiseModel).where(PlafondRemiseModel.organisation_id==self.org,PlafondRemiseModel.role_id==role.id_role,PlafondRemiseModel.actif.is_(True)))
                if not cap:continue
                if r.type=='POURCENTAGE' and cap.max_pourcentage is None:continue
                if r.type=='MONTANT_XAF' and cap.max_montant_xaf is None:continue
                if cap.max_pourcentage is not None and (Decimal(r.valeur)>cap.max_pourcentage if r.type=='POURCENTAGE' else amount*100>eligible*cap.max_pourcentage):continue
                if cap.max_pourcentage is not None and checked_amount*100>checked_base*cap.max_pourcentage:continue
                if cap.max_montant_xaf is not None and checked_amount>cap.max_montant_xaf:continue
                candidates.append(cap)
        if not candidates:raise ValueError('Aucun plafond applicable configuré ou remise supérieure aux plafonds du responsable.')
        return sorted(candidates,key=lambda x:str(x.id))[0]

    def configurer_plafond(self,data):
        role=self.s.get(RoleModel,data['role_id'])
        if not role or not role.actif or role.organisation_id not in (None,self.org):raise PermissionError('Rôle incompatible avec l’organisation.')
        repo=SqlAlchemySecuriteRepository(self.s)
        if not any(p.code=='vente.remise.autoriser' for p in repo.permissions_role(role.id_role)):raise ValueError('Le rôle doit déjà posséder vente.remise.autoriser ; aucun droit implicite ajouté.')
        cap=self.s.scalar(select(PlafondRemiseModel).where(PlafondRemiseModel.organisation_id==self.org,PlafondRemiseModel.role_id==role.id_role))
        if data.get('revision',0)!=(cap.revision if cap else 0):raise ConflitStock('Plafond modifié : actualiser.')
        values={k:data.get(k) for k in ('max_pourcentage','max_montant_xaf','actif')}
        if cap and all(getattr(cap,k)==value for k,value in values.items()):return serial(cap)
        if not cap:cap=self.stock.ajouter(PlafondRemiseModel,role_id=role.id_role,**values)
        else:
            cap.revision+=1
            for k,value in values.items():setattr(cap,k,value)
        # Only authorizations actually issued under this cap are affected.
        # A pending request has no chosen approver/cap and is checked at decision time.
        for v in self.s.scalars(select(VenteModel).where(VenteModel.organisation_id==self.org,VenteModel.etat.in_(['PREPARATION','EN_ATTENTE','VALIDEE_PREPARATION','TRANSMISE']))):
            self.invalider_plafond(v,cap)
        from neosys_pharma.application.proforma_service import ProformaService
        from neosys_pharma.infrastructure.proforma_models import VersionProformaModel
        service=ProformaService(self.stock,self.site)
        for version in self.s.scalars(select(VersionProformaModel).where(VersionProformaModel.organisation_id==self.org,VersionProformaModel.etat=='BROUILLON')):
            service.invalider_plafond(version,cap)
        return serial(cap)

    def invalider_plafond(self,v,cap):
        requests=self.stock.lignes(self.remise_model,vente_id=v.id)
        affected=[r for r in requests if r.statut=='AUTORISEE' and str((r.autorisation or {}).get('plafond',{}).get('id'))==str(cap.id)]
        if not affected:return
        # Changing an individual discount also changes the base of the global one.
        global_dependent=any(r.ligne_id is not None for r in affected)
        for r in requests:
            if r in affected or r.statut=='DEMANDEE' or (global_dependent and r.statut=='AUTORISEE' and r.ligne_id is None):
                r.statut='INVALIDEE';self.evenement(v,'REMISE_INVALIDEE',demande_id=r.id,plafond_id=cap.id,raison='PLAFOND_MODIFIE')
        previous=v.etat;v.revision+=1
        if v.etat in ('VALIDEE_PREPARATION','TRANSMISE'):v.etat='PREPARATION';v.caisse_id=None
        finance=self.finance(v)
        for line in self.lignes(v):
            if line.actif:line.remise_appliquee={'montants':finance['lignes'][str(line.id)],'demandes':[str(r.id) for r in requests if r.statut=='AUTORISEE' and r.ligne_id in (None,line.id)]}
        # Reservations keep their Vente links and remain cancellable atomically.
        self.evenement(v,'PLAFOND_MODIFIE',plafond=serial(cap),avant=previous,apres=v.etat,reservations_conservees=True)

    def decider_remise(self,v,key,data,approver=None,local=False):
        self.editable(v);self.revision(v,data['revision']);r=self.stock.obtenir(self.remise_model,key)
        if r.vente_id!=v.id:raise PermissionError('Demande d’une autre préparation.')
        if r.statut!='DEMANDEE' or r.revision_vente!=v.revision:raise ConflitStock('Demande obsolète ou déjà décidée.')
        if data['autoriser'] and hasattr(self,'_assert_no_promotion_for_manual_discount'):
            self._assert_no_promotion_for_manual_discount(v,r.ligne_id)
        approver=approver or self.stock.user
        before=self.finance(v);eligible=self.eligible(v,r);amount=montant_remise(r.type,r.valeur,eligible)
        cap=self.plafond_applicable(v,approver,r,amount,eligible) if data['autoriser'] else None
        # A refusal still requires the approver's contextual P1 permission.
        repo=SqlAlchemySecuriteRepository(self.s);user=repo.utilisateur(approver)
        if not user or user.organisation_id!=self.org:raise PermissionError('Responsable hors organisation.')
        ControleAcces(repo,user,self.stock.jour).verifier('vente.remise.autoriser',v.site_id,v.emplacement_id)
        for other in self.stock.lignes(self.remise_model,vente_id=v.id):
            if other.id==r.id:continue
            if data['autoriser'] and (other.statut=='DEMANDEE' or (other.statut=='AUTORISEE' and (other.ligne_id==r.ligne_id or (r.ligne_id is not None and other.ligne_id is None)))):
                other.statut='INVALIDEE';self.evenement(v,'REMISE_INVALIDEE',demande_id=other.id)
        r.statut='AUTORISEE' if data['autoriser'] else 'REFUSEE'
        v.revision+=1
        if not data['autoriser']:
            # A refusal changes workflow revision, not the financial base of the other requests.
            for pending in self.stock.lignes(self.remise_model,vente_id=v.id):
                if pending.statut=='DEMANDEE':pending.revision_vente=v.revision
        r.autorisation={'auteur_id':str(approver),'approbateur_nom':user.nom,'demandeur_id':str(r.auteur_id),'date':datetime.now(timezone.utc).isoformat(),'motif':data['justification'],'local':local,'plafond':serial(cap) if cap else None,'eligible_ttc':str(eligible),'remise_xaf':str(amount),'avant':before,'apres':self.finance(v),'revision':v.revision}
        finance=self.finance(v)
        for line in self.lignes(v):
            if line.actif:line.remise_appliquee={'montants':finance['lignes'][str(line.id)],'demandes':[str(x.id) for x in self.stock.lignes(self.remise_model,vente_id=v.id) if x.statut=='AUTORISEE' and x.ligne_id in (None,line.id)]}
        self.evenement(v,'REMISE_'+r.statut,demande_id=r.id,autorisation=r.autorisation)
        self.s.flush();return serial(r)
