# NeoSys Pharma — Matrice de traçabilité P9, addendum V2.4

**Date :** 7 novembre 2026
**Référence :** V2.2 conservé + extension P9 V2.3 + ajout V2.4
**HEAD examiné :** `f8d6d1b6a6d9d915b139c1173a91bd5a9bc60451` sur `feat/p9-complete-v1`

## 1. Légende des statuts indépendants

- **VALIDÉ** : règle métier approuvée par une source de décision identifiée.
- **IMPLÉMENTÉ** : présent dans le candidat au SHA examiné; préciser partiel/complet.
- **TESTÉ** : seulement si une commande/résultat effectivement exécuté en atteste. La réussite d’un sous-ensemble n’équivaut pas à qualification complète.
- **RÉSERVÉ** : arbitrage ou approbation réglementaire encore requis.
- **NON QUALIFIÉ** : aucune preuve suffisante de conformité technique.

## 2. Règles d’architecture et nouvelles règles P9

| ID | Décision / source | VALIDÉ | IMPLÉMENTÉ au candidat | TESTÉ / preuve | RÉSERVÉ / suite |
|---|---|---|---|---|---|
| RG-ARCH-001 | Paramétrabilité sûre par organisation; P9-UML-004 | Oui | Partiel : plafond promotionnel organisationnel existant; aucun principe transversal/contrôle générique complet. | Partiel : P9 ciblé 28/28 rapporté J8; intégration de toute politique non testée. | Qualification, sécurité et conformité de chaque politique. |
| RG-ARCH-002 | Organisation par défaut; exception site/convention seulement expresse; P9-UML-004 | Oui | Partiel : plafond P9 org; résolution promotionnelle par convention P5 non développée; aucune surcharge site générale. | Non qualifié transversalement. | Schéma/version et priorité exacte par module avant codage. |
| RG-ARCH-003 | Version/audit référencés par transactions confirmées; P9-UML-004 | Oui | Partiel : événements promotionnels et snapshots P4; pas encore pour coûts, dépaquetage ou politique P5 par convention. | Partiel : événements et snapshots couverts en tests P9 ciblés; pas de preuve générale sur les nouveaux contrats. | Choisir données minimales/version référencée par module. |
| RG-P9-021 | Prix P2; coût indicatif facultatif; aucune valorisation arbitraire; lots/mouvements traçables; P9-UML-004 | Oui | Partiel : assemblage/provenance candidate; coût indicatif non modélisé, aucune valorisation. | Assemblage P9 ciblé testé; règles de coût non testées. | Contrat source/méthode et invariants de coût P3. |
| RG-P9-022 | Politiques stricte/contrôlée/sans récupération; droits, contrôles, quarantaine/pertes/récupération; validation réglementaire; P9-UML-004 | Oui | Non : dépaquetage absent du candidat. | Non testé. | Critères sanitaires, états P3, acteurs habilités, politique et admission vendable. |
| RG-P9-023 | Politique promotionnelle par convention; V1 `SANS_PROMOTION`; autres modes bloqués; P9-UML-004 | Oui | Partiel : ventes couvertes suspendues; mode versionné par convention non présent. | Pas de qualification de politique P5; P5 reste inchangé. | Assiettes, ordre, arrondis, snapshots et effets de `AVANT_PRISE_EN_CHARGE`/`SUR_PART_CLIENT`. |
| RG-P9-024 | Date du lot fini ≤ péremption minimale des lots composants réellement consommés après FEFO; validation propriétaire 2026-11-09 | Oui | Implémenté dans le service P9 ciblé; capture les identifiants, numéros, dates et quantités des allocations réelles; exige une date finie si un composant l’exige; conserve le contrôle propre au produit fini. | **Testé** : `tests/test_p9_package_assembly.py`, 3 passés / 0 échoué sur PostgreSQL jetable `p9dev01_32af77c0`; migrations jusqu’à `intp9_20261107_05`, `alembic check` propre. Rapport `NEOSYS_P9_FIX_024_RAPPORT.md`. | Limite à éprouver contre la recette réglementaire complète et d’éventuelles durées de stabilité propres au produit; la présente règle ne les calcule pas. |

## 3. Couverture récapitulative des règles historiques P9

Cette table est un addendum de suivi et ne remplace pas les matrices de V2.2/V2.3. Les résultats de J8 sont présentés exactement avec leur portée.

| Règles | État d’implémentation observé | Résultat de test disponible | Écart/réserve |
|---|---|---|---|
| RG-P9-001 à 011 | Candidate : cycle de vie, versions, portée, plafond organisationnel, import et événements présents selon J3/J8. | Suite P9 PostgreSQL dédiée : 28/28; `alembic check` et schéma P9 cohérents. | Pas de navigateur ni recette humaine; campagne transversale 125 réussis/8 échoués; concurrence P3/P4 bloque qualification globale. |
| RG-P9-012/015 | Prix paquetage P2, assemblage et vente de lot fini candidat. | Couvert dans tests P9 ciblés; le sous-ensemble est réussi dans campagne dédiée. | Pas de coût comptable; contrôle P3 sous charge non qualifié. |
| RG-P9-013 | Assemblage FEFO/atomique avec provenance candidat. | Tests d’assemblage ciblés compris dans 28/28. | Dépend des invariants de concurrence P3 antérieurement échoués. |
| RG-P9-014 | Dépaquetage non implémenté. | Aucun test. | Critères sanitaires réglementaires réservés. |
| RG-P9-016 | Non-cumul promotion P9/remise manuelle P4 raccordé au candidat. | Couverture P9 ciblée rapportée; pas de qualification navigateur. | Régression transversale P4 non entièrement levée. |
| RG-P9-017 | Snapshots P4 existants conservés; disposition stock séparée. | Tests transversaux partiels seulement; campagne large non verte. | Admission/récupération paquet réservée. |
| RG-P9-018 à 020 | Temps UTC/zone, versions et événements candidat. | Couverts par la suite P9 dédiée 28/28; schéma/triggers vérifiés. | Qualification demeure partielle à cause de campagne transversale et absence de recette humaine. |

