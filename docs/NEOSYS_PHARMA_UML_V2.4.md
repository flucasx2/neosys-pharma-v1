# NeoSys Pharma — Référentiel UML métier V2.4

**Édition additive :** 7 novembre 2026
**Périmètre :** règles d’architecture transversales et compléments métier P9
**Statut documentaire :** prêt pour revue de supervision
**Qualification technique :** non acquise pour RG-ARCH-001 à 003 et RG-P9-021 à 023

## 1. Gouvernance, sources et statuts

Cette édition complète le référentiel UML V2.2, qui déclare conserver intégralement le noyau V2.1, et l’extension locale P9 V2.3. Elle ne remplace ni ne modifie les PDFs historiques, leurs chapitres P0–P11, ni le fichier V2.3. Les décisions métier RG-ARCH-001 à 003 et RG-P9-021 à 023 proviennent du mandat P9-UML-004 et de son complément acceptant le diagnostic P9-COMPLETE-003.

Les états sont indépendants et ne doivent jamais être déduits les uns des autres :

- **VALIDÉ MÉTIER** : contrat fonctionnel approuvé par le mandat; ne prouve pas sa réalisation.
- **IMPLÉMENTÉ** : une partie du code correspondant est présente dans le candidat; ne prouve pas qu’elle est complète.
- **TESTÉ** : un résultat d’exécution identifié existe; préciser portée, cible et limites.
- **RÉSERVÉ** : un critère, une autorisation ou un contrat nécessaire reste à définir/valider; le code ne le présume pas.
- **NON QUALIFIÉ** : aucun niveau de preuve technique suffisant n’autorise une conclusion de conformité.
- **[P] Proposition de conception** : forme de réalisation suggérée, révisable si les règles validées restent respectées.

La matrice complémentaire est `docs/NEOSYS_P9_MATRICE_TRACABILITE.md`. Les statuts historiques détaillés restent dans V2.2/V2.3 et les rapports P9; cette édition ajoute ses nouvelles lignes et le registre des risques sans modifier les documents antérieurs.

## 2. Architecture métier — politiques configurables

### RG-ARCH-001 — Paramétrabilité métier — VALIDÉE

Une règle variable entre organisations peut être configurée lorsque les contrôles de sécurité, conformité, cohérence des données et intégrité le permettent. La configuration explicite remplace toute valeur métier globale implicite. Un paramètre ne peut neutraliser un invariant défini comme non configurable.

### RG-ARCH-002 — Hiérarchie des politiques — VALIDÉE

La portée par défaut d’une politique est l’organisation. Une exception par site ou convention n’existe que si le module prévoit explicitement cette portée. Il n’y a ni héritage silencieux, ni surcharge déduite d’une valeur absente. P9-P5 est le cas expressément déclaré de configuration par version de convention; les autres nouvelles politiques P9 sont organisationnelles jusqu’à décision de module distincte.

### RG-ARCH-003 — Traçabilité des politiques — VALIDÉE

Toute politique qui peut influencer une transaction confirmée doit être historisée, versionnée lorsque ses changements le nécessitent, et référencée par la transaction/snapshot concerné. Une modification ultérieure ne réécrit ni la politique appliquée ni les effets de la transaction confirmée. Le journal conserve au minimum identifiant et version de politique, portée, instant d’effet, auteur et données utiles à l’explication de la décision.

### Résolution conceptuelle d’une politique [P]

1. Déterminer l’organisation de la transaction; vérifier acteur, droits et portée P1.
2. Résoudre seulement une politique active à la portée que le module autorise (organisation par défaut; convention P5 selon RG-P9-023).
3. Utiliser sa version effective à l’instant de la décision; si plusieurs versions sont possibles, refuser plutôt que choisir arbitrairement.
4. Lier la version et la portée résolues à l’événement ou au snapshot de la transaction.
5. Garder les résultats et événements historiques en lecture; aucune reconfiguration ne réécrit le passé.

Ce flux est un patron de conception, pas un moteur universel imposé. Chaque module garde ses propres modèles, résolveur et validations métier.

## 3. Contextes et responsabilités intermodules

