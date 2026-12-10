# SDK Python de Corparius

Le SDK est livré avec le paquet `corparius`. Il couvre l’écriture de modules métier, la composition de plans, le test local et le pilotage du moteur embarqué par HTTP. La surface publique est `corparius.sdk` et le manifeste annonce `SDK_VERSION = 1`.

| Objet | Usage |
| --- | --- |
| `Module` | Décrire une transformation, les champs JSON de premier niveau et leurs types. `manifest` expose les schémas JSON. `invoke` valide les entrées et sorties. |
| `Step`, `StepOutput`, `Workflow` | Composer un plan ordonné, déclarer les dépendances, les sorties et les validations. Un résultat de modèle peut joindre fournisseur, nom, usage et tentatives. |
| `test_module` | Exécuter un module sur des données de test et vérifier la stabilité du résultat attendu. |
| `PluginAPI.register_workflow` | Enregistrer un plan par nom et version via le chargeur d’extensions. Un doublon est refusé. |
| `WorkflowClient` | Consulter le catalogue, publier et relire une source, lancer une exécution, reprendre par étape et consigner une décision. |
| `WorkflowClientError` | Lire le code HTTP et le code d’erreur métier, notamment `conflict` sur un checkpoint périmé. |

## Créer un module et le tester

```python
from corparius.sdk import Module, test_module

total = Module(
    name="total-review",
    version=1,
    inputs=(("total_cents", "integer"),),
    outputs=(("summary", "object"),),
    run=lambda values: {"summary": {"amount_cents": values["total_cents"]}},
)

test_module(total, {"total_cents": 40000}, {"summary": {"amount_cents": 40000}})


def register(api):
    api.register_workflow(total.workflow(approval=True))
```

`total.step()` réutilise le même module dans un workflow composite. Les champs produits par une étape peuvent être consommés par les suivantes. Le plan refuse les dépendances inconnues et la réécriture implicite d’une sortie. Un changement de comportement ou de contrat se publie sous une nouvelle version.

Le [paquet exemple installable](../packaging/workflow-example/pyproject.toml) fournit un point d’entrée `corparius.plugins` et s’installe avec `python -m pip install ./packaging/workflow-example`. Dans une installation de développement, le chargeur peut l’activer avec `CORP_PLUGINS_ENABLED=true`, `CORP_PLUGINS=invoice-review-example` et `CORP_PLUGINS_ALLOW_UNVERIFIED=true` suivi d’un redémarrage. Le chargement Python fait confiance au paquet installé et s’exécute dans le processus hôte. Les déclarations du SDK constituent un contrat de données et de comportement, pas un bac à sable.

## Piloter l’API

### Événements et conformité des connecteurs

`WorkflowEvent` transporte une source, un identifiant stable et un objet JSON.
`WorkflowClient.receive_event` transmet cette enveloppe à un workflow versionné
dont l’unique entrée est `source`. Le serveur publie le checkpoint initial et
l’identifiant de l’événement dans la même insertion SQLite. Une même identité
`(entreprise, source, événement)` avec les mêmes données et le même plan renvoie
le workflow existant et son état courant. Un changement de charge ou de plan
renvoie HTTP 409. Les identifiants sont locaux à l’entreprise.

```python
from corparius.sdk import WorkflowClient, WorkflowEvent, check_event_connector


def verify(url: str, operator_token: str, test_company: str) -> dict[str, str]:
    client = WorkflowClient(url, operator_token)

    def submit(event: WorkflowEvent):
        return client.receive_event(test_company, "complaint", 1, event)

    return check_event_connector(submit)
```

`check_event_connector` crée trois workflows prêts à exécuter dans une entreprise
de test. Il vérifie la livraison hors ordre, le doublon, le rattrapage d’un
événement manquant par `reconcile_events` et le conflit sur contenu modifié.
`reconcile_events(submit, snapshot)` relit un instantané fourni par le
connecteur. En cas d’interruption, relire la même source réutilise les
exécutions déjà reçues. Le connecteur reste responsable du curseur de la
source, de sa vérification et de l’ordre métier éventuel entre versions d’un
même dossier. Le serveur ne planifie pas l’avancement des workflows reçus.

```python
import os

from corparius.sdk import WorkflowClient

client = WorkflowClient("http://127.0.0.1:8600", os.environ["CORP_WORKFLOW_TOKEN"])
source = client.save_source("example", "parcel", {"reference": "A-104"})
run = client.start(
    "example",
    "complaint",
    1,
    {},
    idempotency_key="case-A-104",
    source_id=source["id"],
)
checkpoint = client.advance(run)
print(checkpoint["state"])
```

Après vérification du brouillon, une personne disposant d’une identité de validation peut appeler `client.decide(checkpoint, "approve")`. Un client d’exécution peut ensuite relire l’état et avancer. Le client exige HTTPS hors boucle locale, bloque les redirections et laisse au programme appelant les décisions de réessai. Après un délai d’attente au lancement, le programme peut resoumettre la même requête avec la même clé. Pour une transition, il relit le checkpoint avant de réessayer.

L’API utilise `/api/v1/workflows`. Le champ `company` est obligatoire dans la requête GET ou le corps POST selon la méthode.

| Méthode | Sélection ou action | Données attendues |
| --- | --- | --- |
| GET | Catalogue et exécutions récentes | `company` |
| GET | Exécution ou source précise | `id` ou `source_id` |
| POST | `record-source` | `name`, `content` |
| POST | `start` | `name`, `version` du plan, `inputs`, `source_id` si la source est déjà enregistrée, en-tête `Idempotency-Key` |
| POST | `advance` | `id`, `version` du checkpoint |
| POST | `approve` ou `reject` | `id`, `version` du checkpoint, `output_sha256` |

Une transition périmée renvoie `409 conflict`. Un jeton de workflow invalide ou révoqué renvoie `401 unauthenticated`. Les actions hors du rôle ou de l’entreprise attribuée renvoient `403 forbidden`.

[Implémentation](../corparius/sdk.py) · [Client HTTP](../corparius/sdk_client.py) · [Tests SDK](../tests/test_sdk.py) · [Contrats du runtime](workflows.md)
