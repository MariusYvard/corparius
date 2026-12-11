<script>
  import { onMount, tick } from "svelte";
  import { get, post } from "./api.js";
  import { colors, graph3d } from "./graph3d.js";
  import KnowledgeNodes from "./KnowledgeNodes.svelte";
  import KnowledgeVoice from "./KnowledgeVoice.svelte";

  let { company, token, lang, active } = $props();
  const endpoint = "/api/v1/knowledge";
  const labels = {
    fr: {
      map: "Graphe de la société", controls: "Glissez pour tourner. Une fois le graphe sélectionné, utilisez les flèches et +/−, ou la molette pour zoomer.",
      reset: "Recentrer", all: "Tous les types", filter: "Type de nœud",
      company: "Société", agent: "Agent", task: "Tâche", memory: "Mémoire", workflow: "Processus",
      step: "Étape", run: "Exécution", document: "Document", contains: "contient",
      assigned: "est responsable de", remembered: "a mémorisé", stepLink: "étape", next: "étape suivante",
      execution: "exécution", references: "renvoie vers", performed_by: "pris en charge par",
      searchTitle: "Parler aux données", question: "Question", action: "Envoyer",
      followUp: "Inclure la question précédente", resetTalk: "Nouvelle conversation",
      excerpt: "Extrait d’une source",
      model: "Synthétiser avec le modèle configuré", sending: "Cette option transmet les extraits retenus au modèle configuré.",
      evidence: "Sources", insufficient: "Aucun passage pertinent dans cette société.",
      unavailable: "La synthèse n’a pas abouti. Les passages retrouvés restent disponibles.",
      linked: "Relations", line: "ligne",
      noLinks: "Aucune relation pour ce nœud.", zoomIn: "Agrandir", zoomOut: "Réduire",
      graphLoading: "Chargement du graphe…", retry: "Réessayer", graphFailed: "Le graphe est indisponible.",
      options: "Options", asking: "Recherche des passages…", explore: "Graphe",
      back: "Revenir à la question", placeholder: "Que souhaitez-vous savoir ?",
      evidenceLink: "Voir cette source dans le graphe", excerptDetails: "Lire le passage",
      missing: "Cette source ne figure plus dans le graphe actuel.",
      nodes: "Nœuds du graphe", searchNode: "Rechercher un nœud", close: "Fermer",
      noNodes: "Aucun nœud correspondant.", help: "Commandes du graphe",
      speechSetup: "Lecture vocale à configurer avec Pocket TTS.",
      dictationSetup: "Dictée locale à configurer avec whisper.cpp.",
    },
    en: {
      map: "Company knowledge graph", controls: "Drag to rotate. Focus the graph to use the arrow keys and +/−, or scroll to zoom.",
      reset: "Reset view", all: "All types", filter: "Node type",
      company: "Company", agent: "Agent", task: "Task", memory: "Memory", workflow: "Workflow",
      step: "Step", run: "Run", document: "Document", contains: "contains",
      assigned: "assigned to", remembered: "remembered", stepLink: "step", next: "next step",
      execution: "run", references: "references", performed_by: "performed by",
      searchTitle: "Talk to your data", question: "Question", action: "Send",
      followUp: "Use the previous question as context", resetTalk: "New conversation",
      excerpt: "Source excerpt",
      model: "Synthesize with the configured model", sending: "This sends the selected excerpts to the configured model.",
      evidence: "Sources", insufficient: "No relevant passage was found in this company.",
      unavailable: "Synthesis could not complete. The retrieved passages are still available.",
      linked: "Relationships", line: "line",
      noLinks: "This node has no relationships.", zoomIn: "Zoom in", zoomOut: "Zoom out",
      graphLoading: "Loading the graph…", retry: "Try again", graphFailed: "The graph is unavailable.",
      options: "Options", asking: "Finding source passages…", explore: "Graph",
      back: "Back to the question", placeholder: "What do you want to find out?",
      evidenceLink: "View this source in the graph", excerptDetails: "Read passage",
      missing: "This source is absent from the current graph.",
      nodes: "Graph nodes", searchNode: "Find a node", close: "Close",
      noNodes: "No matching nodes.", help: "Graph controls",
      speechSetup: "Set up Pocket TTS for playback.",
      dictationSetup: "Set up whisper.cpp for local dictation.",
    },
  };
  let copy = $derived(labels[lang] || labels.en);
  let canvas;
  let graphHeading;
  let questionField;
  let nodePicker = $state.raw(null);
  let renderer = $state.raw(null);
  let graph = $state({ nodes: [], links: [], revision: "" });
  let filter = $state("");
  let selected = $state("");
  let question = $state("");
  let generate = $state(false);
  let result = $state(null);
  let turns = $state([]);
  let followUp = $state(true);
  let error = $state("");
  let graphError = $state(false);
  let graphLoading = $state(true);
  let busy = $state(false);
  let focusedEvidence = $state(null);
  let request = 0;
  let visibleNodes = $derived(filter ? graph.nodes.filter(node => node.kind === filter) : graph.nodes);
  let visibleKinds = $derived([...new Set(visibleNodes.map(item => item.kind))]);
  let byId = $derived(new Map(graph.nodes.map(node => [node.id, node])));
  let node = $derived(byId.get(selected));
  let links = $derived(graph.links.filter(link => link.source === selected || link.target === selected));
  let evidenceFocus = $derived(focusedEvidence ? [focusedEvidence] : result?.evidence || []);
  let highlighted = $derived(evidenceFocus.flatMap(item =>
    [item.node, ...item.via.flatMap(link => [link.source, link.target])]));
  let traced = $derived(evidenceFocus.flatMap(item => item.via));

  onMount(() => {
    const view = graph3d(canvas, inspectNode);
    renderer = view;
    return () => view.destroy();
  });
  $effect(() => {
    const scope = company, credential = token;
    if (active && scope) void load(scope, credential);
  });
  $effect(() => { renderer?.setGraph(visibleNodes, graph.links); });
  $effect(() => { renderer?.focus(selected, highlighted, traced); });
  $effect(() => {
    if (filter && selected && node?.kind !== filter) {
      selected = "";
      focusedEvidence = null;
    }
  });

  async function load(scope, credential) {
    const sequence = ++request;
    graphLoading = true;
    graphError = false;
    try {
      const next = await get(`${endpoint}?company=${encodeURIComponent(scope)}`, { token: credential, revalidate: false });
      if (sequence === request && scope === company && credential === token) {
        graph = next;
        if (selected && !next.nodes.some(node => node.id === selected)) selected = "";
      }
    } catch {
      if (sequence === request && scope === company && credential === token) graphError = true;
    } finally {
      if (sequence === request) graphLoading = false;
    }
  }

  async function ask(event) {
    event.preventDefault();
    if (busy || !question.trim()) return;
    const scope = company, credential = token;
    busy = true;
    error = "";
    const submitted = question.trim();
    const previous_question = followUp ? turns.at(-1)?.question || "" : "";
    try {
      const response = await post(endpoint,
        { company: scope, question: submitted, previous_question, generate, lang }, { token: credential });
      if (scope !== company || credential !== token) return;
      if (response.revision !== graph.revision) await load(scope, credential);
      if (scope === company && credential === token) {
        result = response;
        focusedEvidence = null;
        turns = [...turns.slice(-9), { question: submitted, reply: response }];
        question = "";
      }
    } catch (failure) {
      if (scope === company && credential === token) error = failure.message;
    } finally {
      busy = false;
    }
  }

  function resetConversation() {
    turns = [];
    result = null;
    focusedEvidence = null;
    question = "";
    error = "";
    questionField?.focus();
  }

  function selectNode(id) {
    if (!byId.has(id)) return;
    if (filter && byId.get(id).kind !== filter) filter = "";
    selected = id;
  }

  function inspectNode(id) {
    focusedEvidence = null;
    selectNode(id);
  }

  function jumpTo(element, content = element) {
    if (!element) return;
    element.focus({ preventScroll: true });
    const bounds = content.getBoundingClientRect();
    if (bounds.top < 0 || bounds.bottom > window.innerHeight) element.scrollIntoView({ block: "start" });
  }

  function showGraph() {
    jumpTo(graphHeading, canvas);
  }

  async function showSource(item) {
    if (!byId.has(item.node)) return;
    focusedEvidence = item;
    selectNode(item.node);
    await tick();
    showGraph();
  }

  async function pickNode(id) {
    inspectNode(id);
    await tick();
    showGraph();
  }

  async function dictated(transcript) {
    if (busy) return;
    question = transcript;
    await tick();
    jumpTo(questionField);
  }

  function readableText(text) {
    return text.replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]/g, (_match, title, label) => label || title);
  }