| Domaine | Responsabilité inchangée | Raccord P9 prévu |
|---|---|---|
| P1 | Organisation, sites, acteurs, rôles et permissions contextualisées. | Porte la portée et les droits; les droits proposés ci-dessous ne sont pas automatiquement attribués. |
| P2 | Produit, conditionnement, prix, taxe et tarif applicable. | Maître exclusif du prix de vente du paquetage et des règles de tarification. Le coût indicatif n’altère pas le tarif. |
| P3 | Lots, soldes, réservations, mouvements, FEFO, quarantaine/contrôle et état vendable. | Exécute assemblage/dépaquetage comme opérations physiques tracées; P9 ne contourne aucun invariant de stock. |
| P4 | Préparation/confirmation vente, snapshot financier, remises, retours et caisse. | Référence l’assemblage/lot fini et, si permis, le mode P5 ainsi que les versions métier utilisées. Pas de refonte P4. |
| P5 | Convention, prise en charge, plafonds/réservations, réalisation, créance et facturation. | RG-P9-023 ajoute un choix promotionnel à la convention; jusqu’à activation des modes autorisés, aucun calcul ou mouvement P5 ne change. |

La qualification P9 demeure conditionnée aux anomalies P3/P4 du diagnostic P9-COMPLETE-003; ces anomalies sont des risques techniques, pas de nouvelles règles UML.

## 4. Règles P9 nouvellement validées

### RG-P9-021 — Paquetages et coûts — VALIDÉE MÉTIER

- Le prix de vente du paquetage est fourni par P2.
- Un coût indicatif peut être absent ou renseigné selon un contrat futur; il n’est pas le prix de vente.
- Aucune valeur comptable n’est imputée par convention improvisée (coût nul, prix de vente, FIFO/CUMP ou somme de composants non approuvée).
- L’assemblage conserve la composition/version, quantités, composants, lots sources, mouvements et provenance.
- Avant de développer le coût indicatif ou une valorisation, vérifier et arbitrer les invariants/coûts déjà portés par P3 et la source des coûts.

**Qualification technique :** non qualifiée. Dans le candidat P9-COMPLETE-002, l’assemblage et sa provenance sont présents, sans valorisation; le contrat d’un coût indicatif facultatif n’est pas développé ni testé.

### RG-P9-022 — Dépaquetage — VALIDÉE MÉTIER, ACTIVATION RÉSERVÉE

Le module prévoit les politiques métier **stricte**, **contrôlée** et **sans récupération**. Les autorisations et contrôles sont configurables; les modalités de sécurité applicables restent soumises à validation réglementaire avant activation des opérations concernées. Aucun paquet ouvert, retourné ou dépaqueté ne revient automatiquement au stock vendable. Les pertes, quarantaines et éventuelles récupérations doivent rester traçables.

Une décision d’admission ne constitue pas une autorisation générale de déroger aux règles sanitaires ou P3. Les critères de péremption, intégrité, lot, emballage, preuve, acteur habilité et quantité récupérable sont définis par les autorités métier/réglementaires compétentes, pas calculés par défaut par le logiciel.

**Portée :** organisation par défaut selon RG-ARCH-002; une portée site ne pourra exister que si une décision de module l’ajoute explicitement.
**Qualification technique :** non implémentée et non testée. Les politiques et critères d’activation restent **RÉSERVÉS**; l’opération doit rester indisponible tant qu’ils ne sont pas approuvés.

### RG-P9-023 — Promotions et P5 — VALIDÉE MÉTIER, MODES PARTIELLEMENT RÉSERVÉS

Une convention P5 versionnée peut porter une politique promotionnelle avec les modes suivants :

| Mode | État V1 |
|---|---|
| `SANS_PROMOTION` pour une vente couverte | **Mode par défaut obligatoire** en V1. Une vente couverte ne reçoit pas de promotion P9. |
| `AVANT_PRISE_EN_CHARGE` | **Réservé, non activable** tant que la base de calcul et l’ordre avec la prise en charge ne sont pas approuvés. |
| `SUR_PART_CLIENT` | **Réservé, non activable** tant que la définition de la part client, les arrondis et l’effet sur le snapshot P5 ne sont pas approuvés. |

La politique est définie pour la version de convention concernée; sa résolution n’est ni globale par défaut ni surcharge site, sauf extension explicite ultérieure. Tout changement s’applique selon la version de convention et les dates métier qui seront définies pour son cycle de vie.

