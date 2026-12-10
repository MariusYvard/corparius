# Workflows métier versionnés

Corparius fournit deux processus de démonstration exécutés par le même moteur. Une réclamation de colis passe par un brouillon produit via LangChain avec un modèle simulé, une validation humaine et un envoi simulé. Une revue de devis applique un contrôle déterministe et produit un dossier de transmission après validation. La console les propose dans la vue d’ensemble d’une entreprise.

```mermaid
flowchart LR
    ui["Console / SDK"]
    runtime["Moteur de workflows"]
    actor["Opérateur et valideur"]
    registry["Catalogue · nom + version"]
    sqlite[("SQLite · sources et checkpoints")]
    simulated[("Registre du destinataire simulé")]
    ui -->|"Publier une source ou exécuter une étape"| runtime
    registry -->|"Plan et contrats des étapes"| runtime
    runtime -->|"Lire la version exacte ou publier le checkpoint"| sqlite
    actor -->|"Approuver une sortie par empreinte"| runtime
    runtime -->|"Accepter une clé stable"| simulated
    simulated -->|"Relire le reçu sur reprise"| runtime
```

## Exécution et récupération

1. Un dépôt de source renvoie un identifiant par entreprise, nom et empreinte de contenu. Une nouvelle version a un nouvel identifiant.
2. Le lancement fige le plan, son empreinte et les entrées dans le job. Avec une clé d’idempotence, une requête répétée renvoie le même job. Une réutilisation de la clé avec des paramètres différents est refusée.
3. Chaque commande avance d’une seule étape. La sortie validée est enregistrée avec les empreintes des entrées et de la sortie. Une comparaison atomique du checkpoint courant départage les tentatives concurrentes. Les transformations doivent pouvoir être recalculées si le processus s’arrête avant leur commit.
4. Si l’étape attend une validation, l’approbation porte sur la version du checkpoint et l’empreinte de sa sortie. La décision conserve l’identité qui a validé.
5. Le destinataire simulé enregistre son reçu dans une transaction distincte dans la même base. Si le serveur s’arrête avant le checkpoint du workflow, la reprise retrouve ce reçu avec la même clé et achève le checkpoint. Le test arrête un vrai processus entre les deux commits.

Une exécution épingle le descripteur du workflow. Lorsque la logique d’une étape change, le développeur publie une nouvelle version du workflow et conserve l’implémentation précédente tant qu’elle doit être relue. Les empreintes servent à vérifier l’intégrité des entrées et sorties. Le chapitre [Persistance](persistance.md) précise les frontières de l’installation et la stratégie de sauvegarde. [Moteur](../corparius/app/workflows.py) · [Test de reprise](../tests/test_business_workflows.py)

Le job SQLite constitue un enregistrement de checkpoint. L’état que voit l’opérateur se trouve dans son résultat et progresse entre les commandes, y compris quand une validation attend plusieurs jours. L’ordonnanceur des cycles autonomes conserve son propre cycle de vie.

## Accès par entreprise

Pour activer les accès partagés, l’exploitant configure `CORP_UI_TOKEN`, puis attribue des identités distinctes au projet. Dans Corparius, l’entreprise identifiée par son slug est le périmètre du projet.

```bash
corparius pair --name "Dépôt des dossiers" --company example --workflow-role operator
corparius pair --name "Validation métier" --company example --workflow-role reviewer
corparius clients
corparius revoke --id ID_DU_CLIENT
```

| Rôle | Droits sur l’entreprise assignée |
| --- | --- |
| `viewer` | Consulter le catalogue, les exécutions et leurs sources. |
| `operator` | Consulter, déposer des sources, lancer et avancer les exécutions. |
| `reviewer` | Consulter, approuver ou refuser la sortie d’une étape. |

Les identités de workflow utilisent un jeton distinct, ne passent que par l’API de workflows et sont refusées sur les autres routes protégées. Les clients d’installation et l’opérateur partagé conservent leurs droits d’administration existants. La recette vérifie deux entreprises, la séparation entre opérateur et valideur, le refus sur les autres routes et la révocation. Elle utilise des identités locales. [Test d’accès](../tests/test_workflow_access.py)

## Recette reproductible

### Dossier portfolio

Depuis la racine du dépôt avec les dépendances installées, lancer
`python -m examples.portfolio_case`.
Le scénario utilise un formulaire et un destinataire fictifs. L’agent de
qualification transmet à l’agent de réponse deux champs contrôlés par les
contrats du SDK. La provenance du dossier apparaît dans les reçus de chaque
étape, qui incluent l’identité de l’agent, l’empreinte du contrat et les
empreintes des champs transmis.

```mermaid
sequenceDiagram
    participant F as Formulaire fictif
    participant W as Workflow et base SQLite
    participant A as Deux agents métier
    participant H as Personne qui approuve
    participant R as Destinataire simulé et base distincte
    F->>W: Même événement livré deux fois
    W-->>F: Même identifiant de workflow
    W->>A: Qualifier puis préparer le message
    A-->>W: Champs typés et destination
    W->>H: Demande liée au plan et au checkpoint
    H-->>W: Approbation et identité
    W->>R: Accepter avec clé d’idempotence
    R-->>W: Reçu persistant
    Note over W: Arrêt du processus avant le checkpoint
    W->>R: Reprise avec la même clé
    R-->>W: Reçu existant
    Note over W: Checkpoint final publié
```

Le scénario s’arrête avec le code 73 après le commit du destinataire, dans
une seconde base SQLite. Après redémarrage, la même clé retrouve le reçu et
le workflow termine sans deuxième acceptation. La décision porte sur le
plan figé, l’exécution, le numéro du checkpoint, le brouillon, l’opération,
la destination et ses arguments. Une ancienne décision ne peut pas être
réutilisée pour une autre destination. Le destinataire simulé accepte
uniquement des adresses sous `example.invalid`.

Dans la console, **Dossier de démonstration** crée un événement et **Rejouer
l’événement du formulaire** restitue son exécution. La CLI
`corparius workflow-show --company <entreprise> <run-id>` et le SDK
`WorkflowClient.read` relisent le même reçu. L’option `--directory` de
l’exemple conserve les deux bases dans un nouveau dossier. Pour lire ces
preuves en CLI, sélectionner ce dossier via `CORP_DATA_PATH` et passer
`--company demo`. L’exemple automatisé couvre un arrêt de processus. Les
garanties d’un service externe dépendent de son propre contrat d’idempotence.

```bash
corparius evaluate --mode workflow-fixture
python -m pytest -q tests/test_business_workflows.py tests/test_workflow_evaluation.py tests/test_workflow_access.py tests/test_sdk.py
```

Le jeu de données versionné vérifie les validations et refus des deux workflows. Le score minimal est fixé dans le corpus. Le rapport conserve son empreinte et le résultat de chaque cas. Le test qui exerce ce seuil fait partie de la suite CI. Le mode `evaluate --mode local` reste une sonde séparée du contrat de synthèse sur un modèle réellement configuré. [Corpus](../corparius/workflow-evaluation-v1.json) · [SDK](sdk.md)