</script>

{#snippet proof(reply)}
  {@const citations = reply.answer
    ? reply.evidence.filter(item => reply.citations.includes(item.citation))
    : reply.evidence.slice(0, 1)}
  {#if reply.status === "insufficient"}<p>{copy.insufficient}</p>{/if}
  {#if reply.status === "unavailable"}<p>{copy.unavailable}</p>{/if}
  {#if reply.answer || reply.evidence.length}
    <div class="answer">
      {#if !reply.answer}<small class="excerpt">{copy.excerpt}</small>{/if}
      <p>{readableText(reply.answer || reply.evidence[0].text)}
        {#each citations as item (item.id)}
          <button type="button" class="inline-citation" onclick={() => showSource(item)}
            aria-label={`${copy.evidenceLink} · ${item.citation} · ${item.heading}`}
            disabled={!byId.has(item.node)}>{item.citation}</button>
        {/each}
      </p>
    </div>
  {/if}
  {#if reply.evidence.length}
    <details class="sources">
      <summary>{copy.evidence} <span>{reply.evidence.length}</span></summary>
      <ol class="evidence">
        {#each reply.evidence as item (item.id)}
          <li>
            <button class="source" type="button" onclick={() => showSource(item)}
              aria-label={`${copy.evidenceLink} · ${item.citation} · ${item.heading}`}
              disabled={!byId.has(item.node)}>
              <span class="citation">{item.citation}</span>
              <strong>{item.heading}</strong>
              <span class="source-arrow" aria-hidden="true">↗</span>
            </button>
            {#if !byId.has(item.node)}<small>{copy.missing}</small>{/if}
            <details class="passage">
              <summary>{copy.excerptDetails}</summary>
              <small>{item.source}{item.line ? ` · ${copy.line} ${item.line}` : ""}</small>
              <p>{readableText(item.text)}</p>
              {#each item.via as link}
                <small class="path">{byId.get(link.source)?.title || link.source} → {copy[link.relation === "step" ? "stepLink" : link.relation]} → {byId.get(link.target)?.title || link.target}</small>
              {/each}
            </details>
          </li>
        {/each}
      </ol>
    </details>
  {/if}
{/snippet}

<div class="workspace">
<section class="card retrieve" aria-labelledby="knowledge-dialogue">
  <div class="conversation-heading">
    <h2 id="knowledge-dialogue">{copy.searchTitle}</h2>
    {#if turns.length}<button class="link" type="button" disabled={busy} onclick={resetConversation}>{copy.resetTalk}</button>{/if}
  </div>
  {#if error}<p class="banner danger" role="alert">{error}</p>{/if}
  <form onsubmit={ask}>
    <div class="composer">
      <label class="sr-only" for="knowledge-question">{copy.question}</label>
      <input id="knowledge-question" bind:this={questionField} bind:value={question} placeholder={copy.placeholder}
        maxlength="400" required readonly={busy} />
      <button class="primary" type="submit" disabled={busy || !question.trim()}>{copy.action}</button>
    </div>
  </form>

  <div class="composer-tools">
    {#if active}
      <KnowledgeVoice {company} {token} {lang} available={graph.voice} disabled={busy}
        text={readableText(result?.answer || result?.evidence[0]?.text || "")}
        onTranscript={dictated} />
    {/if}
    <details class="mode">
      <summary>{copy.options}</summary>
      <div class="settings">
        <label><input type="checkbox" bind:checked={generate} disabled={busy} /> {copy.model}</label>
        <label><input type="checkbox" bind:checked={followUp} disabled={busy} /> {copy.followUp}</label>
        {#if graph.voice && !graph.voice.speech}<p>{copy.speechSetup}</p>{/if}
        {#if graph.voice && !graph.voice.dictation}<p>{copy.dictationSetup}</p>{/if}
      </div>
    </details>
    <button class="graph-jump" type="button" onclick={showGraph}>{copy.explore} ↗</button>
  </div>
  {#if generate}<p class="model-notice">{copy.sending}</p>{/if}
  {#if turns.length}
    <ol class="turns" aria-live="polite">
      {#each turns as turn, i}
        <li>
          {#if i === turns.length - 1}
            <strong>{turn.question}</strong>
            {@render proof(turn.reply)}
          {:else}
            <details><summary>{turn.question}</summary>{@render proof(turn.reply)}</details>
          {/if}
        </li>
      {/each}
    </ol>
  {/if}
  {#if busy}<p class="progress" role="status">{copy.asking}</p>{/if}
</section>

<section class="card map" aria-labelledby="knowledge-map">
  <div class="map-heading">
    <h2 id="knowledge-map" tabindex="-1" bind:this={graphHeading}>{copy.map}</h2>
    <button class="link nodes-button" type="button" disabled={graphLoading || graphError}
      aria-haspopup="dialog" onclick={() => nodePicker?.open()}>{copy.searchNode}</button>
  </div>
  <div class="map-stage" aria-busy={graphLoading}>
    <canvas bind:this={canvas} tabindex="0" aria-label={copy.map}
      aria-describedby={node ? "graph-controls knowledge-selected-node" : "graph-controls"}></canvas>
    {#if !graphLoading && !graphError}
      <div class="zoom" role="group" aria-label={copy.help}>
        <button type="button" aria-label={copy.zoomIn} title={copy.zoomIn} onclick={() => renderer?.zoomBy(1.2)}>+</button>
        <button type="button" aria-label={copy.zoomOut} title={copy.zoomOut} onclick={() => renderer?.zoomBy(1 / 1.2)}>−</button>
        <button type="button" aria-label={copy.reset} title={copy.reset} onclick={() => renderer?.reset()}>↺</button>
      </div>
    {/if}
    {#if graphLoading && !graph.revision}
      <p class="map-state" role="status">{copy.graphLoading}</p>
    {:else if graphError}
      <div class="map-state">
        <p role="status">{copy.graphFailed}</p>
        <button type="button" onclick={() => load(company, token)}>{copy.retry}</button>
      </div>
    {/if}
  </div>
  {#if node}
      <div class="inspect">
        <span class="node-type"><i style:background={colors[node.kind]}></i>{copy[node.kind]}</span>
        <h3 id="knowledge-selected-node">{node.title}</h3>
        {#if links.length}
          <ul aria-label={copy.linked}>
            {#each links as link}
              {@const other = link.source === selected ? link.target : link.source}
              <li><span>{link.source === selected ? "→" : "←"} {copy[link.relation === "step" ? "stepLink" : link.relation]}</span>
                <button type="button" onclick={() => inspectNode(other)}>{byId.get(other)?.title}</button>
              </li>
            {/each}
          </ul>
        {:else}
          <p>{copy.noLinks}</p>
        {/if}
      </div>
  {/if}
  <details class="graph-help">
    <summary>{copy.help}</summary>
    <p id="graph-controls">{copy.controls}</p>
    {#if visibleKinds.length > 1}
      <div class="legend">
        {#each visibleKinds as kind (kind)}
          <span class="node-type"><i style:background={colors[kind]}></i>{copy[kind]}</span>
        {/each}
      </div>
    {/if}
  </details>
  <KnowledgeNodes {copy} nodes={graph.nodes} bind:filter {selected} onSelect={pickNode} bind:this={nodePicker} />
  <button class="graph-jump" type="button" onclick={() => jumpTo(questionField)}>↑ {copy.back}</button>
</section>
</div>

<style>
  .workspace { display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 6fr); align-items: start; gap: 1rem; }
  .map, .retrieve { min-width: 0; margin: 0; }
  .map { position: sticky; top: .75rem; }
  .map-heading, .conversation-heading { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: .65rem; }
  .map-heading h2, .conversation-heading h2 { margin: 0; }
  .map-heading h2, form input { scroll-margin-top: 1rem; }
  .nodes-button, .conversation-heading button { min-height: 2.75rem; }
  .zoom { position: absolute; bottom: .7rem; left: .7rem; display: flex; overflow: hidden; background: var(--surface); border: 1px solid var(--border-ui); border-radius: .55rem; }
  .zoom button { min-width: 2.75rem; min-height: 2.75rem; padding: .25rem .55rem; border: 0; border-radius: 0; background: transparent; font-size: 1.15rem; }
  .zoom button + button { border-left: 1px solid var(--border); }
  .zoom button:focus-visible { outline-offset: -3px; }
  .map-stage { position: relative; }
  .map canvas { display: block; width: 100%; height: clamp(18rem, 43vh, 32rem); border-radius: .65rem; background: radial-gradient(ellipse at 50% 45%, color-mix(in srgb, var(--accent) 27%, black), color-mix(in srgb, var(--accent) 14%, black) 78%); cursor: grab; touch-action: none; }
  canvas:active { cursor: grabbing; }
  .map-state { position: absolute; inset: .5rem; display: grid; place-content: center; justify-items: center; gap: .5rem; margin: 0; color: var(--accent-ink); text-align: center; }
  .map-state p { margin: 0; color: inherit; }
  .graph-help { font-size: .82rem; color: var(--muted); }
  #graph-controls { margin-block: .45rem; color: inherit; }
  .legend { display: flex; flex-wrap: wrap; gap: .35rem .85rem; margin: .35rem 0 .85rem; }
  .node-type { display: inline-flex; gap: .35rem; align-items: center; font-size: .82rem; color: var(--muted); }
  .node-type i { width: .55rem; height: .55rem; border-radius: 50%; display: inline-block; }
  .inspect { padding: .7rem; border-radius: .55rem; background: var(--sunken); }
  .inspect > p { margin: .45rem 0 0; font-size: .86rem; }
  .inspect h3 { margin: .2rem 0 0; font-size: 1rem; color: var(--text); text-transform: none; letter-spacing: normal; overflow-wrap: anywhere; }
  .inspect ul, .evidence { padding: 0; list-style: none; }
  .inspect ul { max-height: 9rem; overflow: auto; margin: .45rem 0 0; }
  .inspect li { display: flex; flex-wrap: wrap; align-items: baseline; gap: .2rem .55rem; font-size: .86rem; }
  .inspect li + li { margin-top: .35rem; }
  .inspect li span { color: var(--muted); }
  .inspect button { max-width: 100%; padding: .2rem .45rem; text-align: left; overflow-wrap: anywhere; }
  .graph-jump { display: none; }
  .composer-tools { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
  .turns { list-style: none; padding: 0; margin: 1rem 0 0; }
  .turns > li { padding: .8rem 0; border-top: 1px solid var(--border); overflow-wrap: anywhere; }
  summary { cursor: pointer; }
  .composer { display: flex; align-items: center; gap: .35rem; padding: .32rem; border: 1px solid var(--border-ui); border-radius: .75rem; background: var(--well); }
  .composer:focus-within { outline: 2px solid var(--select); outline-offset: 1px; }
  .composer input { flex: 1; width: 0; min-width: 0; min-height: 2.75rem; padding: .5rem; border: 0; outline: 0; background: transparent; box-shadow: none; }
  .composer button { min-height: 2.75rem; flex: none; padding-inline: .65rem; }
  .mode { padding: .25rem .15rem; color: var(--muted); font-size: .86rem; }
  .mode[open] { flex-basis: 100%; order: 2; }
  .settings { padding: .55rem .65rem; margin-top: .35rem; border-radius: .55rem; background: var(--sunken); }
  .settings label { display: flex; align-items: center; gap: .48rem; }
  .settings label + label, .settings p { margin: .4rem 0 0; }
  .model-notice { margin: .4rem 0 0; color: var(--muted); font-size: .86rem; }
  .answer, .evidence p { white-space: pre-wrap; overflow-wrap: anywhere; }
  .answer { margin-block: .6rem; color: var(--text); }
  .answer p { margin: .1rem 0 0; color: inherit; }
  .excerpt { color: var(--muted); }
  .inline-citation { display: inline-flex; min-height: 1.6rem; margin-inline-start: .22rem; padding: .05rem .35rem; border: 0; font-size: .75rem; border-radius: .3rem; background: var(--select-soft); color: var(--text); font-variant-numeric: tabular-nums; vertical-align: baseline; }
  .sources > summary { color: var(--muted); font-size: .86rem; }
  .sources > summary span { margin-inline-start: .2rem; font-variant-numeric: tabular-nums; }
  .evidence { display: grid; gap: .2rem; margin: .35rem 0 0; border-top: 1px solid var(--border); }
  .evidence li + li { border-top: 1px solid var(--border); }
  .evidence small { display: block; margin-top: .15rem; color: var(--muted); }
  .source { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: .5rem; width: 100%; min-height: 2.75rem; padding: .35rem .15rem; border: 0; background: transparent; text-align: left; overflow-wrap: anywhere; }
  .source:focus-visible { outline-offset: -2px; }
  .citation { padding: .13rem .38rem; border-radius: .3rem; background: var(--select-soft); color: var(--text); font-size: .78rem; font-variant-numeric: tabular-nums; }
  .source-arrow { color: var(--muted); }
  .passage { padding: 0 .15rem .4rem; color: var(--muted); font-size: .84rem; }
  .passage p { margin: .45rem 0; }
  .path { font-weight: 600; }
  .progress { color: var(--muted); overflow-wrap: anywhere; }
  @media (max-width: 850px) {
    .workspace { grid-template-columns: minmax(0, 1fr); }
    .map { position: static; }
    .graph-jump { display: inline-flex; margin-left: auto; }
    .map > .graph-jump { margin-top: .8rem; }
  }
</style>