Le mode par défaut **ne change aucun contrat P5**. Aucun changement implicite des plafonds, réservations, créances, règlements, factures ou snapshots de prise en charge n’est autorisé. Les deux modes soumis à approbation ne sont pas activables par UI, API, import, feature flag générique ou rôle privilégié.

### RG-P9-024 — Péremption des paquetages contenant des médicaments — VALIDÉE MÉTIER

Pour un assemblage concerné, le lot fini ne peut pas porter une date de péremption postérieure à la date la plus proche parmi les lots composants effectivement consommés après allocation FEFO. La limite est déterminée à partir des allocations réelles, pas de l’ensemble théorique des lots disponibles. Une égalité avec la date limite est autorisée; une date antérieure reste autorisée.

Si au moins un composant est soumis à péremption obligatoire, chaque lot source retenu doit avoir une date de péremption et la date du lot fini est obligatoire. Les règles P3 existantes continuent d’exclure les lots non datés ou périmés lorsque le catalogue impose une péremption. Les règles plus restrictives du conditionnement fini restent applicables. Si aucun composant n’est soumis à péremption obligatoire et qu’aucune date source n’est portée, RG-P9-024 n’impose pas de date au lot fini; toute date source présente borne néanmoins la date finie lorsqu’une date est fournie.

La trace d’assemblage conserve, pour chaque allocation réellement consommée, l’identifiant et le numéro du lot source, sa péremption, la quantité allouée, ainsi que la limite calculée. Un refus de date supérieure ou d’une péremption obligatoire absente annule l’opération entière : aucun mouvement, réservation résiduelle, lot fini ou enregistrement d’idempotence ne doit subsister. Le rejeu identique d’un assemblage accepté retourne le même résultat sans nouvelle consommation.

**Qualification technique :** à renseigner dans la matrice et le rapport de mise en conformité RG-P9-024. Cette règle ne détermine pas une durée réglementaire de stabilité au-delà des péremptions sources et ne remplace pas les autres exigences sanitaires applicables.

**Qualification technique :** non qualifiée comme politique par convention. Le candidat P9-COMPLETE-002 suspend les promotions sur les ventes couvertes; cette protection est une réalisation partielle compatible avec `SANS_PROMOTION`, pas une preuve de résolution configurable par convention ni une preuve de tests P5 complets.

## 5. Modèles conceptuels et politiques [P]

Les noms de cette section décrivent des responsabilités, pas des tables/classes déclarées existantes. Réutiliser le modèle existant qui satisfait le contrat; toute extension est ciblée au module concerné.

```plantuml
@startuml
hide circle
class Organisation
class Site
class ConventionVersion
class PolitiquePromotionConvention { mode; debut; fin; revision }
class PolitiqueDepaquetageOrganisation { mode; controles; revision }
class ConfigurationCoutIndicatifOrganisation { source; methode; devise; revision }
class EvenementPolitique { type; auteur; instant_utc; motif; empreinte }
class VenteP4 { snapshot_financier }
class SnapshotPolitique { politique_id; revision; portee; mode }
class AssemblageP9 { composition_version; lots_sources; mouvements }
class DepaquetageP9 { mode; pertes; quarantaines; decisions_admission }
Organisation "1" -- "0..*" Site
ConventionVersion "1" -- "0..*" PolitiquePromotionConvention
Organisation "1" -- "0..*" PolitiqueDepaquetageOrganisation
Organisation "1" -- "0..*" ConfigurationCoutIndicatifOrganisation
PolitiquePromotionConvention "1" -- "0..*" EvenementPolitique
PolitiqueDepaquetageOrganisation "1" -- "0..*" EvenementPolitique
VenteP4 "1" -- "0..*" SnapshotPolitique
SnapshotPolitique "*" --> "0..1" PolitiquePromotionConvention
AssemblageP9 "1" -- "1..*" MouvementStockP3
DepaquetageP9 "1" -- "1..*" MouvementStockP3
note bottom of ConfigurationCoutIndicatifOrganisation
Concept seulement. Aucun journal comptable
ou coût arbitraire déduit des composants.
end note
note bottom of DepaquetageP9
L’admission vendable exige autorisation,
critères validés et preuve tracée.
end note
@enduml
```

