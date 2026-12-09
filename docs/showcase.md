# Réclamation fictive et reprise d’un envoi

Le dossier A-104 concerne un article manquant dans un colis fictif. L’atelier
fait passer une réponse simulée par la chaîne LangChain de Corparius, puis le
contrat de sortie qui prépare le texte à relire. Le cas utilise ses propres
entrées et ne crée aucune entreprise d’exploitation. L’inférence et le
destinataire sont simulés. Aucune clé API ni adresse réelle n’est nécessaire.

![Console après la récupération de la confirmation](screenshots/showcase-reprise.png)

[Exemple de reçu exporté après la reprise](showcase-receipt.json)

## Démonstration en trois minutes

Depuis le dépôt, avec Node et les dépendances Python de Corparius installées

```bash
npm ci --prefix web
npm run build --prefix web
python -m corparius ui --host 127.0.0.1 --port 8600
```

1. Ouvrir [la démonstration locale](http://127.0.0.1:8600/?showcase=1). Le lien
   est également dans la Vue d’ensemble de la console.
2. Ouvrir le dossier et comparer la réponse à la source figée dans le journal.
3. Approuver le brouillon, puis choisir **Simuler la perte de confirmation**.
   Le destinataire a accepté l’effet. Le journal de l’émetteur s’arrête encore
   à l’intention d’envoi.
4. Recharger la page, choisir **Reprendre et confirmer**, puis exporter le reçu.
   La dernière étape retrouve l’acceptation enregistrée par le destinataire.
5. Pour comparer, ouvrir un nouveau dossier et choisir **Envoyer en simulation**
   après approbation. La dernière étape enregistre alors une confirmation directe.

Avec le reçu téléchargé, exécuter depuis le dépôt

```bash
python -m corparius.app.showcase corparius-showcase-IDENTIFIANT.json
```

Les étapes du journal sont chaînées par SHA-256. Le vérificateur contrôle
l’ordre des transitions, les empreintes de la source et du brouillon, et le
rattachement de la confirmation à l’intention d’envoi. La vérification est
locale. Elle détecte les incohérences d’un export. Pour vérifier l’authenticité
face à une personne qui pourrait réécrire le journal entier, il faudrait
conserver son empreinte finale dans un emplacement indépendant et de confiance.

## Ce que garantit la reprise

```mermaid
sequenceDiagram
    participant O as Opérateur
    participant C as Corparius
    participant D as Destinataire simulé
    O->>C: Approuve l’empreinte du brouillon
    C->>C: Enregistre l’approbation et l’intention en une transaction
    C->>D: Demande l’envoi avec une clé d’idempotence
    D->>D: Enregistre un reçu unique
    Note over C,D: Le processus peut s’arrêter à cet endroit
    O->>C: Redemande la confirmation
    C->>D: Rejoue la même clé
    D-->>C: Renvoie le reçu d’origine
    C->>C: Confirme par mise à jour conditionnelle du checkpoint
```

L’approbation et l’intention sont enregistrées ensemble dans le checkpoint
versionné. La clé de livraison associe l’identifiant du run et l’empreinte
du brouillon. Une révision obsolète ou une empreinte différente ne permet
pas d’approuver une réponse. Une demande refusée n’ouvre aucune livraison.

Le destinataire possède son propre enregistrement et sa propre transaction
dans la même base SQLite. L’index unique des jobs lui permet de reconnaître
une demande déjà acceptée, y compris si deux processus tentent la même
livraison. La confirmation côté émetteur compare le checkpoint attendu avant
d’écrire. Ce scénario démontre l’idempotence d’un destinataire qui mémorise
la clé. Un fournisseur réel devrait exposer le même contrat avant de brancher
un effet irréversible sur cette reprise.

## Recette reproductible

```bash
python -m pytest -q tests/test_showcase.py
```

Le test de panne arrête réellement un sous-processus après la transaction du
destinataire et avant l’écriture de sa confirmation. Un nouveau processus
retrouve un seul reçu. La recette couvre aussi deux écritures concurrentes,
une approbation refusée, un brouillon modifié et une requête HTTP dont la
confirmation est perdue. Le rapport est un contrôle fonctionnel de l’atelier,
à distinguer d’un benchmark de qualité sur des modèles réels.
