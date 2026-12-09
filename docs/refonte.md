# Refonte de Corparius

Corparius doit permettre à une personne de piloter une petite entreprise assistée par des agents depuis sa machine. Elle peut comprendre l’activité de ses agents, retrouver leurs livrables et décider des actions qui engagent l’entreprise. La première prise en main se fait sur une entreprise fictive avec le moteur de simulation.

## Architecture cible

Le moteur Python est l’autorité pour l’exécution, les budgets et les permissions. La console Svelte, le terminal et les clients compatibles lisent des contrats communs. L’accès aux modèles et aux services externes passe par des adaptateurs. SQLite reste le point de départ pour le poste et le serveur personnel. Une séparation en services devient pertinente si l’exploitation de plusieurs machines l’exige.

Les agents produisent des livrables identifiables. Chaque exécution relie progressivement la configuration, les entrées réellement consommées et les résultats effectivement enregistrés. La validation humaine porte sur une action et ses paramètres précis. La provenance et l’état des résultats restent consultables après reprise.

LangChain Core compose les messages et exécute les chaînes de génération des agents. Chaque chaîne appelle le routeur Corparius, qui choisit le fournisseur et applique ses reprises et replis. Le moteur conserve la validation des sorties JSON, la comptabilité des appels, les permissions et les approbations. Le traçage LangSmith est désactivé pour ces invocations.

| Frontière | Responsabilité | Première extension |
| --- | --- | --- |
| Console et terminal | Présenter les mêmes résultats, décisions et suites possibles | Rendre le parcours initial vérifiable sur un cas fictif |
| Services applicatifs | Exposer les commandes et projections communes | Faire converger les lancements de la console, du terminal et du serveur MCP vers un même cycle de vie |
| Moteur agentique | Appliquer les permissions, transmettre le contexte et valider les sorties | Relier les décisions et livrables aux exécutions qui les ont produits |
| Adaptateurs | Isoler l’inférence, le stockage et les intégrations | Utiliser les mêmes contrats avec la simulation et les fournisseurs configurés |

## Ordre de réalisation

| Lot | Résultat pour l’opérateur | Preuve attendue |
| --- | --- | --- |
| Historique des exécutions | Retrouver un run, comprendre son issue et télécharger son reçu | Une simulation lancée depuis la console ou le terminal se retrouve dans les deux surfaces. Un ancien run affiche les mesures manquantes comme indisponibles. |
| Parcours guidé | Créer une entreprise d’essai, jouer son premier cycle et traiter une décision fictive | Parcours rejouable sur une installation vierge sans clé. Reprise après actualisation et visibilité sur les actions soumises à approbation. |
| Contrats des agents et livrables | Ouvrir le résultat d’un agent avec les données qui ont effectivement servi | Deux versions du même document restent distinctes. Les sorties typées sont validées et un résultat invalide est signalé à l’opérateur. |
| Processus et décisions | Enchaîner les livrables, relire une étape et poursuivre depuis une validation | Chaque étape consomme la version sélectionnée de son amont. Une interruption conserve le dernier résultat valide. Une nouvelle tentative ne rejoue pas un effet externe confirmé. |
| Exploitation et évaluation | Comparer les modes et diagnostiquer une exécution depuis la console | Jeux d’essai versionnés, preuve distincte pour simulation et modèles réels, vérifications sur données existantes et restauration. |
| Distribution | Installer ou mettre à niveau Corparius en conservant ses entreprises | Recettes des distributions Windows, macOS, Linux et Docker. Vérification du démarrage hors ligne et de la reprise des données. |

## Reçus d’exécution

Ouvrir **Vue d’ensemble → Historique des exécutions** pour filtrer les derniers runs et télécharger le JSON d’un run terminé, annulé, interrompu ou en échec.

```bash
corparius runs --company example
```

Le terminal renvoie les vingt derniers reçus de l’entreprise. L’API expose le même objet dans `jobs[].receipt` sur `GET /api/v1/jobs?company=example`. Les horodatages sont exprimés en secondes Unix. `requested_ticks` décrit la durée demandée par cycle et `ticks_run` le nombre total de ticks effectués. `tokens_used` additionne la consommation imputée par le moteur sur les cycles. `model_modes` décrit les configurations rencontrées pendant l’exécution. Il ne prouve pas qu’un fournisseur précis a répondu. `end_reason` décrit l’issue observée sur le dernier cycle. Les valeurs inconnues des anciens runs sont représentées par `null`.