La configuration du coût ne devient pas un nouveau moteur financier générique. Le lien de convention P5 réutilise le modèle de convention versionnée déjà présent après vérification de sa capacité à porter la politique sans réécrire ses historiques.

## 6. Acteurs, permissions et séparations

| Action | Acteur conceptuel | Droit / état |
|---|---|---|
| Configurer coût indicatif ou politique de dépaquetage d’organisation | Administrateur P1 habilité | Permission dédiée à décider avant développement; pas d’attribution automatique. |
| Assembler | Opérateur stock/P9 à l’emplacement | Le code candidat connaît `paquetage.assembler`; le test de concurrence P3 reste bloquant. |
| Demander/exécuter dépaquetage | Opérateur stock/P9 affecté | `paquetage.depaqueter` proposé, non implémenté. |
| Admettre un composant en stock vendable | Responsable qualité/réglementaire explicitement habilité | `paquetage.admission.vendable` proposé; droit distinct de dépaqueter; activation réglementaire requise. |
| Paramétrer politique promotionnelle P5 | Gestionnaire de convention P5 | Permission existante de gestion de convention à réutiliser (`tiers_payant.convention.gerer`) après vérification de portée; aucune attribution nouvelle. |
| Choisir un mode sur vente couverte | Serveur P5/P4 | `SANS_PROMOTION` par défaut V1; modes alternatifs bloqués. Le vendeur ne peut pas remplacer la politique par une remise P4. |

Les permissions de consultation/gestion/import P9 existantes et `paquetage.assembler` restent régies par P1. Les noms proposés pour les nouvelles actions sont conceptuels et ne doivent pas être ajoutés au catalogue de permissions avant approbation d’un incrément fonctionnel.

## 7. États, transitions et invariants non configurables

### 7.1 Dépaquetage [P]

```plantuml
@startuml
[*] --> BROUILLON
BROUILLON --> CONTROLE : soumettre une opération
CONTROLE --> REFUSE : droit / lot / état / politique invalide
CONTROLE --> EN_QUARANTAINE : politique ou validation exige un contrôle
CONTROLE --> TERMINE_SANS_RECUPERATION : politique sans récupération
EN_QUARANTAINE --> TERMINE_AVEC_RECUPERATION : critères réglementaires validés + admission explicite
EN_QUARANTAINE --> TERMINE_SANS_RECUPERATION : composants refusés/perdus
EN_QUARANTAINE --> REFUSE : contrôle négatif ou preuve absente
note right of EN_QUARANTAINE : Aucun solde vendable avant admission autorisée
@enduml
```

Les noms d’états sont des points de conception; l’ordre et les transitions exacts devront être rapprochés de l’état P3 de quarantaine/contrôle existant avant développement. En l’absence d’approbation des critères sanitaires, aucun chemin ne peut aboutir à une entrée vendable.

### 7.2 Invariants non configurables

- Séparation organisationnelle et contrôle d’accès côté serveur; portée site/convention jamais implicite.
- Prix de vente et taxes du paquetage issus de P2; absence de modification des tarifs des composants.
- Pas de quantité vendable supérieure au stock physique; mouvement/assemblage/dépaquetage atomiques, traçables et idempotents selon contrats P3.
- Assemblage relié à la composition/version et aux lots sources consommés; vente consomme le produit fini une seule fois.
- Aucun coût comptable arbitraire; coût indicatif ne modifie ni le prix P2 ni un journal comptable.
- Aucun retour automatique d’un produit dépaqueté ou retourné au stock vendable.
- En P5 V1, vente couverte = `SANS_PROMOTION`; aucune modification implicite des calculs ou réservations P5.
- Snapshot d’une transaction confirmée autonome de toute politique future; journal métier immuable selon les capacités existantes.

## 8. Points d’extension minimaux

