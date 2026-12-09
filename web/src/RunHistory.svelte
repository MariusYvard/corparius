<script>
  import { fill } from "./i18n.js";
  import { downloadJson } from "./download.js";

  let { jobs, lang, t } = $props();
  let state = $state("");
  let expanded = $state(false);
  const states = ["running", "done", "limited", "cancelled", "interrupted", "failed"];
  const attention = ["token_budget", "model_unreachable", "circuit_breaker"];
  let receipts = $derived(jobs.map((job) => job.receipt).filter(Boolean));
  let matches = $derived(receipts.filter((run) => !state || displayState(run) === state));
  let visible = $derived(expanded ? matches : matches.slice(0, 5));
  let date = $derived(new Intl.DateTimeFormat(lang, {
    dateStyle: "medium", timeStyle: "short",
  }));
  let number = $derived(new Intl.NumberFormat(lang));

  function displayState(run) {
    return run.state === "done" && attention.includes(run.end_reason)
      ? "limited"
      : run.state;
  }

  function shade(run) {
    if (run.state === "failed") return "danger";
    if (run.state === "interrupted" || attention.includes(run.end_reason)) return "warn";
    return run.state === "done" || run.state === "running" ? "ok" : "";
  }

  function display(value) {
    return value == null ? t("journal.unavailable") : number.format(value);
  }

  function models(run) {
    if (run.model_modes?.length === 2) return t("journal.mixed");
    if (run.model_modes?.includes("mock")) return t("journal.mock");
    if (run.model_modes?.includes("configured")) return t("journal.configured");
    return t("journal.unavailable");
  }

</script>

<section class="card journal" aria-labelledby="run-history-title">
  <div class="journal-head">
    <h2 id="run-history-title">{t("journal.title")}</h2>
    {#if receipts.length}
      <label>
        <span>{t("journal.filter")}</span>
        <select bind:value={state} onchange={() => { expanded = false; }}>
          <option value="">{t("journal.all")}</option>
          {#each states as option}
            <option value={option}>{t("journal.state." + option)}</option>
          {/each}
        </select>
      </label>
    {/if}
  </div>
  {#if !receipts.length}
    <p class="muted">{t("journal.empty")}</p>
  {:else}
    <p class="muted journal-count">
      {fill(t("journal.count"), { n: visible.length, total: receipts.length })}
    </p>
    {#each visible as run (run.run_id)}
      <details>
        <summary>
          <time datetime={new Date(run.started_at * 1000).toISOString()}>
            {date.format(run.started_at * 1000)}
          </time>
          <span class="badge {shade(run)}">{t("journal.state." + displayState(run))}</span>
        </summary>
        <dl>
          <div><dt>{t("journal.requested")}</dt><dd>{run.loop
            ? fill(t("journal.loop"), { n: display(run.requested_ticks) })
            : display(run.requested_ticks)}</dd></div>
          <div><dt>{t("journal.executed")}</dt><dd>{display(run.ticks_run)}</dd></div>
          <div><dt>{t("journal.tokens")}</dt><dd>{display(run.tokens_used)}</dd></div>
          <div><dt>{t("journal.models")}</dt><dd>{models(run)}</dd></div>
          {#if run.end_reason}
            <div><dt>{t("journal.outcome")}</dt><dd>{t("journal.reason." + run.end_reason)}</dd></div>
          {/if}
          <div><dt>{t("journal.ended")}</dt><dd>{run.ended_at == null
            ? t("journal.unavailable") : date.format(run.ended_at * 1000)}</dd></div>
        </dl>
        {#if run.state !== "running"}
          <button type="button" onclick={() => downloadJson(`corparius-run-${run.run_id}.json`, run)}>
            {t("journal.download")}
          </button>
        {/if}
      </details>
    {/each}
    {#if !visible.length}<p class="muted">{t("journal.noMatch")}</p>{/if}
    {#if matches.length > 5}
      <button type="button" aria-expanded={expanded} onclick={() => { expanded = !expanded; }}>
        {t(expanded ? "journal.showLess" : "journal.showAll")}
      </button>
    {/if}
  {/if}
</section>

<style>
  .journal-head, label { display: flex; align-items: center; gap: .75rem; }
  .journal-head { justify-content: space-between; flex-wrap: wrap; }
  h2 { margin: 0; }
  label, .journal-count, dt { color: var(--muted); font-size: .875rem; }
  details { border-top: 1px solid var(--border); padding-block: .75rem; }
  details:last-child { padding-bottom: 0; }
  summary { cursor: pointer; }
  summary time { margin-inline: .35rem; }
  dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr)); gap: .75rem; }
  dd { margin: .25rem 0 0; }
</style>
