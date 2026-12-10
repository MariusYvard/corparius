# Persistance des données

Corparius conserve l’état d’exploitation dans **SQLite**, les documents et configurations d’entreprise dans le **système de fichiers**, et la clé maîtresse dans la **configuration de démarrage**. Ce découpage permet de redémarrer le serveur sur les mêmes données et de relire les décisions, tout en gardant les fichiers métier accessibles sur disque. La topologie de référence est une installation locale avec un serveur propriétaire des exécutions. [Vue d’ensemble](architecture.md) · [Décision SQLite](adr/0003-wal-et-son-echec-avale.md)

## 1. Emplacements et responsabilités

```mermaid
flowchart TB
    subgraph home["Racine utilisateur · CORP_HOME"]
        companies["companies/&lt;slug&gt;/<br/>company.yaml, documents, skills"]
        env[".env<br/>configuration de démarrage"]
        backups[("backups/<br/>archives exportées")]
    end

    subgraph data["Répertoire de données · CORP_DATA_PATH"]
        db[("corparius.sqlite<br/>état et historique")]
        wal["Fichiers WAL et SHM<br/>lorsqu’ils existent"]
        sites["sites/<br/>sites générés dans ce répertoire"]
    end

    boot["Environnement du processus<br/>ou fichier de clé"]
    service["Serveur Corparius"]
    service -->|"Travaille sur"| companies
    service -->|"Lit et écrit"| db
    service -->|"Génère"| sites
    env -->|"Configure"| service
    boot -->|"Fournit la clé maîtresse"| service
    db --- wal
    db -->|"Instantané SQLite"| backups
    companies -->|"Copie des fichiers"| backups
    env -->|"Copie avec masquage par défaut"| backups
```

| Donnée | Stockage | Responsabilité |
| --- | --- | --- |
| Entreprise et documents métier | `companies/<slug>/company.yaml` et `documents/` dans la racine utilisateur | La configuration d’entreprise décrit les agents et leurs paramètres. Le chargeur extrait le contenu des documents à la demande. |
| États, tâches et mémoire | Tables `state`, `tasks` et `memory` | L’application retrouve l’avancement et les informations métier à la réouverture de la base. |
| Exécutions et activité | Tables `jobs`, `actions`, `token_usage` | `jobs` porte le cycle de vie et le résultat. Les journaux d’actions et d’usage portent la télémétrie métier. |
| Autorisations | Tables `approvals` et `rules` | Les demandes d’approbation et les règles réutilisables ont leurs propres enregistrements. |
| Paramètres et accès | Tables `settings` et `clients` | Les paramètres applicatifs peuvent être sauvegardés depuis la console. L’authentification locale conserve les empreintes des jetons clients. |
| Clé maîtresse | Environnement ou fichier de clé hors des répertoires gérés par Corparius pour les clés LLM saisies dans la console | Une clé LLM enregistrée dans SQLite est chiffrée et exige cette clé maîtresse externe. Le mode historique des autres secrets peut aussi lire la clé maîtresse dans `.env`. |