## 4. Registre des anomalies P9-COMPLETE-003

Ces huit constats sont des risques/tests, **pas des règles métier**. La campagne invalide de diagnostic (suite large relancée sur base déjà réutilisée et filtre non transmis) est exclue des preuves et des classements ci-dessous.

| ID | Test / constat | Classement du diagnostic | Risque / relation P9 | Traitement recommandé et état |
|---|---|---|---|---|
| DIAG-01 | `test_concurrence_postgresql_pas_de_surreservation` — deux réservations de 7 sur 10 acceptées. | Défaut antérieur confirmé; mécanisme de verrou à confirmer. | Critique P3; bloque assemblage/vente P9 dépendants du stock. | Reproduire avec barrière sur DB neuve, examiner verrou transactionnel; aucun correctif dans UML-004. |
| DIAG-02 | `test_concurrence_postgresql_mutations_et_double_envoi[ENTREE_IDEMPOTENTE]` — collision unique `uq_stock_operation_cle` non rejouée en résultat identique. | Défaut antérieur confirmé. | Critique P3; idempotence P9 dépendante. | Rejouer après collision si auteur/empreinte concordent; tests positifs et clés discordantes. |
| DIAG-03 | `test_concurrence_postgresql_mutations_et_double_envoi[SORTIE]` — deux sorties de 7/10 acceptées. | Défaut antérieur confirmé. | Critique P3/P4/P9. | Qualifier verrou balance/organisation et mouvements atomiques. |
| DIAG-04 | `test_concurrence_postgresql_mutations_et_double_envoi[TRANSFERT_INTERNE]` — deux transferts de 7/10 acceptés. | Défaut antérieur confirmé. | Critique P3/P9; risque de stock et conservation source/destination. | Qualifier verrou ordonné, une seule réussite, somme physique constante. |
| DIAG-05 | `test_concurrence_postgresql_vente_et_stock` — deux lignes de vente dépassent le stock attendu. | Cause indéterminée; pas de comparaison d’exécution baseline. | Critique P4/P3; P9 a raccordé `VenteService.ajouter_ligne()`. | Comparer baseline/candidat sur deux DB fraîches; aucune régression P9 confirmée. |
| DIAG-06 | `test_permission_validation_dun_autre_emplacement_ne_revele_pas_le_theorique` — échec annoncé, trace détaillée absente. | Cause indéterminée. | Risque confidentialité P3 si fuite de photographie/écart; impact P9 non établi. | Capture status/JSON/permissions, reproduire baseline/candidat; correction côté serveur seulement si fuite confirmée. |
| DIAG-07 | `test_migration_p3_additive_retour_p2_preserve_catalogue_et_permissions` — SQLite `no such column catalogue_produits.est_paquetage`. | Défaut de test/environnement confirmé. | P3 qualification; test ORM courant à révision P2 antérieure au champ ajouté par P9 V2.3, déjà dans baseline. | Seed compatible avec révision ou migrer avant ORM courant; cycle P2/P3 valide sur PostgreSQL. |
| DIAG-08 | `test_migration_p4_additive_cycle_et_aucun_droit_implicite` — SQLite `near FUNCTION` dans migration P6. | Défaut de test/environnement confirmé. | P4/P6 qualification; aucune migration PostgreSQL P9 démontrée en défaut. | Tester le cycle sur PostgreSQL jetable ou définir support SQLite de l’ascendance complète. |

**Évidence exclue :** une campagne ultérieure sur une base précédemment employée a rendu 22 échecs; le filtre prévu n’était pas transmis à Compose. Ces résultats ne servent ni de preuve de régression ni de mesure de stabilité. Voir `NEOSYS_P9_COMPLETE_003_DIAGNOSTIC.md`.

## 5. Documents, code et preuves reliés

| Élément | Référence documentaire/technique | État |
|---|---|---|
| UML métier P9 | V2.2 PDF conservé; addendum P9 V2.3 non modifié; V2.4 et `NEOSYS_P9_POLITIQUES_METIER.md` ajoutent RG-ARCH et RG-P9-021..023. | Documentaire prêt; approbation de diffusion V2.4 à supervision. |
| Implémentation candidate | Rapport final P9-COMPLETE-002; branche `feat/p9-complete-v1`, HEAD `f8d6d1b6a6d9d915b139c1173a91bd5a9bc60451`, modifications non commitées. | Partielle, aucune modification de ce jalon. |
| Preuve P9 dédiée | J8 : migration PostgreSQL jetable, `alembic check`, schéma et 28 tests P9 réussis. | Réussite de sous-ensemble uniquement. |
| Preuve transversale | J8 : 125 réussis, 8 échoués dans campagne P3/P4/P5/P9. | Non verte; anomalies DIAG-01..08. |
| Navigateur/recette humaine | J8 et fiche de recette. | Aucun test navigateur P9 ou scénario humain exécuté. |
| Règles RG-P9-021..023 / RG-ARCH | Mandat P9-UML-004 et complément validant le diagnostic partiel. | Métier validé; qualification technique absente. |

Mise à jour append-only. Les rapports d’audit, validation, corrections et recettes existants ne sont ni réécrits ni réputés remplacés par cette matrice.
