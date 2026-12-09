<script>
  import { get, post } from "./api.js";

  let { token, t, close } = $props();
  const endpoint = "/api/v1/practice";
  let checkpoint = $state(null);
  let failure = $state("");
  let busy = $state(false);
  let stage = $derived(checkpoint?.stage);
  let finished = $derived(stage === "approved" || stage === "rejected");

  async function refresh(credential) {
    try {
      checkpoint = await get(endpoint, { token: credential });
    } catch (error) {
      failure = error.message;
    }
  }

  $effect(() => { void refresh(token); });

  async function submit(action) {
    if (busy) return;
    busy = true;
    failure = "";
    try {
      checkpoint = await post(endpoint, { action, version: checkpoint.version }, { token });
    } catch (error) {
      failure = error.status === 409 ? t("practice.changed") : error.message;
      if (error.status === 409) await refresh(token);
    } finally {
      busy = false;
    }
  }
</script>

<section class="card exercise" aria-labelledby="practice-title">
  <div class="card-head">
    <div>
      <h1 id="practice-title" tabindex="-1">{t("practice.title")}</h1>
      <p class="desc">{t("practice.intro")}</p>
    </div>
    <button type="button" class="quiet" onclick={close}>{t("practice.leave")}</button>
  </div>
  {#if failure}
    <p class="banner danger" role="alert">{failure}</p>
  {/if}
  {#if !stage}
    {#if failure}
      <button onclick={() => { failure = ""; void refresh(token); }}>{t("conn.retry")}</button>
    {:else}
      <p role="status">{t("docs.reading")}</p>
    {/if}
  {:else}
    <ol class="practice-steps" aria-label={t("practice.title")}>
      {#each [t("practice.stepCreate"), t("practice.stepRun"), t("practice.stepReview")] as label, i}
        <li aria-current={i === (stage === "welcome" ? 0 : stage === "ready" ? 1 : 2) ? "step" : undefined}>
          {label}
        </li>
      {/each}
    </ol>
    <div class="practice-content" aria-live="polite">
      <h2>{t("practice.company")}</h2>
      <p>{t("practice.brief")}</p>
      {#if stage === "review" || finished}
        <dl>
          <div><dt>{t("practice.stepRun")}</dt><dd>{t("practice.simulatedRun")}</dd></div>
          <div><dt>{t("practice.stepReview")}</dt><dd>{t("practice.decision")}</dd></div>
        </dl>
        <blockquote>{t("practice.message")}</blockquote>
        {#if finished}
          <p role="status">{stage === "approved" ? t("practice.approved") : t("practice.rejected")}</p>
        {/if}
      {/if}
    </div>
    <div class="actions">
      {#if stage === "welcome"}
        <button class="primary" disabled={busy} onclick={() => submit("create")}>{t("practice.create")}</button>
      {:else if stage === "ready"}
        <button class="primary" disabled={busy} onclick={() => submit("run")}>{t("practice.run")}</button>
      {:else if stage === "review"}
        <button class="primary" disabled={busy} onclick={() => submit("approve")}>{t("practice.approve")}</button>
        <button disabled={busy} onclick={() => submit("reject")}>{t("practice.reject")}</button>
      {:else if finished}
        <button disabled={busy} onclick={() => submit("restart")}>{t("practice.restart")}</button>
      {/if}
    </div>
  {/if}
</section>

<style>
  .exercise { width: min(100%, 48rem); margin: 0 auto; }
  h1, h2 { margin: 0; }
  .practice-steps { display: flex; flex-wrap: wrap; gap: .5rem 2rem; margin-block: 1.5rem; padding-left: 1.3rem; }
  .practice-steps li { color: var(--muted); }
  .practice-steps li[aria-current] { color: var(--text); font-weight: 600; }
  .practice-content { border-block: 1px solid var(--border); padding-block: 1rem; margin-bottom: 1rem; }
  dt { color: var(--muted); }
  dd { margin: 0 0 .75rem; }
  blockquote { margin-inline: 0; padding-left: .85rem; border-left: 2px solid var(--select); }
</style>