`CORP_HOME` désigne la racine utilisateur. `CORP_DATA_PATH` peut pointer vers un répertoire indépendant. Pour un binaire ou un paquet installé, les valeurs par défaut utilisent le répertoire utilisateur de la plateforme. Depuis un checkout, la racine utilisateur est le dépôt et le chemin de données par défaut est `./data` relatif au répertoire courant. [Chemins](../corparius/kernel/paths.py) · [Documents](../corparius/documents.py) · [Schéma SQLite](../corparius/store/schema.py) · [Migration des clés](securite.md#secrets-au-repos)

## 2. Modèle et transactions

```mermaid
flowchart LR
    company["Slug de l’entreprise<br/>provenant du fichier YAML"]
    subgraph db["SQLite"]
        jobs[("jobs<br/>id, kind, company, state")]
        journal[("actions et token_usage")]
        approval[("approvals et rules")]
        memory[("state, tasks et memory")]
        index["Index unique sur<br/>idempotency_key renseignée"]
    end
    company -.->|"company"| jobs
    company -.->|"company"| journal
    company -.->|"company"| approval
    company -.->|"company"| memory
    index -->|"Déduplique la réservation"| jobs
    jobs -->|"params et result en JSON"| checkpoint["Paramètres, résultats et checkpoints"]
```

Les liens par slug sont des associations applicatives. Les références dans les champs JSON sont résolues par les services métier. Des jobs propres à l’installation ou à l’atelier peuvent exister sans entreprise. Au démarrage, `Store` applique les migrations selon `PRAGMA user_version`. [Schéma et migrations](../corparius/store/schema.py) · [Store](../corparius/store/__init__.py)

```mermaid
sequenceDiagram
    participant A as Service de runs
    participant S as Store
    participant D as SQLite

    A->>S: Réserver le job avec sa clé
    S->>D: Lire la clé puis réserver
    alt Nouvelle réservation
        D-->>S: Commit du job running
        S-->>A: Démarrer l’exécution
        A->>S: Enregistrer le résultat final
        S->>D: UPDATE si le job est encore running
        D-->>S: Commit de la transition
    else Clé déjà utilisée
        S->>D: Lire le job de cette clé
        S-->>A: Retourner le job existant
    else Cycle déjà en cours pour cette entreprise
        S-->>A: Retourner le job actif
    end
```

- **Écriture.** Chaque `Store` sérialise l’accès à sa connexion au sein du processus avec un verrou réentrant. SQLite arbitre les verrous entre connexions. Le code demande WAL et `synchronous=NORMAL` et fixe un délai d’attente de 5 secondes sur un verrou SQLite. En WAL avec `NORMAL`, un commit récent peut être perdu lors d’une coupure électrique ou d’un crash système. [Configuration du Store](../corparius/store/__init__.py) · [Garantie SQLite](https://www.sqlite.org/pragma.html#pragma_synchronous)
- **Lecture de configuration.** Une connexion SQLite en lecture seule met en cache les paramètres et invalide ce cache via `PRAGMA data_version` ou lorsque la clé maîtresse change. La priorité ordinaire est environnement, SQLite, `.env`, valeur par défaut. Les paramètres de démarrage, dont le chemin de données, se résolvent hors de SQLite. [Résolution de configuration](../corparius/config/cfg.py) · [Lecture du Store](../corparius/config/store_layer.py)
- **Mise à jour des checkpoints.** L’atelier utilise une comparaison avec le résultat attendu avant de remplacer le JSON d’un job terminé. Si une autre écriture a déjà modifié le résultat, la comparaison échoue et préserve cette écriture. [Opérations sur les jobs](../corparius/store/jobs.py)

## 3. Sauvegarde et restauration

L’export produit une archive ZIP. La copie de la base passe par `sqlite3.Connection.backup`, qui capture un instantané cohérent de SQLite pendant son utilisation. Les répertoires de données et d’entreprises sont parcourus séparément. Si des fichiers changent pendant l’export, SQLite et les fichiers peuvent donc représenter des instants différents. [Code d’export](../corparius/backup.py) · [API SQLite Backup](https://www.sqlite.org/backup.html)

Par défaut, le code masque dans la copie les paramètres reconnus comme secrets et encore en clair, conserve le texte chiffré existant et protège les entrées de démarrage reconnues dans le `.env` archivé. L’option `--with-secrets` conserve les valeurs présentes. Le déchiffrement des données exportées dépend de la disponibilité de la clé maîtresse d’origine. Ce masquage cible les paramètres connus et les entrées marquées comme secrètes. [Code de sauvegarde](../corparius/backup.py) · [Chiffrement](../corparius/config/secretbox.py)

La restauration locale inspecte l’archive, sauvegarde par défaut ce qu’elle s’apprête à remplacer, puis prépare les fichiers dans un répertoire temporaire. Elle remet en place les entreprises présentes dans l’archive et la base, puis fusionne les valeurs non masquées de `.env`. Le code tente de rétablir les éléments préexistants mis de côté si le remplacement échoue. Les autres fichiers de données inclus dans le ZIP, comme les sites sous `CORP_DATA_PATH`, sont disponibles dans l’archive pour une récupération manuelle. [Code de restauration](../corparius/backup.py) · [Tests de restauration](../tests/test_restore.py)

| Incident | Comportement observable |
| --- | --- |
| Le processus s’arrête pendant un cycle | Au redémarrage du serveur, un job encore `running` et associé à l’ancien propriétaire passe en `interrupted`. L’exploitant peut lire cet état et décider de relancer. |
| Le destinataire simulé valide l’effet, puis la réponse se perd | L’atelier rejoue avec la même clé et relit le reçu déjà persisté. Les deux écritures sont des transactions distinctes dans la même base. La garantie démontrée couvre ce destinataire simulé. |
| La clé maîtresse a changé ou a disparu | Pour relire les valeurs chiffrées d’une sauvegarde, il faut la clé d’origine. Les valeurs historiques masquées à l’export doivent être ressaisies. |
| La base doit être remplacée | Une archive permet de revenir à l’état sauvegardé. Le point de récupération dépend de la dernière archive disponible et des données qu’elle couvre. |

Les tests ciblés couvrent la concurrence d’écriture, la prise en compte d’un commit par le lecteur de configuration, les migrations de jobs, l’export, la restauration et l’arrêt forcé du destinataire simulé. [Concurrence](../tests/test_store_concurrency.py) · [Configuration](../tests/test_store_layer.py) · [Jobs](../tests/test_durable_jobs.py) · [Sauvegarde](../tests/test_backup.py) · [Atelier](../tests/test_showcase.py)
