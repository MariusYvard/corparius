<script>
  import { tick } from "svelte";
  import TabIcon from "./TabIcon.svelte";

  let { entries, current, t, onPick } = $props();
  let dialog = $state.raw(null);
  let search = $state.raw(null);
  let results = $state.raw(null);
  let query = $state("");
  const normalize = value => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
  let matches = $derived.by(() => {
    const terms = normalize(query.trim()).split(/\s+/);
    return entries.filter(({ id }) => {
      const text = normalize(`${t("nav." + id)} ${t("sub." + id)}`);
      return terms.every(term => text.includes(term));
    });
  });

  export async function open() {
    if (!dialog || document.querySelector("dialog[open]")) return;
    query = "";
    dialog.showModal();
    await tick();
    search?.focus();
  }

  function choose(id) {
    dialog.close();
    onPick(id);
  }

  function searchKey(event) {
    if (event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
    } else if (event.key === "Enter" && matches.length) {
      event.preventDefault();
      choose(matches[0].id);
    } else if (event.key === "ArrowDown" && matches.length) {
      event.preventDefault();
      results?.querySelector("button")?.focus();
    }
  }
</script>

<dialog class="section-picker" bind:this={dialog} aria-labelledby="workspace-jump-title">
  <div class="picker-head">
    <h2 id="workspace-jump-title">{t("shell.navigate")}</h2>
    <button type="button" class="quiet dismiss" aria-label={t("shell.close")} onclick={() => dialog.close()}>×</button>
  </div>
  <input type="search" bind:this={search} bind:value={query} aria-label={t("shell.find")}
    placeholder={t("shell.find")} onkeydown={searchKey} />
  {#if matches.length}
    <ul class="picker-list" bind:this={results}>
      {#each matches as entry (entry.id)}
        <li><button type="button" aria-current={entry.id === current ? "page" : undefined} onclick={() => choose(entry.id)}>
          <TabIcon id={entry.id} />
          <span><strong>{t("nav." + entry.id)}</strong><small>{t("sub." + entry.id)}</small></span>
          <span class="end" aria-hidden="true">→</span>
        </button></li>
      {/each}
    </ul>
  {:else}
    <p role="status">{t("shell.noMatches")}</p>
  {/if}
</dialog>

<style>
  .section-picker { width: min(36rem, calc(100vw - 1.5rem)); max-height: 85vh; margin: auto; padding: 1rem; border: 1px solid var(--border-ui); border-radius: .85rem; background: var(--surface); color: var(--text); box-shadow: var(--shadow); }
  .section-picker::backdrop { background: color-mix(in srgb, var(--bg) 68%, transparent); backdrop-filter: blur(3px); }
  .picker-head { display: flex; justify-content: space-between; align-items: center; gap: .75rem; }
  .picker-head h2 { margin: 0; font-size: 1.08rem; }
  .dismiss { font-size: 1.25rem; min-width: 2.75rem; min-height: 2.75rem; padding: .3rem; }
  input { appearance: none; width: 100%; min-height: 2.75rem; margin-top: .75rem; padding: .55rem .65rem; border: 1px solid var(--border-ui); border-radius: .55rem; background: var(--well); color: var(--text); }
  .picker-list { list-style: none; margin: .55rem 0 0; padding: .25rem; max-height: min(56vh, 25rem); overflow: auto; }
  .picker-list button { display: grid; width: 100%; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: .65rem; min-height: 3rem; padding: .5rem; border: 0; text-align: left; background: transparent; white-space: normal; overflow-wrap: anywhere; }
  .picker-list button:hover, .picker-list button[aria-current="page"] { background: var(--select-soft); }
  .picker-list button:focus-visible { outline-offset: -2px; }
  .picker-list strong, .picker-list small { display: block; }
  .picker-list small, .end, .section-picker > p { color: var(--muted); }
</style>
