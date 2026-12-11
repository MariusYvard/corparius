<script>
  import { get, post } from "./api.js";
  import { translator } from "./i18n.js";
  import PanelFeedback from "./PanelFeedback.svelte";

  let { company, token, lang, active } = $props();
  const endpoint = "/api/v1/workflows";
  const fixtures = {
    complaint: { reference: "A-104", version: 1 },
    "quote-review": { total_cents: 40000, version: 1 },
    "portfolio-case": { reference: "A-104", destination: "customer@example.invalid" },
  };
  const labels = {
    en: {
      title: "Versioned workflows", complaint: "Parcel complaint", "quote-review": "Quote review",
      ready: "Ready", review: "Awaiting review", completed: "Completed", rejected: "Rejected",
      next: "Run next step", approve: "Approve", reject: "Reject", evidence: "Inputs and fingerprints",
      "draft-reply": "Draft the reply", "review-quote": "Check the quote",
      deliver: "Send to the simulated recipient", handoff: "Prepare the handoff",
      "portfolio-case": "Portfolio case", "triage-case": "Triage the case",
      "draft-action": "Draft the action", "deliver-action": "Send the simulated message",
      replay: "Replay the form event", replayed: "Duplicate accepted · same run",
      start: "Start a workflow", recent: "Recent runs", empty: "No runs for this company yet.", noPlans: "No workflows available.",
      destination: "Destination", message: "Message", actionData: "Action details",
    },
    fr: {
      title: "Processus versionnés", complaint: "Réclamation colis", "quote-review": "Revue de devis",
      ready: "Prêt", review: "En attente de validation", completed: "Terminé", rejected: "Refusé",
      next: "Exécuter l’étape suivante", approve: "Approuver", reject: "Refuser",
      evidence: "Entrées et empreintes",
      "draft-reply": "Rédiger la réponse", "review-quote": "Contrôler le devis",
      deliver: "Envoyer au destinataire simulé", handoff: "Préparer la transmission",
      "portfolio-case": "Dossier de démonstration", "triage-case": "Qualifier le dossier",
      "draft-action": "Préparer l’action", "deliver-action": "Envoyer le message simulé",
      replay: "Rejouer l’événement du formulaire", replayed: "Doublon reçu · même exécution",
      start: "Lancer un processus", recent: "Exécutions récentes",
      empty: "Aucune exécution pour cette société.", noPlans: "Aucun processus disponible.",
      destination: "Destinataire", message: "Message", actionData: "Détail de l’action",
    },
  };
  let copy = $derived(labels[lang] || labels.en);
  let t = $derived(translator(lang));
  let entries = $state([]);
  let definitions = $state([]);
  let selected = $state("");
  let run = $derived(entries.find(item => item.id === selected));
  let failure = $state("");
  let busy = $state(false);
  let replayed = $state(false);
  let loaded = $state(false);
  let intent = $derived(run?.steps.at(-1)?.approval_request?.intent);
  let key = "";
  let keyPlan = "";

  async function load(scope, credential) {
    try {
      const result = await get(`${endpoint}?company=${encodeURIComponent(scope)}`, {
        token: credential, revalidate: false,
      });
      if (scope !== company || credential !== token) return;
      entries = result.runs;
      definitions = result.definitions.filter(plan => Object.hasOwn(fixtures, plan.name));
      loaded = true;
      if (!entries.some(item => item.id === selected)) selected = entries[0]?.id || "";
    } catch (error) {
      if (scope === company && credential === token) failure = error.message;
    }
  }

  async function reload() {
    failure = "";
    await load(company, token);
  }

  $effect(() => {
    const scope = company;
    const credential = token;
    if (active && scope) void load(scope, credential);
  });

  async function submit(action, plan = null) {
    if (busy || (!plan && run?.company !== company)) return;
    busy = true;
    failure = "";
    replayed = false;
    const scope = company;
    const credential = token;
    const body = { company: scope, action };
    if (plan) {
      const signature = `${scope}/${plan.name}/${plan.version}/${lang}`;
      if (keyPlan !== signature) {
        key = [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, "0")).join("");
        keyPlan = signature;
      }
      Object.assign(body, { name: plan.name, version: plan.version, inputs: {} });
    } else if (action === "receive-event") {
      Object.assign(body, {
        name: run.plan.name, version: run.plan.version,
        event: { source: run.event_ref.source, event_id: run.event_ref.event_id, payload: run.inputs.source },
      });
    } else {
      Object.assign(body, {
        id: run.id, version: run.version, output_sha256: run.steps.at(-1)?.output_sha256,
        intent_sha256: run.steps.at(-1)?.approval_request?.sha256,
      });
    }
    try {
      if (plan?.name === "portfolio-case") {
        body.action = "receive-event";
        body.event = { source: "showcase-form", event_id: key, payload: fixtures[plan.name] };
      } else if (plan) {
        const content = plan.name === "complaint" ? { ...fixtures[plan.name], language: lang } : fixtures[plan.name];
        const response = await post(endpoint, {
          company: scope, action: "record-source", name: plan.name, content,
        }, { token: credential });
        body.source_id = response.source.id;
      }
      const result = await post(endpoint, body, { token: credential, idempotencyKey: body.action === "start" ? key : "" });
      if (scope !== company || credential !== token) return;
      if (plan) keyPlan = "";
      await load(scope, credential);
      selected = result.run.id;
      replayed = action === "receive-event";
    } catch (error) {
      if (scope === company && credential === token) {
        failure = error.message;
        if (error.status === 409) await load(scope, credential);
      }
    } finally {
      busy = false;
    }
  }
