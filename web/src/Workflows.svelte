<script>
  import { get, post } from "./api.js";

  let { company, token, lang } = $props();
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
    },
  };
  let copy = $derived(labels[lang] || labels.en);
  let entries = $state([]);
  let definitions = $state([]);
  let selected = $state("");
  let run = $derived(entries.find(item => item.id === selected));
  let failure = $state("");
  let busy = $state(false);
  let replayed = $state(false);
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
      if (!entries.some(item => item.id === selected)) selected = entries[0]?.id || "";
    } catch (error) {
      if (scope === company && credential === token) failure = error.message;
    }
  }

  $effect(() => {
    const scope = company;
    const credential = token;
    if (scope) void load(scope, credential);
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

<section class="card workflows" aria-label={copy.title} aria-busy={busy}>
  <h2>{copy.title}</h2>
  {#each definitions as plan (`${plan.name}:${plan.version}`)}
    <button disabled={busy} onclick={() => submit("start", plan)}>{copy[plan.name]} · v{plan.version}</button>
  {/each}
  {#if failure}<p class="banner danger" role="alert">{failure}</p>{/if}
  {#if entries.length}
    <select aria-label={copy.title} bind:value={selected} disabled={busy}>
      {#each entries as entry (entry.id)}
        <option value={entry.id}>{copy[entry.plan.name] || entry.plan.name} · {copy[entry.state]} · {entry.id}</option>
      {/each}
    </select>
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
      <pre>{JSON.stringify(run.steps.at(-1).output, null, 2)}</pre>
      <button class="primary" disabled={busy} onclick={() => submit("approve")}>{copy.approve}</button>
      <button disabled={busy} onclick={() => submit("reject")}>{copy.reject}</button>
    {/if}
    <details>
      <summary>{copy.evidence}</summary>
      <pre>{JSON.stringify({ event: run.event_ref, source: run.source_ref, plan_sha256: run.plan_sha256, inputs: run.inputs, inputs_sha256: run.inputs_sha256, steps: run.steps }, null, 2)}</pre>
    </details>
  {/if}
</section>

<style>
  .workflows { margin-block: 1rem; }
  button, select { margin: .25rem .4rem .25rem 0; }
  select { max-width: 100%; }
  pre { max-height: 22rem; overflow: auto; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
