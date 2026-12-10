<script>
  import { get, post } from "./api.js";
  import { fill } from "./i18n.js";

  let { active, token, t, workflowFixture = false } = $props();
  const endpoint = "/api/v1/evaluation";
  let reports = $state([]);
  let busy = $state(false);
  let error = $state("");
  let latest = $derived(["fixture", "local", "workflow-fixture"].map((mode) => reports.find((r) => r.mode === mode)));

  async function load(credential) {
    try {
      reports = (await get(endpoint, { token: credential })).reports;
    } catch (problem) {
      error = problem.message;
    }
  }

  $effect(() => { if (active) void load(token); });

  async function run(mode) {
    if (busy) return;
    busy = true;
    error = "";
    try {
      await post(endpoint, { mode }, { token });
      await load(token);
    } catch (problem) {
      error = problem.message;
    } finally {
      busy = false;
    }
  }
</script>

<section class="card checks" aria-labelledby="evaluation-title">
  <h2 id="evaluation-title">{t("evaluation.title")}</h2>
  <p class="desc">{t("evaluation.desc")}</p>
  <div class="actions">
    <button class="primary" disabled={busy} onclick={() => run("fixture")}>{t("evaluation.fixtures")}</button>
    <button disabled={busy} onclick={() => run("local")}>{t("evaluation.local")}</button>
    {#if workflowFixture}
      <button disabled={busy} onclick={() => run("workflow-fixture")}>{t("evaluation.workflows")}</button>
    {/if}
  </div>
  {#if busy}<p role="status">{t("docs.reading")}</p>{/if}
  {#if error}<p role="alert" class="banner danger">{error}</p>{/if}
  {#each latest as report}
    {#if report}
      <details>
        <summary>{t("evaluation.mode." + report.mode)} · {t("evaluation.state." + report.status)}</summary>
        <p>{report.suite} · {fill(t("evaluation.score"), {
          n: report.checks.filter((check) => check.passed).length,
          total: report.checks.length,
        })}</p>
        {#if report.model}
          <p>{report.provider} · {report.model} · {fill(t("evaluation.tokens"), { n: report.tokens })}</p>
        {/if}
        <ul>
          {#each report.checks as check}
            <li>{t("evaluation.case." + check.id)} · {t(check.passed ? "evaluation.state.passed" : "evaluation.state.failed")}</li>
          {/each}
        </ul>
      </details>
    {/if}
  {/each}
</section>

<style>
  details { margin-top: .75rem; border-top: 1px solid var(--border); padding-top: .75rem; }
  summary { cursor: pointer; }
</style>
