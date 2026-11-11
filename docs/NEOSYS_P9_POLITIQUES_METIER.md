# NeoSys Pharma — Politiques métier P9

**Édition :** 7 novembre 2026 — rattachée à UML V2.4
**Décisions :** RG-ARCH-001 à 003 et RG-P9-021 à 023 VALIDÉES MÉTIER
**État technique :** non qualifié; pas d’autorisation fonctionnelle par ce document.

## 1. Objet

Ce document traduit les politiques validées en contrats de résolution, traçabilité et limites de sécurité pour préparer le chantier P9. Il complète `docs/NEOSYS_PHARMA_UML_V2.4.md`; ce n’est ni une spécification de migration ni l’affirmation que ces mécanismes sont présents dans le candidat.

## 2. Principes applicables

### RG-ARCH-001 — configuration sûre par organisation

Une variation métier entre organisations peut être explicitée dans le module responsable. Avant toute activation, contrôler permissions, intégrité, conformité et champs obligatoires. Les invariants physiques, financiers, de sécurité et réglementaires ne sont pas des paramètres d’administration.

### RG-ARCH-002 — résolution de portée

- Portée par défaut : organisation.
- Exception par site : seulement si le module l’a expressément prévue.
- Portée par convention : seulement là où le contrat du module le prévoit. Pour la politique promotionnelle couverte, P5 est explicitement la portée choisie.
- Pas de fallback implicite d’un niveau vers un autre, pas de sélection « la dernière créée » si plusieurs révisions peuvent s’appliquer.

### RG-ARCH-003 — empreinte historique

Une transaction confirmée identifie l’organisation, la portée, l’identifiant/version politique, l’instant d’évaluation et le résultat appliqué. Les journaux d’administration consignent auteur, heure UTC, action, motif pertinent et clé d’idempotence lorsqu’il s’agit d’une commande. Les ventes et mouvements historiques ne sont pas recalculés après évolution de politique.

## 3. Politique P9-021 — paquetage, prix et coût

### Contrat validé

- P2 reste maître du prix/taxes du paquet fini.
- Le coût indicatif est facultatif et ne vaut pas valorisation comptable.
- Aucune méthode d’agrégation du coût des composants n’est choisie implicitement.
- La chaîne composition versionnée → lot(s) source(s) → mouvements P3 → lot fini → vente P4 doit demeurer auditable.
- Les invariants du coût P3 doivent être étudiés avant conception d’un champ ou calcul nouveau.

### Résolution proposée, sans modèle imposé

Un champ de coût indicatif éventuel est séparé du tarif P2 et de la comptabilité. Sa définition (montant, devise, date, origine, méthode, précision, responsabilité de saisie) reste à approuver par Finance/Comptabilité. Tant qu’elle ne l’est pas, absence de coût = absence de valorisation; il ne faut pas présenter un montant déduit comme coût indicatif.

### Réservé

Source, méthode, date d’évaluation, traitement des pertes, coût de lot fini et interaction éventuelle avec états comptables. Aucun calcul ne peut être activé avant arbitrage et étude des invariants P3.

## 4. Politique P9-022 — opération de dépaquetage

### Contrat validé

Les politiques du module sont `STRICTE`, `CONTROLEE` et `SANS_RECUPERATION`. Les contrôles et droits sont configurables; les pertes, quarantaines et récupérations sont traçables; aucune unité ne devient vendable automatiquement.

### Résolution proposée

1. Résoudre la politique organisationnelle et sa version effective; aucun profil n’est inféré d’un site.
2. Vérifier les droits contextualisés, le lot fini, sa provenance et l’état P3.
3. Enregistrer une demande/commande idempotente et ses composants, quantités et lots potentiellement issus de la composition.
4. Appliquer les contrôles de sécurité validés et consigner le résultat de l’acteur habilité.
5. Enregistrer séparément quantités détruites/perdues, mises en quarantaine et proposées à récupération.
6. Un composant récupéré reste non vendable tant que les critères applicables ne sont pas validés et qu’un acteur ayant le droit distinct d’admission ne l’a pas explicitement admis.
7. Committer l’opération et tous mouvements ensemble; toute erreur annule l’ensemble.

Ces étapes sont un point de conception à adapter à P3. Elles ne définissent ni les critères sanitaires ni les effets d’une politique stricte/contrôlée non détaillés par les autorités métier.

### Contrôles de mise en service

