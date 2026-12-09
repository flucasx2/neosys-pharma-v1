"""Catalogue système versionné ; jamais créé librement depuis l'interface."""
from uuid import UUID, uuid5

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
P1_PERMISSIONS = (
    ("organisation.consulter", "Consulter l'organisation et sa structure"),
    ("organisation.gerer", "Gérer l'organisation et sa structure"),
    ("utilisateur.consulter", "Consulter les utilisateurs"),
    ("utilisateur.gerer", "Gérer les utilisateurs"),
    ("affectation.gerer", "Gérer les affectations et leurs périmètres"),
    ("role.consulter", "Consulter les rôles et permissions"),
    ("role.gerer", "Gérer les rôles personnalisés"),
    ("monnaie.consulter", "Consulter le référentiel et la configuration monétaire"),
    ("monnaie.configurer", "Configurer le pays et la devise de référence"),
    ("monnaie.taux.consulter", "Consulter les taux de change et leur provenance"),
    ("monnaie.taux.saisir", "Enregistrer un taux bancaire réel avec justification"),
    ("monnaie.convertir", "Créer et consulter les snapshots de conversion"),
    ("monnaie.taux.actualiser", "Actualiser les taux indicatifs depuis le fournisseur configuré"),
)
P3_PERMISSIONS = (
    ("stock.consulter", "Consulter stocks et mouvements"),
    ("stock.gerer", "Enregistrer les entrées, sorties et corrections"),
    ("stock.reserver", "Réserver, libérer et consommer le stock"),
    ("stock.transferer", "Demander, expédier et transférer le stock"),
    ("stock.transfert.valider", "Valider ou annuler une demande de transfert"),
    ("stock.transfert.recevoir", "Recevoir un transfert et traiter ses écarts"),
    ("stock.fefo.deroger", "Déroger à FEFO avec justification"),
    ("stock.inventaire.gerer", "Créer les inventaires et affecter les zones"),
    ("stock.inventaire.compter", "Compter les zones explicitement affectées"),
    ("stock.inventaire.valider", "Consulter les écarts et valider les inventaires"),
    ("stock.cout.corriger", "Corriger les informations de coût d’acquisition avec justification"),
    ("stock.cout.couche.affecter", "Affecter explicitement les mouvements aux couches d’acquisition avec traçabilité"),
)
P4_PERMISSIONS = (
    ("proforma.consulter", "Consulter les proformas autorisées et leurs documents"),
    ("proforma.gerer", "Créer et modifier les brouillons de proforma"),
    ("proforma.emettre", "Émettre une version immuable de proforma"),
    ("proforma.reprendre", "Reprendre une proforma en préparation"),
    ("proforma.parametrer", "Paramétrer la validité des proformas du site"),
    ("vente.remise.parametrer", "Configurer les plafonds de remise des rôles"),
    ("vente.consulter", "Consulter les préparations autorisées"),
    ("vente.preparer", "Créer et modifier les préparations"),
    ("vente.valider", "Valider une préparation sans encaissement"),
    ("vente.transmettre", "Transmettre une préparation à une caisse autorisée"),
    ("vente.annuler", "Annuler une préparation et libérer ses réservations"),
    ("vente.credit", "Préparer le mode crédit sans finalisation financière"),
    ("vente.remise.demander", "Demander une remise de ligne ou globale"),
    ("vente.remise.autoriser", "Décider les demandes de remise dans le périmètre autorisé"),
)
CAISSE_PERMISSIONS = (
    ("caisse.consulter", "Consulter sessions, règlements et reçus autorisés"),
    ("caisse.session.gerer", "Ouvrir et fermer sa session de caisse"),
    ("caisse.encaisser", "Finaliser les ventes et consommer leurs réservations"),
    ("caisse.paiement.confirmer", "Confirmer manuellement un paiement non espèces"),
    ("caisse.parametrer", "Activer les moyens de paiement et tickets d'appel"),
    ("fidelite.consulter", "Identifier un titulaire et consulter son compte fidélité"),
    ("fidelite.gerer", "Créer les comptes, remplacer ou opposer les cartes"),
    ("fidelite.parametrer", "Configurer les barèmes historiques de fidélité"),
    ("fidelite.utiliser", "Utiliser des points avec consentement et règle fiscale validée"),
    ("client.consulter", "Consulter les fiches client et leurs organismes associés"),
    ("client.gerer", "Créer et modifier les fiches client et leurs associations"),
)
P5CONF_PERMISSIONS = (
    ("tiers_payant.organisme.gerer", "Créer et modifier les organismes de prise en charge"),
)
P5A_PERMISSIONS = (
    ("tiers_payant.consulter", "Consulter conventions, adhésions et priorités de prise en charge"),
    ("tiers_payant.convention.gerer", "Créer et versionner les conventions de prise en charge"),
    ("tiers_payant.adhesion.consulter", "Consulter les bénéficiaires et adhésions de prise en charge"),
    ("tiers_payant.adhesion.gerer", "Gérer les bénéficiaires et adhésions de prise en charge"),
    ("tiers_payant.priorites.gerer", "Configurer et versionner les priorités de prise en charge"),
)
PERMISSIONS = P1_PERMISSIONS + P3_PERMISSIONS + P4_PERMISSIONS + CAISSE_PERMISSIONS + (
    ("catalogue.consulter", "Consulter le catalogue"),
    ("catalogue.gerer", "Gérer le catalogue"),
    ("catalogue.qualifier", "Valider et requalifier les produits et conditionnements"),
) + P5A_PERMISSIONS + P5CONF_PERMISSIONS
ROLES = (
    ("OBSERVATEUR", "Observateur", ("organisation.consulter", "utilisateur.consulter", "role.consulter")),
    ("GESTION_ORGANISATION", "Gestion de l'organisation", tuple(code for code, _ in P1_PERMISSIONS)),
)