</script>

<PanelFeedback {t} {failure} loading={!loaded} retry={!loaded ? reload : undefined} />

{#if loaded}
<section class="card workflows" aria-label={copy.title} aria-busy={busy}>
  <h2>{copy.start}</h2>
  <div class="workflow-actions">
    {#each definitions as plan (`${plan.name}:${plan.version}`)}
      <button type="button" disabled={busy} onclick={() => submit("start", plan)}>
        <strong>{copy[plan.name] || plan.name}</strong><span>v{plan.version}</span>
      </button>
    {:else}
      <p class="muted">{copy.noPlans}</p>
    {/each}
  </div>
</section>

<section class="card workflows" aria-label={copy.recent} aria-busy={busy}>
  <h2>{copy.recent}</h2>
  {#if entries.length}
    <select aria-label={copy.recent} bind:value={selected} disabled={busy} onchange={() => { replayed = false; }}>
      {#each entries as entry (entry.id)}
        <option value={entry.id}>{copy[entry.plan.name] || entry.plan.name} · {copy[entry.state]} · {entry.id}</option>
      {/each}
    </select>
  {:else}
    <p>{copy.empty}</p>
  {/if}
  {#if run}
    <p role="status">{copy[run.state]}</p>
    {#if run.event_ref}
      <button disabled={busy} onclick={() => submit("receive-event")}>{copy.replay}</button>
      {#if replayed}<span role="status">{copy.replayed}</span>{/if}
    {/if}
    <ol>
      {#each run.steps as step (step.name)}
        <li>
          {copy[step.name] || step.name} · {step.duration_ms} ms
          {#if step.agent} · {step.agent}{/if}
          {#if step.model} · {step.model.provider}/{step.model.name} · {step.model.tokens} tokens{/if}
          {#if step.decision} · {step.decision.actor}{/if}
          {#if step.delivery}
            · {lang === "fr" ? (step.delivery.recovered ? "Reçu retrouvé" : "Envoi simulé") : (step.delivery.recovered ? "Receipt recovered" : "Simulated delivery")}
          {/if}
        </li>
      {/each}
    </ol>
    {#if run.state === "ready"}
      <button class="primary" disabled={busy} onclick={() => submit("advance")}>{copy.next}</button>
    {:else if run.state === "review"}
      {#if intent}
        <dl class="intent">
          <dt>{copy.destination}</dt><dd>{intent.destination}</dd>
          <dt>{copy.message}</dt><dd>{intent.arguments.body}</dd>
        </dl>
        <details>
          <summary>{copy.actionData}</summary>
          <pre>{JSON.stringify(intent, null, 2)}</pre>
        </details>
      {:else}
        <pre>{JSON.stringify(run.steps.at(-1).output, null, 2)}</pre>
      {/if}
      <button class="primary" disabled={busy} onclick={() => submit("approve")}>{copy.approve}</button>
      <button disabled={busy} onclick={() => submit("reject")}>{copy.reject}</button>
    {/if}
    <details>
      <summary>{copy.evidence}</summary>
      <pre>{JSON.stringify({ event: run.event_ref, source: run.source_ref, plan_sha256: run.plan_sha256, inputs: run.inputs, inputs_sha256: run.inputs_sha256, steps: run.steps }, null, 2)}</pre>
    </details>
  {/if}
</section>
{/if}

<style>
  button, select { margin: .25rem .4rem .25rem 0; }
  select { max-width: 100%; }
  .workflow-actions { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr)); gap: .5rem; }
  .workflow-actions button { min-width: 0; margin: 0; min-height: 3rem; padding: .5rem .65rem; display: flex; gap: .5rem; align-items: baseline; justify-content: space-between; text-align: left; }
  .workflow-actions span { color: var(--muted); font-size: .82rem; font-variant-numeric: tabular-nums; }
  .intent { display: grid; grid-template-columns: max-content 1fr; gap: .5rem 1rem; }
  .intent dt { font-weight: 600; }
  .intent dd { margin: 0; overflow-wrap: anywhere; }
  pre { max-height: 22rem; overflow: auto; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
