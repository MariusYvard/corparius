<script>
  import { get, post } from "./api.js";
  import { downloadJson } from "./download.js";

  let { token, lang, t, runId, onRun, close } = $props();
  const endpoint = "/api/v1/showcase";
  let run = $state(null);
  let traceValid = $state(false);
  let loading = $state(false);
  let busy = $state(false);
  let failure = $state("");
  let startKey = "";

  async function load(id, credential) {
    loading = true;
    try {
      const response = await get(`${endpoint}?id=${encodeURIComponent(id)}`, { token: credential });
      if (runId === id && token === credential) accept(response);
    } catch (error) {
      if (runId === id && token === credential) failure = error.message;
    } finally {
      loading = false;
    }
  }

  function accept(response) {
    run = response.run;
    traceValid = response.trace_valid;
  }

  $effect(() => {
    if (runId && runId !== "1" && run?.id !== runId) void load(runId, token);
  });

  async function submit(action) {
    if (busy) return;
    busy = true;
    failure = "";
    if (action === "start" && !startKey) {
      startKey = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    }
    try {
      const payload = action === "start"
        ? { action, lang }
        : { action, id: run.id, version: run.version, draft_sha256: run.draft_sha256 };
      accept(await post(endpoint, payload, { token, idempotencyKey: action === "start" ? startKey : "" }));
      if (action === "start") startKey = "";
      onRun(run.id);
    } catch (error) {
      failure = error.status === 409 ? t("showcase.conflict") : error.message;
      if (error.status === 409 && runId !== "1") await load(runId, token);
    } finally {
      busy = false;
    }
  }

  let accepted = $derived(Boolean(run?.recipient_receipt));
  let waiting = $derived(run?.stage === "pending" && accepted);
  let stage = $derived(waiting ? "waiting" : run?.stage);
  let eventClock = $derived(new Intl.DateTimeFormat(lang, { timeStyle: "medium" }));
</script>

<section class="showcase" aria-labelledby="showcase-title" aria-busy={loading || busy}>
  <header class="showcase-header">
    <div>
      <h1 id="showcase-title">{t("showcase.title")}</h1>
      <p class="desc">{t("showcase.intro")}</p>
    </div>
    <button class="quiet" onclick={close}>{t("practice.leave")}</button>
  </header>

  {#if failure}
    <p class="banner danger" role="alert">{failure}</p>
  {/if}
  {#if loading && !run}
    <p role="status">{t("docs.reading")}</p>
  {:else if !run}
    <button class="primary" disabled={busy} onclick={() => submit("start")}>{t("showcase.start")}</button>
  {:else}
    <div class="showcase-columns">
      <section class="card case" aria-labelledby="showcase-case">
        <div class="card-head">
          <div>
            <h2 id="showcase-case">{t("showcase.case")}</h2>
            <p class="desc" role="status">{t("showcase.status." + stage)}</p>
          </div>
        </div>
        <h3>{t("showcase.source")}</h3>
        <p>{run.source.text}</p>
        <h3>{t("showcase.draft")}</h3>
        <blockquote>{run.draft}</blockquote>

        <div class="actions">
          {#if run.stage === "review"}
            <button class="primary" disabled={busy} onclick={() => submit("approve")}>{t("showcase.approve")}</button>
            <button disabled={busy} onclick={() => submit("reject")}>{t("practice.reject")}</button>
          {:else if run.stage === "pending"}
            <button class="primary" disabled={busy} onclick={() => submit("deliver")}>{t(waiting ? "showcase.resume" : "showcase.send")}</button>
            {#if !waiting}
              <button disabled={busy} onclick={() => submit("interrupt")}>{t("showcase.interrupt")}</button>
            {/if}
          {:else}
            <button disabled={busy} onclick={() => submit("start")}>{t("showcase.restart")}</button>
          {/if}
        </div>

        {#if accepted}
          <p class="desc">{t("showcase.receipt")}</p>
        {/if}
      </section>

      <section class="card ledger" aria-labelledby="showcase-journal">
        <div class="card-head">
          <div>
            <h2 id="showcase-journal">{t("showcase.journal")}</h2>
            <p class="desc">{t(traceValid ? "showcase.integrity" : "showcase.invalid")}</p>
          </div>
          <button onclick={() => downloadJson(`corparius-showcase-${run.id}.json`, run)}>{t("showcase.export")}</button>
        </div>
        <ol class="timeline">
          {#each run.trace as event (event.sequence)}
            <li>
              <div class="event-heading">
                <strong>{t("showcase.event." + event.kind)}</strong>
                <time datetime={new Date(event.timestamp * 1000).toISOString()}>
                  {eventClock.format(event.timestamp * 1000)}
                </time>
              </div>
              {#if event.kind === "draft_validated"}
                <p class="muted small">{t("showcase.fixture")}</p>
              {/if}
              <details>
                <summary>{t("showcase.evidence")}</summary>
                <pre>{JSON.stringify(event.data, null, 2)}</pre>
              </details>
            </li>
          {/each}
        </ol>
        <details class="proof">
          <summary>{t("showcase.fingerprint")}</summary>
          <code>{run.trace_head}</code>
        </details>
      </section>
    </div>
  {/if}
</section>

<style>
  .showcase { max-width: 76rem; margin-inline: auto; }
  .showcase-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 1.15rem; }
  h1, h2 { margin: 0; }
  h3 { margin: 1.35rem 0 .45rem; font-size: .95rem; }
  .showcase-columns { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, .9fr); gap: 1rem; align-items: start; }
  .case, .ledger { min-width: 0; }
  blockquote { margin: 0 0 1.25rem; padding: .8rem 1rem; border-inline-start: 2px solid var(--select); background: var(--surface); }
  .timeline { margin-block: 1rem; padding-inline-start: 1.45rem; }
  li { border-inline-start: 1px solid var(--border); padding: 0 0 .9rem .65rem; }
  li p { margin: .25rem 0; }
  .event-heading { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .25rem .8rem; }
  time { color: var(--muted); font-size: .8rem; font-variant-numeric: tabular-nums; }
  details { margin-top: .35rem; }
  summary { cursor: pointer; color: var(--muted); }
  pre, code { white-space: pre-wrap; overflow-wrap: anywhere; font-size: .8rem; }
  .proof { padding-top: .6rem; border-top: 1px solid var(--border); }
  @media (max-width: 48rem) {
    .showcase-columns { grid-template-columns: 1fr; }
    .showcase-header { flex-wrap: wrap; }
  }
</style>
