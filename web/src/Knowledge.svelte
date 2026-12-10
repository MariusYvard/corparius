<script>
  import { onMount } from "svelte";
  import { get, post } from "./api.js";
  import { colors, graph3d } from "./graph3d.js";
  import KnowledgeVoice from "./KnowledgeVoice.svelte";

  let { company, token, lang, active } = $props();
  const endpoint = "/api/v1/knowledge";
  const labels = {
    fr: {
      map: "Graphe de l’entreprise", controls: "Glisser pour tourner · molette pour zoomer · flèches et +/− au clavier",
      reset: "Recentrer", select: "Sélectionner un nœud", all: "Tous les types", filter: "Type de nœud",
      company: "Entreprise", agent: "Agent", task: "Tâche", memory: "Mémoire", workflow: "Processus",
      step: "Étape", run: "Exécution", document: "Document", contains: "contient",
      assigned: "est responsable de", remembered: "a mémorisé", stepLink: "étape", next: "étape suivante",
      execution: "exécution", references: "renvoie vers", performed_by: "pris en charge par",
      searchTitle: "Parler aux données", question: "Question", action: "Poser la question",
      followUp: "Reprendre le contexte de la question précédente", resetTalk: "Nouvelle conversation",
      excerpt: "Extrait de réponse",
      model: "Synthétiser avec le modèle configuré", sending: "Cette option transmet les extraits retenus au modèle configuré.",
      evidence: "Passages sources", insufficient: "Aucun passage pertinent dans cette entreprise.",
      unavailable: "La synthèse n’a pas abouti. Les passages retrouvés restent disponibles.",
      linked: "Relations", none: "Sélectionnez un nœud pour voir ses relations.", line: "ligne",
    },
    en: {
      map: "Company knowledge graph", controls: "Drag to rotate · scroll to zoom · arrow keys and +/− for keyboard control",
      reset: "Reset view", select: "Select a node", all: "All types", filter: "Node type",
      company: "Company", agent: "Agent", task: "Task", memory: "Memory", workflow: "Workflow",
      step: "Step", run: "Run", document: "Document", contains: "contains",
      assigned: "assigned to", remembered: "remembered", stepLink: "step", next: "next step",
      execution: "run", references: "references", performed_by: "performed by",
      searchTitle: "Talk to your data", question: "Question", action: "Ask",
      followUp: "Use the previous question as context", resetTalk: "New conversation",
      excerpt: "Source excerpt",
      model: "Synthesize with the configured model", sending: "This sends the selected excerpts to the configured model.",
      evidence: "Source passages", insufficient: "No relevant passage was found in this company.",
      unavailable: "Synthesis could not complete. The retrieved passages are still available.",
      linked: "Relationships", none: "Select a node to inspect its relationships.", line: "line",
    },
  };
  let copy = $derived(labels[lang] || labels.en);
  let canvas;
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
  let busy = $state(false);
  let visibleNodes = $derived(filter ? graph.nodes.filter(node => node.kind === filter) : graph.nodes);
  let byId = $derived(new Map(graph.nodes.map(node => [node.id, node])));
  let node = $derived(byId.get(selected));
  let links = $derived(graph.links.filter(link => link.source === selected || link.target === selected));
  let highlighted = $derived((result?.evidence || []).flatMap(item =>
    [item.node, ...item.via.flatMap(link => [link.source, link.target])]));

  onMount(() => {
    const view = graph3d(canvas, id => { selected = id; });
    renderer = view;
    return () => view.destroy();
  });
  $effect(() => {
    const scope = company, credential = token;
    if (active && scope) void load(scope, credential);
  });
  $effect(() => { renderer?.setGraph(visibleNodes, graph.links); });
  $effect(() => { renderer?.focus(selected, highlighted); });

  async function load(scope, credential) {
    try {
      const next = await get(`${endpoint}?company=${encodeURIComponent(scope)}`, { token: credential, revalidate: false });
      if (scope === company && credential === token) {
        graph = next;
        if (selected && !next.nodes.some(node => node.id === selected)) selected = "";
      }
    } catch (failure) {
      if (scope === company && credential === token) error = failure.message;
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
    question = "";
    error = "";
  }

  function focus(id) {
    if (!byId.has(id)) return;
    filter = "";
    selected = id;
  }
</script>

{#if error}<p class="banner danger" role="alert">{error}</p>{/if}
<div class="workspace">
  <section class="card map" aria-label={copy.map}>
    <div class="tools">
      <label>{copy.filter}
        <select bind:value={filter} onchange={() => { selected = ""; }}>
          <option value="">{copy.all}</option>
          {#each Object.keys(colors) as kind}
            <option value={kind}>{copy[kind]}</option>
          {/each}
        </select>
      </label>
      <button onclick={() => renderer?.reset()}>{copy.reset}</button>
    </div>
    <canvas bind:this={canvas} tabindex="0" aria-label={copy.map} aria-describedby="graph-controls"></canvas>
    <p id="graph-controls">{copy.controls}</p>
    <div class="legend">
      {#each Object.entries(colors) as [kind, color]}
        <span><i style:background={color}></i>{copy[kind]}</span>
      {/each}
    </div>
  </section>

  <section class="card inspect">
    <h2>{copy.linked}</h2>
    <select aria-label={copy.select} bind:value={selected}>
      <option value="">{copy.select}</option>
      {#each visibleNodes as item (item.id)}
        <option value={item.id}>{copy[item.kind]} · {item.title}</option>
      {/each}
    </select>
    {#if node}
      <h3>{node.title}</h3>
      <ul>
        {#each links as link}
          {@const other = link.source === selected ? link.target : link.source}
          <li>{link.source === selected ? "→" : "←"} {copy[link.relation === "step" ? "stepLink" : link.relation]}
            <button onclick={() => focus(other)}>{byId.get(other)?.title}</button>
          </li>
        {/each}
      </ul>
    {:else}
      <p>{copy.none}</p>
    {/if}
  </section>
</div>

{#snippet proof(reply)}
  {#if reply.status === "insufficient"}<p>{copy.insufficient}</p>{/if}
  {#if reply.status === "unavailable"}<p>{copy.unavailable}</p>{/if}
  {#if reply.answer}<p class="answer">{reply.answer} [{reply.citations.join(", ")}]</p>
  {:else if reply.evidence.length}
    <p class="answer"><strong>{copy.excerpt} [{reply.evidence[0].citation}]</strong> {reply.evidence[0].text}</p>
  {/if}
  {#if reply.evidence.length}
    <details>
      <summary>{copy.evidence} ({reply.evidence.length})</summary>
      <ol class="evidence">
        {#each reply.evidence as item (item.id)}
          <li>
            <button type="button" onclick={() => focus(item.node)}>{item.citation} · {item.heading}</button>
            <small>{item.source}{item.line ? ` · ${copy.line} ${item.line}` : ""}</small>
            <p>{item.text}</p>
            {#each item.via as link}
              <small class="path">{byId.get(link.source)?.title} → {copy[link.relation === "step" ? "stepLink" : link.relation]} → {byId.get(link.target)?.title}</small>
            {/each}
          </li>
        {/each}
      </ol>
    </details>
  {/if}
{/snippet}

<section class="card retrieve" aria-busy={busy}>
  <div class="conversation-heading">
    <h2>{copy.searchTitle}</h2>
    {#if turns.length}<button type="button" disabled={busy} onclick={resetConversation}>{copy.resetTalk}</button>{/if}
  </div>
  <form onsubmit={ask}>
    <label>{copy.question}
      <input bind:value={question} maxlength="400" required disabled={busy} />
    </label>
    <button class="primary" type="submit" disabled={busy || !question.trim()}>{copy.action}</button>
    <label class="mode"><input type="checkbox" bind:checked={generate} disabled={busy} /> {copy.model}</label>
    {#if turns.length}
      <label class="mode"><input type="checkbox" bind:checked={followUp} disabled={busy} /> {copy.followUp}</label>
    {/if}
    {#if generate}<p class="mode">{copy.sending}</p>{/if}
  </form>

  {#if active}
    <KnowledgeVoice {company} {token} {lang} available={graph.voice} disabled={busy}
      text={result?.answer || result?.evidence[0]?.text || ""}
      onTranscript={(transcript) => { if (!busy) question = transcript; }} />
  {/if}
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
</section>

<style>
  .workspace { display: grid; grid-template-columns: minmax(0, 3fr) minmax(14rem, 1fr); gap: 1rem; }
  .map, .inspect, .retrieve { min-width: 0; }
  .tools { display: flex; align-items: end; gap: .75rem; margin-bottom: .75rem; }
  .map canvas { display: block; width: 100%; height: clamp(24rem, 52vh, 39rem); border-radius: .6rem; background: radial-gradient(ellipse at 50% 45%, #182842, #0b1425 78%); cursor: grab; touch-action: none; }
  canvas:active { cursor: grabbing; }
  #graph-controls { font-size: .82rem; margin-block: .6rem; }
  .legend { display: flex; flex-wrap: wrap; gap: .35rem .85rem; font-size: .78rem; }
  .legend span { display: inline-flex; gap: .35rem; align-items: center; }
  .legend i { width: .55rem; height: .55rem; border-radius: 50%; display: inline-block; }
  .inspect ul, .evidence { padding: 0; list-style: none; }
  .inspect li { margin-bottom: .45rem; }
  .inspect button, .evidence button { padding: .25rem .4rem; width: auto; text-align: left; }
  .retrieve { margin-top: 1rem; }
  .conversation-heading { display: flex; justify-content: space-between; align-items: start; gap: .75rem; }
  .conversation-heading button { width: auto; }
  .turns { list-style: none; padding: 0; margin: 1rem 0 0; }
  .turns > li { padding: .8rem 0; border-top: 1px solid var(--border-ui); }
  .turns summary { cursor: pointer; }
  form { display: grid; grid-template-columns: minmax(0, 1fr) max-content; align-items: end; gap: .6rem; }
  label input:not([type="checkbox"]) { display: block; width: 100%; }
  .mode { grid-column: 1 / -1; margin: 0; }
  .answer, .evidence p { white-space: pre-wrap; overflow-wrap: anywhere; }
  .evidence li { padding: .6rem 0; border-top: 1px solid var(--border-ui); }
  .evidence small { display: block; margin-top: .25rem; }
  .path { font-weight: 600; }
  @media(max-width: 800px) { .workspace { grid-template-columns: 1fr; } }
</style>
