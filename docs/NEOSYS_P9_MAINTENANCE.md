# NeoSys Pharma — Maintenance P9 (V1)

**Statut :** dossier de maintenance préparatoire, à confirmer par la campagne J8.
**Révision :** 7 novembre 2026.

## Persistance et migration

La migration additive `intp9_20261107_05_promotion_lifecycle_policy.py` descend de `intp11_20261107_02`. Elle ajoute la description promotionnelle, le snapshot promotionnel aux lignes P4, les tables de révision du plafond et les événements promotionnels, les clés/contraintes, index et protections d’immutabilité. Elle ajoute les permissions `promotion.plafond.gerer` et `paquetage.assembler` sans attribution automatique aux rôles.

La migration crée une entrée `BASELINE` par promotion existante avec une version. Cette entrée indique explicitement que l’auteur et l’instant métier originels sont inconnus. Ne jamais présenter cette référence comme une validation historique complète. Les changements de plafond et événements sont append-only; les triggers refusent mise à jour, suppression et, sous PostgreSQL, TRUNCATE.

Le chemin Alembic et les triggers doivent être contrôlés sur PostgreSQL jetable avant toute intégration. Aucune migration automatique au démarrage. Aucune commande de migration sur une base persistante.

## Transactions et cohérence

- Les validations/arrêts de promotion et les commandes P3/P4 prennent le verrou d’organisation existant pour sérialiser décisions concurrentes.
- L’assemblage passe par `StockService.operation`, consomme les composants via `StockService.sortie`, crée le lot fini et les mouvements dans la transaction commune. Il ne calcule aucun coût.
- P4 sélectionne une promotion applicable à un instant de confirmation, contrôle l’éligibilité P2, refuse tout cumul avec remise manuelle, et conserve une copie autonome du snapshot promotion/tarif/montants.
- La finance P4 utilise les montants promus lorsqu’ils existent. Les scénarios P5 restent suspendus lorsque la base remboursable peut changer; vérifier les suites existantes sans modifier leurs règles.
- La vente d’un paquetage exige le lot fini et la provenance d’un assemblage P9; les composants ne sont pas redéduits à la vente.

## Contrôles d’exploitation

1. Comparer `alembic heads` à l’unique tête de la branche et vérifier l’absence d’autres modifications.
2. Pour J8, lire les règles Docker de `AGENTS.md` et employer uniquement le Compose P9 isolé, son secret de test et le PostgreSQL tmpfs avec marqueur attendu. Refuser tout `TEST_*_URL` non prévu.
3. Attester l’identité/initialisation vide avant toute migration, puis exécuter le runner gardé `tests/p9_native_runner.py`.
4. Conserver les résultats et ressources créés; aucun nettoyage Docker n’est autorisé par le mandat.
5. En cas de rollback applicatif, arrêter les opérations P9 et obtenir une décision explicite avant tout downgrade; ne jamais supprimer l’historique métier.

## Diagnostic

- Plafond absent/dépassé : vérifier `p9_promotion_policy_versions` et son dernier `revision`; une validation au-dessus doit échouer.
- Conflit : consulter les événements `VALIDEE`, `ARRETEE`, `ANNULEE` et les portées figées. Ne pas se fier au seul booléen legacy `p9_promotions.active`.
- Promotion historique inconnue : préserver le statut `HISTORIQUE_ACTIF_INCONNU`/`HISTORIQUE_INACTIF_INCONNU`; demander une décision métier plutôt que d’inférer son effet.
- Assemblage en échec : la transaction doit laisser zéro mouvement d’opération et zéro lot fini créé; confirmer par la clé idempotente et le journal, sans retenter avec une autre clé avant diagnostic.
- Retour : le montant provient du snapshot P4 confirmé; la disposition physique est distincte. Maintenir en quarantaine tant que l’admissibilité n’est pas décidée.

## Limites connues

La méthode de valorisation d’un stock fini, les critères sanitaires de dépaquetage/admission, et l’effet des promotions sur les remboursements P5 demeurent réservés. Le test de navigateur et la campagne PostgreSQL ne sont pas réputés réussis avant preuves J8 correspondantes.