- Critères applicables approuvés par Qualité/Réglementaire pour chaque type concerné.
- Politique et procédure de quarantaine/récupération documentées pour l’organisation.
- Acteurs, preuves, cas de péremption, intégrité, chaîne de lots, quantité maximale et traitement des pertes définis.
- Permissions distinctes de dépaquetage et d’admission; revue de séparation des tâches.
- Tests de rollback, idempotence, FEFO/source, solde et non-vendabilité avant admission.

Si un point manque, ne pas activer le flux qui dépend de ce point. La politique `SANS_RECUPERATION` ne vaut pas autorisation d’ignorer la traçabilité des pertes ou la procédure de déchets.

## 5. Politique P9-023 — promotions sur ventes couvertes P5

### Modes validés

| Mode métier | Applicabilité en V1 | Règle de résolution |
|---|---|---|
| `SANS_PROMOTION` | Par défaut sur vente couverte | N’appelle pas l’application commerciale P9 sur cette vente; suit exactement le contrat de calcul P5 existant. |
| `AVANT_PRISE_EN_CHARGE` | Non activable | Requiert contrat approuvé sur assiette, ordre calcul, limites et snapshots. |
| `SUR_PART_CLIENT` | Non activable | Requiert définition validée de la part client après calcul P5, arrondis et restitution dans le snapshot. |

La politique est attachée à une version de convention. En cas d’absence de paramètre, le comportement métier V1 reste `SANS_PROMOTION` pour les ventes couvertes. Aucun réglage global ou par site ne remplace silencieusement cette valeur.

### Isolation P5 obligatoire

Le paramètre ne modifie pas indirectement : taux ou ordre de couverture, réservation/consommation de plafond, admissibilité, part d’organisme/client, réalisation, créance, règlement, facture ou documents. P5 garde ses règles et snapshots actuels. L’application ne doit pas appliquer une remise manuelle P4 comme contournement du mode `SANS_PROMOTION`.

### Conditions avant activation d’un mode réservé

Pour chaque mode, formaliser et approuver par Finance/P5 : base de calcul, ordre exact par rapport à P5, arrondis par ligne, maximum de réduction, lien au plafond P9, consommation de plafond P5 (ou absence d’effet), comportement d’annulation/retour et contenu complet du snapshot. Ajouter une version de convention, API contrôlée, audit et essais différentiels avant tout code d’activation.

## 6. Historisation et journal des décisions

| Événement de politique | À tracer |
|---|---|
| Création/remplacement de politique | portée, version, valeurs, auteur, instant UTC, justification et date d’effet; ancienne version conservée. |
| Assemblage | version de composition, lots sources, allocations FEFO, quantités, mouvements, opérateur et clé d’idempotence. Aucun coût comptable présumé. |
| Dépaquetage | version de politique, paquet/lot source, décision, inspecteur, preuve/référence autorisée, quantités récupérées/perdues/quarantainées et mouvements associés. |
| Vente P4 couverte | version de convention/mode résolu et snapshot du résultat permis; pour le mode par défaut, preuve qu’aucune promotion n’a été appliquée, sans recalculer P5. |

Les données d’audit sont minimisées et ne recopient pas de documents médicaux; l’accès suit les permissions P1 et les restrictions existantes P5.

## 7. Critères de test

À préparer, pas exécutés par ce jalon : multi-organisation, interdiction de portée non prévue, version effective, concurrence de changements, snapshot après changement de politique, et séparation entre configuration et confirmation.

Pour les coûts : prix/taxes P2 inchangés, coût absent conservé comme absent, aucun journal comptable et composants/lot/mouvements traçables.

Pour le dépaquetage : chacune des trois politiques, refus sans permission, mise en quarantaine, aucune réintégration implicite, admission réservée, pertes équilibrées, idempotence, rollback intégral et concurrence sur les mêmes lots.

Pour P5 : `SANS_PROMOTION` effectif par défaut; appels API/import tentant les modes réservés refusés; aucun changement de plafond, réservation, snapshot, créance ou facture; comparaison ligne à ligne avec le comportement P5 préexistant.

## 8. Statut

Les six règles visées sont **VALIDÉES MÉTIER** selon P9-UML-004. Leur qualification technique est **NON ACQUISE**. Les contrôles sanitaires, la définition du coût indicatif et les contrats financiers des deux modes de promotion alternatifs restent **RÉSERVÉS**. Ce document n’autorise ni implémentation, activation ni migration.
