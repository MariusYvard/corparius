<script>
  import { get, post } from "./api.js";
  import { downloadJson } from "./download.js";

  let { company, token, active, candidates, lang, t } = $props();
  const endpoint = "/api/v1/processes";
  let items = $state([]);
  let selected = $state("");
  let busy = $state(false);
  let error = $state("");
  let known = $derived(new Set(items.map((item) => item.input.id)));
  let available = $derived(candidates.filter((item) => item.result?.brief && !known.has(item.id)));

  async function load(slug, credential) {
    try {
      const { processes } = await get(`${endpoint}?company=${encodeURIComponent(slug)}`, { token: credential });
      if (company === slug) items = processes;
    } catch (problem) {
      if (company === slug) error = problem.message;
    }
  }

  $effect(() => {
    items = [];
    selected = "";
    error = "";
    if (active && company) void load(company, token);
  });

  async function send(action, id, version) {
    if (busy) return;
    const slug = company;
    busy = true;
    error = "";
    try {
      const { process } = await post(endpoint, { company: slug, action, id, version }, { token });
      if (company === slug) {
        if (action === "start") selected = "";
        items = [process, ...items.filter((entry) => entry.id !== process.id)];
      }
    } catch (problem) {
      if (company === slug) {
        error = problem.status === 409 ? t("reviewflow.changed") : problem.message;
        if (problem.status === 409) await load(slug, token);
      }
    } finally {
      busy = false;
    }
  }
</script>

{#if items.length || available.length}
  <section class="card process-list" aria-labelledby="process-list-title">
    <h2 id="process-list-title">{t("reviewflow.title")}</h2>
    {#if available.length}
      <form class="actions" onsubmit={(e) => { e.preventDefault(); void send("start", selected); }}>
        <label>
          {t("reviewflow.choose")}
          <select bind:value={selected}>
            <option value="">{t("reviewflow.placeholder")}</option>
            {#each available as brief (brief.id)}
              <option value={brief.id}>
                {brief.source.path} · {new Date(brief.started_at * 1000).toLocaleString(lang)}
                · {brief.source.sha256.slice(0, 7)}
              </option>
            {/each}
          </select>
        </label>
        <button class="primary" type="submit" disabled={busy || !selected}>{t("reviewflow.start")}</button>
      </form>
    {/if}
    {#if error}<p role="alert" class="banner danger">{error}</p>{/if}
    {#each items as item (item.id)}
      <details>
        <summary>{item.input.path} · {t("reviewflow.stage." + item.stage)}</summary>
        <p>{item.brief.summary}</p>
        <ul>{#each item.brief.points as point}<li>{point}</li>{/each}</ul>
        <p class="digest mono">{item.input.sha256}</p>
        <div class="actions">
          {#if item.stage === "review"}
            <button disabled={busy} class="primary" onclick={() => send("approve", item.id, item.version)}>
              {t("reviewflow.approve")}
            </button>
            <button disabled={busy} onclick={() => send("reject", item.id, item.version)}>
              {t("reviewflow.reject")}
            </button>
          {:else if item.stage === "approved"}
            <button disabled={busy} class="primary" onclick={() => send("finalize", item.id, item.version)}>
              {t("reviewflow.finish")}
            </button>
          {:else if item.handoff}
            <button onclick={() => downloadJson(`corparius-handoff-${item.id}.json`, item.handoff)}>
              {t("reviewflow.download")}
            </button>
          {/if}
        </div>
      </details>
    {/each}
  </section>
{/if}

<style>
  .process-list details { border-top: 1px solid var(--border); padding-block: .75rem; }
  label { display: grid; min-width: 0; gap: .3rem; }
  select { min-width: 0; max-width: 100%; }
  summary { cursor: pointer; overflow-wrap: anywhere; }
  .digest { overflow-wrap: anywhere; }
</style>