def permission_id(code: str):
    return uuid5(NAMESPACE, "permission:" + code)


def role_id(code: str):
    return uuid5(NAMESPACE, "role:" + code)

REGULARISATION_PERMISSIONS = (
    ('caisse.cloture.consulter','Consulter les clôtures et états financiers'),
    ('caisse.cloture.x','Produire un état X de caisse'),
    ('caisse.cloture.z','Valider la clôture Z du site'),
    ('caisse.ecart.reconnaitre','Reconnaître et justifier les écarts de caisse'),
    ('caisse.fonds.gerer','Enregistrer les entrées et sorties de fonds justifiées'),
    ('caisse.transfert.demander','Demander un transfert entre caisse et coffre'),
    ('caisse.transfert.autoriser','Autoriser un transfert de fonds'),
    ('caisse.transfert.expedier','Expédier les fonds autorisés'),
    ('caisse.transfert.recevoir','Confirmer la réception des fonds'),
    ('caisse.transfert.deroger','Déroger explicitement à la séparation autorisateur et expéditeur'),
    ('vente.retour.gerer','Enregistrer les retours de ventes encaissées'),
    ('caisse.remboursement.demander','Demander un remboursement ou une restitution'),
    ('caisse.remboursement.autoriser','Autoriser les remboursements justifiés'),
    ('caisse.remboursement.executer','Confirmer les remboursements réellement exécutés'),
    ('caisse.remboursement.annuler','Annuler une demande de remboursement non exécutée avec attestation responsable'),
    ('caisse.remboursement.substituer','Autoriser un autre moyen de remboursement'),
    ('stock.quarantaine.consulter','Consulter les produits retournés en quarantaine'),
    ('stock.quarantaine.decider','Décider la remise en vente ou le refus sanitaire'),
)
PERMISSIONS += REGULARISATION_PERMISSIONS

