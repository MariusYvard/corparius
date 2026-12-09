<script>
  import { get, post } from "./api.js";
  import Processes from "./Processes.svelte";

  let { company, token, active, selected, lang, t } = $props();
  let items = $state([]);
  let busy = $state(false);
  let error = $state("");
  let retry = null;
  const endpoint = "/api/v1/deliverables";

  async function load(slug, credential) {
    try {
      const { deliverables } = await get(`${endpoint}?company=${encodeURIComponent(slug)}`, { token: credential });
      if (company === slug) items = deliverables;
    } catch (problem) {
      if (company === slug) error = problem.message;
    }
  }

  $effect(() => {
    items = [];
    error = "";
    if (active && company) void load(company, token);
  });

  async function create() {
    if (busy || !selected) return;
    const slug = company;
    const path = selected.path;
    const same = retry?.company === slug && retry?.path === path;
    const key = same ? retry.key : `${Date.now()}-${Math.random()}`;
    retry = { company: slug, path, key };
    busy = true;
    error = "";
    try {
      await post(endpoint, { company: slug, path, lang }, { token, idempotencyKey: key });
      retry = null;
      if (company === slug) await load(slug, token);
    } catch (problem) {
      if (company === slug) error = problem.message;
    } finally {
      busy = false;
    }
  }
</script>

<section class="card deliverables" aria-labelledby="deliverables-title">
  <div class="card-head">
    <h2 id="deliverables-title">{t("briefs.title")}</h2>
    {#if selected?.kind === "text"}
      <button class="primary" disabled={busy} onclick={create}>{t("briefs.create")}</button>
    {/if}
  </div>
  {#if error}<p role="alert" class="banner danger">{error}</p>{/if}
  {#if busy}<p role="status">{t("briefs.working")}</p>{/if}
  {#if !items.length}<p class="muted">{t("briefs.empty")}</p>{/if}
  {#each items as item (item.id)}
    <details>
      <summary>
        <strong>{item.source.path}</strong>
        <span class="muted">{new Date(item.started_at * 1000).toLocaleString(lang)}</span>
      </summary>
      {#if item.result?.brief}
        <p>{item.result.brief.summary}</p>
        <ul>{#each item.result.brief.points as point}<li>{point}</li>{/each}</ul>
        {#if item.result.provider === "fixture"}
          <p class="muted">{t("briefs.fixture")}</p>
        {/if}
      {:else}
        <p role="status">{t("briefs.state." + (item.result?.error || item.state))}</p>
      {/if}
      <details>
        <summary>{t("briefs.source")}</summary>
        <p class="digest mono">{item.source.sha256}</p>
        <pre>{item.source.text}</pre>
      </details>
    </details>
  {/each}
</section>

<Processes {company} {token} {active} candidates={items} {lang} {t} />

<style>
  .deliverables > details { border-top: 1px solid var(--border); padding-block: .75rem; }
  summary { cursor: pointer; overflow-wrap: anywhere; }
  summary span { margin-inline-start: .5rem; }
  .digest { overflow-wrap: anywhere; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