Le reçu contient des métadonnées d’exécution. Les résultats d’agents, les sources et les décisions seront reliés à ces exécutions dans les lots suivants.

### Vérifier le contrat

```bash
python -m pytest -q tests/test_durable_jobs.py tests/test_orchestrator.py tests/test_readiness.py
```

Le parcours d’intégration lance l’entreprise d’exemple en simulation depuis le terminal. Il compare ensuite les reçus du terminal et du serveur HTTP local. Il couvre un ancien run interrompu, les mesures manquantes et l’isolation par entreprise.

La revue des pages générées utilise un profil navigateur temporaire par capture. Une page locale absente produit une erreur explicite, ce qui évite de transmettre une capture de la page d’erreur au modèle chargé de la revue.

## Parcours vérifiés

| Parcours | Accès | Comportement vérifié |
| --- | --- | --- |
| Découverte | **Vue d’ensemble → Essayer le parcours guidé** | Création d’une société fictive dans l’atelier, cycle déterministe, décision, reprise après rechargement et rejeu. La progression se trouve dans SQLite, dans un emplacement distinct des sociétés d’exploitation. |
| Livrable | **Documents → Lire ce que voient les agents → Créer une synthèse locale** | Chaque synthèse garde le chemin et l’empreinte SHA-256 du texte extrait qu’elle a utilisé. Les homonymes et les versions successives sont distincts. Limite de 6 000 caractères extraits par source. Une réponse hors contrat apparaît en échec. |
| Processus | **Documents → Processus de relecture** | Choix d’une synthèse exacte, approbation ou refus, reprise depuis SQLite, puis finalisation et export JSON. Le reçu final conserve la référence choisie et la date de relecture. Une requête répétée après la finalisation retrouve le même état après rechargement. |
| Évaluation | **Fournisseurs → Évaluation des synthèses** | Les exemples fictifs testent le contrat. Le contrôle local utilise une note synthétique et mesure la structure ainsi que la présence de deux faits attendus. Les rapports distinguent les deux modes. Une sauvegarde de test a restauré une relecture en cours, sa source et le rapport. |

```bash
corparius evaluate
corparius evaluate --mode local
```

Le deuxième mode nécessite une instance Ollama joignable et la simulation désactivée. Les rapports sont conservés dans le journal local.

## Vérification d’une distribution

Utiliser une installation de recette avec son propre dossier de données et la simulation activée. La vérification crée une société fictive et utilise une source synthétique. Elle couvre le démarrage de la console, ses modules chargés à la demande, le parcours guidé, la synthèse, la relecture et l’évaluation.

```bash
python packaging/smoke_distribution.py --port 8600
```

Pour une mise à niveau, partir d’un profil créé par le paquet précédent et fournir l’identifiant d’une exécution avec `--previous-run`. Le script vérifie sa présence avant de jouer les nouveaux parcours. Les contrôles CI réutilisent ce script pour le paquet Python, les binaires autonomes et l’image Docker.

Le 9 décembre 2026, la recette a réussi sur Windows et Ubuntu WSL, à partir du paquet Python et des binaires autonomes. Chaque essai a retrouvé un run créé avec le paquet précédent du chantier. GitHub Actions teste également l’image Docker et le lancement de l’application autonome sur macOS 15, sur Apple Silicon et Intel. Sur ce poste, le contrôle du modèle local a signalé Ollama indisponible.

### Contrôles de la console et du moteur

Le navigateur, le terminal et MCP réservent les lancements dans le même journal SQLite. Un seul démarrage concurrent peut réserver une exécution pour une société. Une requête répétée avec la même clé reçoit l’identifiant du run d’origine. La console réinitialise les panneaux à chaque changement de société.

Le moteur applique la cadence des rôles, la disponibilité des outils, le budget et la validation humaine. Une approbation ponctuelle couvre le brouillon complet. L’opérateur peut la révoquer jusqu’à sa consommation avant l’exécution. Le chat peut orienter l’opérateur vers la décision à prendre. L’approbation se fait par le panneau dédié ou la commande explicite. L’exploitation utilise une instance serveur par base SQLite.
