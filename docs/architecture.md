# Architecture de Corparius

Corparius est un moteur agentique local avec une console opérateur, une CLI et un serveur MCP. Le moteur Python planifie les rôles, choisit les outils et applique les permissions. Les modèles produisent des brouillons ou des données que le code valide. SQLite conserve l'état de travail et les reçus.

Ce dossier décrit la branche `feat/portfolio-showcase`, bâtie sur `v0.6.1`. Le parcours de réclamation et sa reprise appartiennent à cette branche.

- [Contexte et frontières](#1-contexte-et-frontières)
- [Composants et points d’entrée](#2-composants-et-points-dentrée)
- [Exécution d’un agent](#3-exécution-dun-agent)
- [Persistance et reprise](#4-persistance-et-reprise)
- [Accès et secrets](#5-accès-et-secrets)
- [Déploiement et CI](#6-déploiement-et-ci)
- [Décisions, limites et preuves](#7-décisions-limites-et-preuves)

## 1. Contexte et frontières

```mermaid
flowchart LR
    operator(["Opérateur"])
    client(["Client MCP local"])
    providers["Fournisseurs LLM cloud"]
    integrations["Services métier configurés"]
    subgraph machine["Poste ou hôte Corparius"]
        system["Corparius<br/>Moteur et console d'exploitation"]
        data[("SQLite et fichiers")]
        local["Ollama facultatif"]
    end
    operator -->|"Navigateur ou terminal"| system
    client -->|"MCP sur stdio"| system
    system -->|"État, documents, décisions"| data
    system -->|"Inférence locale si configurée"| local
    system -.->|"Contexte nécessaire à la requête"| providers
    system -.->|"Actions selon permissions"| integrations
```

La simulation peut fonctionner sans modèle ni clé. Ollama exécute les modèles locaux configurés. Les appels cloud et les intégrations métier suivent la configuration de l'installation. Quand un fournisseur externe est utilisé, il reçoit le contexte requis par l'appel. [Fournisseurs](llm-providers.md) · [Intégrations](integrations.md)

## 2. Composants et points d’entrée

```mermaid
flowchart TB
    browser["Console Svelte"]
    http["API HTTP Python<br/>routes, authentification"]
    cli["CLI Python"]
    mcp["Serveur MCP stdio"]
    app["Services applicatifs<br/>runs, synthèses, relecture, réglages"]
    engine["Moteur métier<br/>Runtime, rôles, exécuteur"]
    rules["Permissions, budget<br/>et validation humaine"]
    chain["LangChain Core<br/>chaîne d'inférence"]
    router["HybridRouter<br/>adaptateurs modèles"]
    effects["Outils et adaptateurs métier"]
    store["Façade Store"]
    sqlite[("SQLite")]
    files[("Documents et fichiers d'entreprise")]

    browser -->|"JSON API v1"| http
    http --> app
    cli --> app
    mcp --> app
    app --> engine
    app --> store
    app --> files
    engine --> rules
    engine --> chain
    chain --> router
    rules -->|"Effet autorisé"| effects
    engine -->|"Actions et consommation"| store
    effects --> files
    store --> sqlite
```

La console passe par les routes versionnées. La CLI et MCP sont des points d'entrée Python distincts. Pour les lancements, les trois surfaces partagent le contrat du service applicatif et la même base. Le serveur HTTP peut exécuter un run en arrière-plan. Le chemin CLI exécute le run au premier plan. La console vérifie la version d'API et les capacités via `/api/v1/meta`, puis utilise les ETags pour revalider ses lectures.

| Responsabilité | Repères dans le dépôt |
| --- | --- |
| Console et client HTTP | [App.svelte](../web/src/App.svelte), [api.js](../web/src/api.js) |
| Route, commande et transport MCP | [routes.py](../corparius/api/routes.py), [cli](../corparius/cli/), [mcp_server.py](../corparius/mcp_server.py) |
| Réservation, cycle et reçus | [app/runs.py](../corparius/app/runs.py), [store/jobs.py](../corparius/store/jobs.py) |
| Rôles, cadence et outils | [roster.py](../corparius/roster.py), [orchestrator.py](../corparius/orchestrator.py), [agents.py](../corparius/agents.py) |
| Modèles et validation | [providers/chains.py](../corparius/providers/chains.py), [providers/llm.py](../corparius/providers/llm.py), [structured.py](../corparius/structured.py) |

Ce schéma montre les échanges à l'exécution. Les [règles d'import du code](architecture-code.md) font l'objet d'un [test statique](../tests/test_layers.py).

## 3. Exécution d’un agent

```mermaid
sequenceDiagram
    actor U as Opérateur
    participant A as Entrée et service de runs
    participant S as Store SQLite
    participant R as Runtime et exécuteur
    participant L as Chaîne LangChain et routeur
    participant P as Politique et approbations
    participant T as Outil métier

    U->>A: Lancer un cycle pour une entreprise
    A->>S: Réserver un run
    S-->>A: Identifiant du run ou réservation existante
    A->>R: Exécuter le run réservé
    loop Ticks et rôles dus
        R->>P: Vérifier budget et règle de l'outil
        opt Brouillon nécessaire
            R->>L: Messages système et contexte métier
            L-->>R: Réponse, fournisseur, consommation
            R->>R: Valider la sortie et vérifier les limites
        end
        alt Effet autorisé ou décision ponctuelle consommée
            R->>T: Exécuter l'action
            T-->>R: Résultat de l'outil
        else Validation humaine requise
            R->>S: Enregistrer la demande pour le brouillon
            U->>A: Approuver ou refuser explicitement
            A->>S: Enregistrer la décision
            Note over R,S: La décision est relue lors d'une tentative compatible
        else Refus par la politique
            R->>S: Enregistrer le refus
        end
        R->>S: Historique et consommation
    end
    R-->>A: Bilan du cycle
    A->>S: Enregistrer la fin et le reçu
```

Le catalogue définit les dix rôles et leurs playbooks. L'ordonnanceur sélectionne les rôles dus à chaque tick selon leur cadence, les tâches disponibles et l'état de l'entreprise. L'exécuteur garde le choix des outils, le budget et les garde-fous de répétition.

LangChain Core compose les messages et appelle le routeur Corparius. Le routeur garde les paliers, le modèle épinglé par rôle et la stratégie de repli. Le code valide les réponses structurées et comptabilise chaque tentative utilisée pour les corriger. Le traçage externe LangSmith est désactivé sur cette chaîne.

Pour une action qui exige un accord ponctuel, la demande porte sur l'outil, ses paramètres et l'empreinte du brouillon complet. Le store consomme cet accord avant l'effet. Cette règle borne la réutilisation de la décision. [Moteur de permissions](../corparius/config/permissions.py) · [Validation humaine](../corparius/hitl.py)

## 4. Persistance et reprise

Le dossier de persistance détaille les emplacements, les transactions SQLite et la procédure de récupération à partir d’une archive. [Persistance des données](persistance.md)

Le moteur métier versionné réutilise le store pour figer un plan et ses sources et pour enregistrer les résultats intermédiaires. Le SDK expose les contrats de composition et un client HTTP. [Workflows métier](workflows.md) · [SDK Python](sdk.md)

### Où vivent les données

```mermaid
flowchart LR
    company["Entreprise<br/>slug et company.yaml"]
    files[("Fichiers<br/>documents et configurations")]

    subgraph db["SQLite · schéma 22"]
        state[("state, tasks, memory<br/>état métier et horloge")]
        journal[("actions, token_usage<br/>activité et consommation")]
        approvals[("approvals, rules<br/>décisions et politiques")]
        jobs[("jobs<br/>cycles et checkpoints")]
        secure[("settings, clients<br/>configuration et appareils")]
    end

    company --> files
    company -.->|"Association logique par slug"| state
    company -.->|"Association logique par slug"| journal
    company -.->|"Association logique par slug"| approvals
    company -.->|"Association logique par slug"| jobs
    jobs -->|"params et result JSON"| data["Reçus de cycle, synthèses, relectures<br/>et envois simulés"]
```

Les flèches pointillées décrivent des associations logiques. Les jobs de niveau installation et ceux de l'atelier peuvent exister sans entreprise. Les services métier résolvent les références portées par les checkpoints JSON. [Schéma SQLite](../corparius/store/schema.py)

### États d’un run d’exploitation

```mermaid
stateDiagram-v2
    [*] --> running: réservation
    running --> done: cycle terminé
    running --> failed: erreur d'exécution
    running --> cancelled: arrêt pris en compte
    running --> interrupted: démarrage du serveur et propriétaire différent
    done --> [*]
    failed --> [*]
    cancelled --> [*]
    interrupted --> [*]
```

L'index unique partiel des clés d'idempotence déduplique les lancements HTTP qui fournissent une clé. La réservation vérifie aussi qu'aucun run de la même entreprise n'est actif. Le moteur consulte la demande d'annulation durable à ses points d'arrêt. Le serveur marque les anciens runs interrompus au démarrage à partir de leur jeton de propriété. Un run interrompu nécessite un nouveau lancement.

### Reprise d’un effet dans l’atelier de réclamation

```mermaid
sequenceDiagram
    actor U as Opérateur
    participant C as Service atelier
    participant O as Checkpoint
    participant D as Destinataire simulé

    U->>C: Approuver le brouillon et sa révision
    C->>O: Valider la révision et enregistrer l'intention
    O-->>C: Transaction validée
    U->>C: Déclencher l'envoi simulé
    C->>D: Accepter avec la clé d'idempotence
    D-->>C: Reçu durable
    Note over C,D: Panne après le commit du destinataire
    U->>C: Reprendre la confirmation
    C->>D: Présenter la même clé
    D-->>C: Reçu d'origine
    C->>O: Confirmer avec mise à jour conditionnelle
    C-->>U: Journal et reçu exportables
```

L'émetteur et le destinataire simulé utilisent deux transactions distinctes dans la même base. Le registre du destinataire déduplique l'acceptation. L'émetteur confirme seulement si le checkpoint attendu est toujours courant. L'étape métier de l'atelier se trouve dans le JSON du checkpoint, indépendamment de l'état technique du job. Un test arrête un sous-processus entre les deux commits, puis vérifie qu'un seul reçu existe après la reprise. Le journal exporté lie ses étapes par SHA-256. [Démo et vérification hors ligne](showcase.md) · [Reçu exporté](showcase-receipt.json)

## 5. Accès et secrets

```mermaid
flowchart LR
    device["Console ou appareil appairé"]
    http["Frontière HTTP<br/>Host, Origin, jeton et portée"]
    config["Service de configuration"]
    launcher["Environnement du lanceur<br/>ou fichier de secret monté"]
    crypto["Chiffrement et déchiffrement<br/>dans le processus Python"]
    sql[("SQLite<br/>clés LLM chiffrées")]
    adapter["Adaptateur fournisseur"]
    upstream["Fournisseur configuré"]

    device -->|"Écriture autorisée"| http
    http --> config
    config -->|"Clé fournie à l'enregistrement"| crypto
    launcher -->|"Clé maîtresse"| crypto
    crypto -->|"Écriture chiffrée"| sql
    sql -->|"Lecture du secret chiffré"| crypto
    crypto -->|"Valeur nécessaire à l'authentification"| adapter
    adapter -->|"Requête modèle authentifiée"| upstream
    config -->|"État de présence de la clé"| device
```

La console écoute sur la boucle locale par défaut. Un appareil peut être appairé avec une portée `read` ou `act`. L'API retrouve l'appareil par son identifiant et vérifie son jeton contre une empreinte salée en base. Les routes de mutation contrôlent aussi l'origine. Les droits HTTP et les permissions des outils du moteur restent deux contrôles distincts.

Les clés LLM saisies dans la console exigent une clé maîtresse fournie au démarrage. SQLite conserve les valeurs chiffrées avec Fernet et une clé dérivée par scrypt. La console indique qu'une clé est configurée. L'adaptateur doit pouvoir utiliser sa valeur dans le processus qui appelle le fournisseur. Les clés historiques de SQLite et les clés saisies manuellement dans `.env` suivent des chemins de migration distincts. [Sécurité et migration](securite.md#secrets-au-repos)

## 6. Déploiement et CI

```mermaid
flowchart TB
    source["Push ou pull request"]
    tag["Tag de version"]
    subgraph ci["Workflow CI"]
        suite["Matrice Linux, Windows et macOS<br/>tests, types et couverture"]
        package["Contrôles du paquet Python,<br/>du binaire Linux et de Docker"]
    end
    subgraph release["Workflow Release"]
        gate["Vérifier la version du tag<br/>et rejouer la suite"]
        build["Construire la console Vite<br/>et les binaires PyInstaller"]
        native["Démarrer sous Windows x64, Linux x64,<br/>macOS ARM et Intel"]
        docker["Construire, pousser puis<br/>tester l'image Docker sur GHCR"]
        github["Publier les binaires et SHA-256<br/>sur GitHub Releases"]
        pypi["Construire le paquet Python<br/>et publier sur PyPI"]
        gate --> build --> native --> github --> pypi
        gate --> docker --> github
    end
    install["Installation sur le poste ou dans un conteneur"]
    volume[("Données persistantes")]

    source --> suite
    source --> package
    tag --> gate
    github --> install
    pypi --> install
    docker --> install
    install --> volume
```

La CI teste le code et lance des installations de recette. Le workflow de release relance la suite sur le tag, construit l'image et les binaires natifs et vérifie que la console embarquée répond. GitHub reçoit les binaires et leurs empreintes SHA-256. Le même workflow publie aussi le paquet Python et l'image Docker. [CI](../.github/workflows/ci.yml) · [Release](../.github/workflows/release.yml) · [Test de distribution](../packaging/smoke_distribution.py)

En installation Python ou autonome, les données vont dans le dossier applicatif du système. `CORP_HOME` fixe la racine d'installation et `CORP_DATA_PATH` peut déplacer le store. Docker place le store dans un volume persistant. Compose publie le port de la console sur la boucle locale. Un accès distant demande une configuration explicite de l'authentification, des hôtes autorisés et du proxy TLS. [Installation](install.md) · [Déploiement](deploiement.md)

## 7. Décisions, limites et preuves

| Décision | Conséquence observable | Limite actuelle |
| --- | --- | --- |
| Orchestration dans le code Python | Les playbooks, permissions et budgets sont testables avec un fournisseur simulé. | Le périmètre exécuté dépend des outils et adaptateurs disponibles. |
| SQLite et transactions courtes | Une réservation ou une revue survit au rechargement. Le store sérialise ses accès par instance. | L'exploitation de référence utilise un serveur console par base. La détection des orphelins compare les propriétaires de processus. |
| Reçus et événements métier | L'opérateur peut lire l'issue d'un cycle et analyser l'atelier étape par étape. | Le reçu général expose des agrégats. Les modes configurés ne prouvent pas quel fournisseur a répondu à chaque appel. |
| Reprise idempotente dans l'atelier | Deux tentatives après un acquittement perdu retrouvent le même reçu simulé. | Un effet réel requiert le contrat d'idempotence du fournisseur et sa propre recette de panne. |

Les [décisions d'architecture](adr/) expliquent les choix de stockage, de séparation du code et de distribution. Pour une revue technique, ces tests donnent un point d'entrée reproductible.

| Preuve | Emplacement |
| --- | --- |
| Réservation, interruption et annulation | [tests/test_durable_jobs.py](../tests/test_durable_jobs.py) |
| Approbation liée au brouillon et à usage unique | [tests/test_hitl.py](../tests/test_hitl.py) |
| Panne après acceptation, concurrence et intégrité du reçu | [tests/test_showcase.py](../tests/test_showcase.py) |

```bash
python -m pytest -q tests/test_layers.py tests/test_durable_jobs.py tests/test_hitl.py tests/test_showcase.py
```
