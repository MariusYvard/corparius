<script>
  let { t, failure = null, loading = false, said = "", retry } = $props();
  let retrying = $state(false);

  async function tryAgain() {
    if (retrying) return;
    retrying = true;
    try { await retry(); } finally { retrying = false; }
  }
</script>

{#if failure}
  <div class="panel-feedback banner danger">
    <p role="alert">{failure.message || failure} {#if failure.code}<code>{failure.code}</code>{/if}</p>
    {#if retry}
      <button type="button" class="quiet" onclick={tryAgain} disabled={retrying}>
        {t(retrying ? "shell.loading" : "conn.retry")}
      </button>
    {/if}
  </div>
{:else if loading}
  <p class="panel-loading" role="status">{t("shell.loading")}</p>
{:else if said}
  <p class="banner ok" role="status">{said}</p>
{/if}

<style>
  .panel-feedback { justify-content: space-between; flex-wrap: wrap; }
  .panel-feedback p { margin: 0; color: inherit; overflow-wrap: anywhere; min-width: 0; flex: 1 1 12rem; }
  .panel-loading { margin: 0; min-height: 3.25rem; display: flex; align-items: center; padding: .65rem .85rem; border: 1px solid var(--border); border-radius: .55rem; background: var(--surface); color: var(--muted); }
</style>
