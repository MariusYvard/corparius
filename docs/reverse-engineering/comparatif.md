# Comparatif

Positionnement de corparius face aux plateformes de référence. Les figures sur NanoCorp, Polsia, Uclic, OpenWorker, Hermes Agent et NOOA sont détaillées dans les fiches dédiées.

La [carte du marché 2026](carte-marche-2026.md) étend cette veille à 23 solutions et associe chaque observation publique à une recette proposée pour Corparius.

| Solution | Approche | Hébergement | Garde-fous et validation humaine | Souveraineté des données |
| --- | --- | --- | --- | --- |
| NanoCorp | création ex nihilo de micro-entreprises | SaaS hébergé | orchestrateur CEO, contrôle documenté limité | données chez le tiers |
| Polsia | exploitation autonome de bout en bout | SaaS hébergé | neuf agents, fiabilité contestée (1,8 sur 5) | données chez le tiers |
| Pancake | autonomisation d'entreprises existantes | connecté à la stack du client | dépend de la stack raccordée | selon la stack |
| Uclic | dispositifs d'acquisition sur mesure | mixte, agents Claude et n8n | défini par mission | selon le montage |
| OpenWorker | agent de bureau généraliste, livrables finis | auto-hébergé, clés de l'utilisateur | modes de permission, classes de risque, boîte de réception | totale, sauf la poignée de main OAuth |
| NOOA (NVIDIA labs) | une bibliothèque : l'agent est un objet Python, le modèle exécute du code | auto-hébergé, bibliothèque | validation AST et liste de modules interdits, insuffisantes de son propre aveu sans bac à sable OS | selon l'intégration |
| Hermes Agent | un agent très outillé, qui apprend de ses sessions | auto-hébergé, sept back-ends de terminal | approbation d'édition, compétences protégées, curateur qui archive sans effacer | totale, sauf les magasins de mémoire tiers |
| Carte du marché 2026 | panorama de 23 produits et bibliothèques | selon la solution | rôles, approbations et reprise documentés dans le panorama | selon les connecteurs et l’hébergement |
| corparius | création et exploitation locale | auto-hébergé | budget, boucle, coupe-circuit, validation humaine native | totale, local par défaut |

## Ce que corparius prend à chacun

De NanoCorp, le signal de récompense unique et la boucle d'agents planifiés, sans la dépendance à une plateforme tierce. De Polsia, le catalogue des rôles et leurs cadences décalées, mais avec des garde-fous en tête et un flux déterministe plutôt qu'une délégation dynamique. De Pancake, l'idée de se brancher sur la stack réelle, reprise via des outils remplaçables un par un. D'Uclic, l'ingénierie d'acquisition par signaux d'intention et l'inversion de persona, portées par l'agent de prospection. De NOOA, une seule chose et sa thèse centrale refusée : **le traçage ne doit pas être facultatif** — corparius produit déjà `ok`, `fell_back`, `attempts`, `source`, `errors` et douze appelants sur douze n'en lisent qu'un, ce qui a coûté 365 026 jetons une fois. Le « code as action » est le troisième refus de la même chose, après la boucle ReAct d'OpenWorker et le fork de Hermes : une porte humaine par classe de risque n'a de sens que si l'ensemble des effets possibles est fini et déclaré. De Hermes Agent, la **boucle d'apprentissage fermée** : un agent qui écrit ses propres compétences, la règle négative qui l'empêche de graver une panne passagère en croyance permanente, et surtout le curateur qui entretient la bibliothèque — sans son fork après chaque tour, qui doublerait les appels d'une boucle où personne n'attend devant l'écran. D'OpenWorker, quatre sous-systèmes plus mûrs que leurs équivalents locaux: les permissions par classe de risque, les compétences en prose à divulgation progressive, la mémoire persistante et la boîte de réception typée, mais sans sa boucle ReAct ni ses sous-agents, qui rendraient le routage au modèle.

## Sources

- https://getpancake.ai/blog/pancake-vs-nanocorp
- https://www.nanocorp.so/
- https://github.com/andrewyng/openworker
- https://github.com/NousResearch/hermes-agent
- https://github.com/NVIDIA-NeMo/labs-OO-Agents
- https://preuve.ai/blog/polsia-review
- https://uclic.fr/cas-clients/avanoo-22-signaux-intention-sam-finops