P5C_PERMISSIONS = (
 ('tiers_payant.creance.consulter','Consulter les créances et dossiers administratifs autorisés'),
 ('tiers_payant.creance.constituer','Constituer les créances depuis les réalisations confirmées'),
 ('tiers_payant.creance.completer','Compléter les versions administratives des créances'),
 ('tiers_payant.creance.verifier','Contrôler les dossiers avant facturation'),
 ('tiers_payant.creance.regulariser','Enregistrer une compensation liée à un retour non engagé'),
)
PERMISSIONS += P5C_PERMISSIONS

P5C2_PERMISSIONS = (
 ('tiers_payant.document.consulter','Consulter les préparations et documents organismes autorisés'),
 ('tiers_payant.document.preparer','Préparer et abandonner les bordereaux et factures organismes'),
 ('tiers_payant.document.valider','Contrôler les préparations de documents organismes'),
 ('tiers_payant.document.emettre','Émettre des documents organismes en recette autorisée'),
 ('tiers_payant.document.regrouper','Regrouper les factures émises et leurs récapitulatifs'),
)
PERMISSIONS += P5C2_PERMISSIONS
P6_PERMISSIONS = (
    ("fournisseur.consulter", "Consulter les fournisseurs et leurs offres d’approvisionnement"),
    ("fournisseur.gerer", "Gérer les fournisseurs, conditions et offres d’approvisionnement"),
    ("fournisseur.rapprochement.gerer", "Créer et corriger les associations produit fournisseur"),
    ("commande_fournisseur.consulter", "Consulter les commandes fournisseurs"),
    ("commande_fournisseur.preparer", "Préparer et modifier les commandes fournisseurs"),
    ("commande_fournisseur.mode_approvisionnement.modifier", "Choisir et modifier le mode d’approvisionnement d’une commande fournisseur"),
    ("commande_fournisseur.valider", "Valider les commandes fournisseurs"),
    ("commande_fournisseur.transmettre", "Attester la transmission manuelle des commandes fournisseurs"),
    ("commande_fournisseur.annuler", "Annuler les commandes fournisseurs non réceptionnées"),
    ("commande_fournisseur.prix_deroger", "Saisir un prix d’achat dérogatoire avec motif"),
)
PERMISSIONS += P6_PERMISSIONS
P9_PERMISSIONS = (
    ("promotion.consulter", "Consulter les promotions autorisées"),
    ("promotion.gerer", "Créer, configurer et prévisualiser les promotions"),
    ("promotion.importer", "Prévisualiser et importer des promotions depuis un fichier"),
    ("promotion.plafond.gerer", "Configurer le plafond promotionnel de l’organisation"),
    ("paquetage.composition.gerer", "Définir et consulter les compositions de paquetages"),
    ("paquetage.assembler", "Assembler des paquetages dans un emplacement autorisé"),
)
PERMISSIONS += P9_PERMISSIONS
P7_PERMISSIONS = (
    ("reception_fournisseur.consulter", "Consulter les réceptions fournisseurs autorisées"),
    ("reception_fournisseur.preparer", "Préparer et abandonner les réceptions fournisseurs"),
    ("reception_fournisseur.confirmer", "Confirmer une réception fournisseur et son entrée en stock"),
    ("facture_fournisseur.consulter", "Consulter les factures fournisseurs définitives"),
    ("facture_fournisseur.enregistrer", "Enregistrer une facture fournisseur définitive"),
    ("facture_fournisseur.corriger", "Créer une nouvelle version corrective de facture"),
    ("facture_fournisseur.statut.modifier", "Faire évoluer le traitement d'une facture fournisseur"),
    ("facture_fournisseur.justificatif.gerer", "Gérer les justificatifs de facture fournisseur"),
    ("retour_fournisseur.consulter", "Consulter les retours fournisseur du site"),
    ("retour_fournisseur.creer", "Créer un brouillon de retour fournisseur"),
    ("retour_fournisseur.statut.modifier", "Valider, expédier, décider et clôturer un retour fournisseur"),
    ("retour_fournisseur.confirmer_physiquement", "Confirmer l'expédition physique d'un retour et sa sortie P3"),
    ("retour_fournisseur.regulariser", "Tracer une régularisation commerciale fournisseur"),
)
PERMISSIONS += P7_PERMISSIONS
L10_PERMISSIONS = (
    ("consultation_prix.consulter", "Consulter les consultations de prix autorisées"),
    ("consultation_prix.gerer", "Créer et modifier les consultations de prix"),
    ("consultation_prix.transmettre", "Transmettre les demandes de prix"),
    ("demande_fournisseur.consulter", "Consulter les demandes fournisseurs autorisées"),
    ("demande_fournisseur.gerer", "Préparer les demandes de prix fournisseur"),
    ("demande_fournisseur.transmettre", "Attester la transmission d'une demande fournisseur"),
    ("proforma_fournisseur.consulter", "Consulter les proformas fournisseurs autorisées"),
    ("proforma_fournisseur.saisir", "Saisir et corriger un brouillon de proforma fournisseur"),
    ("proforma_fournisseur.deposer", "Déposer une version de proforma fournisseur"),
    ("proforma_fournisseur.accepter", "Accepter une proposition fournisseur"),
    ("proforma_fournisseur.refuser", "Refuser une proposition fournisseur"),
    ("proforma_fournisseur.annuler_decision", "Annuler une décision avant conversion P6"),
    ("proforma_fournisseur.convertir", "Convertir une décision acceptée en commande P6"),
    ("proforma_fournisseur.accepter_gratuite_sans_achat", "Accepter une quantité gratuite sans achat payant avec justification"),
    ("approvisionnement.allocation.liberer", "Libérer un reliquat d'allocation fournisseur avec justification"),
)
PERMISSIONS += L10_PERMISSIONS
P8_PERMISSIONS = (
    ("dossier_import.consulter", "Consulter les dossiers d'importation autorisés"),
    ("dossier_import.gerer", "Créer et modifier les dossiers d'importation ouverts"),
    ("dossier_import.commande.rattacher", "Rattacher une commande IMPORTATION à un dossier"),
    ("dossier_import.commande.retirer", "Retirer une commande d'un dossier avec motif"),
    ("dossier_import.statut.modifier", "Modifier le statut d'un dossier d'importation"),
    ("expedition_import.consulter", "Consulter les expéditions des dossiers d'importation autorisés"),
    ("expedition_import.gerer", "Créer, modifier et affecter des expéditions en brouillon"),
    ("expedition_import.statut.modifier", "Faire évoluer le statut logistique des expéditions autorisées"),
    ("paiement_import.consulter", "Consulter les règlements déclarés des dossiers d'importation"),
    ("paiement_import.enregistrer", "Enregistrer un paiement fournisseur d'importation"),
    ("paiement_import.affecter", "Affecter et rapprocher un paiement d'importation"),
    ("paiement_import.annuler", "Annuler un paiement ou une affectation avec motif"),
    ("paiement_import.convertir", "Consulter et lier une conversion P1 à un paiement d'importation"),
    ("frais_import.consulter", "Consulter les frais des dossiers d'importation"),
    ("frais_import.enregistrer", "Enregistrer un frais d'importation estimé ou engagé"),
    ("frais_import.statut.modifier", "Faire évoluer le statut d'un frais d'importation"),
    ("frais_import.corriger", "Corriger un frais d'importation avec justification"),
    ("frais_import.justificatif.gerer", "Déposer et consulter les justificatifs des frais d'importation"),
    ("frais_import.conversion.consulter", "Lier un snapshot P1 historique à un frais justifié"),
    ("frais_import.cout.qualifier", "Qualifier le caractère incorporable des frais d'importation avec justification"),
)
PERMISSIONS += P8_PERMISSIONS