1. **P9 / Assemblage :** étendre le snapshot d’assemblage seulement pour un coût indicatif explicitement fourni, avec provenance et statut non comptable; attendre l’arbitrage de source et méthode avant d’écrire ou d’agréger des coûts.
2. **P3 / Dépaquetage :** réutiliser mouvements, lots, contrôle/quarantaine et idempotence; ajouter un service ciblé et les enregistrements de décision/perte/admission seulement après validation réglementaire. Aucun changement général du stock.
3. **P4 / Vente :** conserver le tarif et snapshot P2, attacher au ticket l’assemblage/lot fini; transmettre au chemin P5 uniquement le mode résolu et son identifiant de version. Aucun changement du calcul P4 général.
4. **P5 / Convention :** ajout ciblé à la version de convention existante pour le mode promotionnel, résolution en `SANS_PROMOTION` V1, audit/version et snapshot. Bloquer les deux modes alternatifs. Aucune évolution du moteur de plafond, de réservation ou de facturation sans contrat approuvé.
5. **P1 / Sécurité :** créer ultérieurement des droits distincts pour opération de dépaquetage et admission vendable; autorisations contextualisées site/emplacement; aucune migration ou attribution dans ce jalon.

## 9. Critères d’acceptation à qualifier

Ces critères sont des objectifs de test; **aucun test n’est lancé par l’édition documentaire**.

- Paramétrabilité multi-organisation : aucune fuite de politique; modification de version concurrente et instant résolu sans ambiguïté.
- Hiérarchie : politique organisationnelle appliquée aux sites de l’organisation; pas de surcharge site non définie; version de convention P5 exacte utilisée.
- Traçabilité : chaque vente/assemblage référence les révisions de politique retenues; modification ultérieure ne modifie ni les montants ni l’historique.
- Coût : prix P2 invariant; coût facultatif absent accepté; aucune écriture comptable sans décision; composants/lot/mouvement traçables.
- Dépaquetage : politique stricte/contrôlée/sans récupération; refus sans droit/preuve; composants en quarantaine/non vendables avant admission; pertes, quantités et lots équilibrés; rollback atomique.
- P5 : vente couverte applique par défaut `SANS_PROMOTION`; modes avant prise en charge et part client refusés même par API/import; plafonds, réservations, calculs et créances P5 inchangés.
- RG-P9-024 : dates avant/égales à la limite FEFO acceptées; date postérieure refusée; minimum exact calculé sur les lots sources consommés; péremption source obligatoire manquante refusée; refus sans écriture résiduelle; rejeu idempotent; comportement sans péremption obligatoire inchangé.
- Campagne PostgreSQL jetable, tests unitaires/API, concurrence, idempotence/rollback et scénarios de recette humaine après levée des risques techniques du registre.

## 10. Réserves, risques et registre documentaire

- **RÉSERVE FINANCE :** contrat de coût indicatif/source de coût et validation des invariants P3 non réalisés.
- **RÉSERVE RÉGLEMENTAIRE :** critères d’admissibilité, politiques sanitaire détaillée, mise en quarantaine, récupération et rôles compétents non validés pour activation.
- **RÉSERVE P5 :** seuls `SANS_PROMOTION` et le refus V1 des modes alternatifs sont décidés; contrats financiers de deux modes alternatifs non approuvés.
- **RISQUE TECHNIQUE P3 :** quatre échecs antérieurs de concurrence de réservation, double entrée idempotente, sortie et transfert; bloquants pour la confiance des opérations P9 dépendantes.
- **RISQUE TECHNIQUE P4 :** concurrence vente/stock encore indéterminée; autorisation d’inventaire inter-emplacements encore indéterminée.
- **RISQUE DE QUALIFICATION :** deux tests de migrations historiques utilisent des chemins incompatibles avec leurs schémas/dialectes; campagne diagnostique invalide exclue de toute preuve, comme documenté par P9-COMPLETE-003.

La matrice `docs/NEOSYS_P9_MATRICE_TRACABILITE.md` attribue aux nouveaux IDs leurs états VALIDÉ / IMPLÉMENTÉ / TESTÉ / RÉSERVÉ, références de preuve et risques. Les rapports P9-AUDIT-001, P9-VAL-001, P9-COMPLETE-001/002/003 restent inchangés.

## 11. Révision

| Version | Date | Ajout |
|---|---|---|
| V2.4 | 7 novembre 2026 | RG-ARCH-001 à 003; RG-P9-021 à 023; interfaces P2/P3/P4/P5, hiérarchie de politiques, réserves et statut documentaire/technique. |
| V2.4-add.1 | 9 novembre 2026 | Ajout additif de RG-P9-024 sur la limite de péremption FEFO des paquetages contenant des médicaments. |

**Pas de changement fonctionnel, modèle SQL, migration ou recette n’est autorisé par ce document.**
