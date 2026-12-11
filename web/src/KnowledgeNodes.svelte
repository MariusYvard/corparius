<script>
  import { tick } from "svelte";
  import { colors } from "./graph3d.js";

  let { copy, nodes, selected, filter = $bindable(""), onSelect } = $props();
  let dialog = $state.raw(null);
  let field = $state.raw(null);
  let results = $state.raw(null);
  let query = $state("");
  const normalize = value => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
  let kinds = $derived([...new Set(nodes.map(node => node.kind))]);
  let matches = $derived.by(() => {
    const search = normalize(query.trim());
    return nodes.filter(node =>
      (!filter || node.kind === filter) && normalize(`${node.title} ${copy[node.kind]}`).includes(search)
    );
  });

  export async function open() {
    if (!dialog || dialog.open) return;
    query = "";
    dialog.showModal();
    await tick();
    field?.focus();
  }

  function choose(node) {
    dialog.close();
    onSelect(node.id);
  }

  function searchKey(event) {
    if (event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
      return;
    }
    if (!matches.length) return;
    if (event.key === "Enter") {
      event.preventDefault();
      choose(matches[0]);
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      results?.querySelector("button")?.focus();
    }
  }
</script>

<dialog bind:this={dialog} aria-labelledby="knowledge-nodes-title">
  <div class="heading">
    <h3 id="knowledge-nodes-title">{copy.nodes}</h3>
    <button class="close" type="button" aria-label={copy.close} onclick={() => dialog.close()}>×</button>
  </div>
  <div class="filters">
    <input bind:this={field} bind:value={query} type="search" aria-label={copy.searchNode}
      placeholder={copy.searchNode} onkeydown={searchKey} />
    <select aria-label={copy.filter} bind:value={filter}>
      <option value="">{copy.all}</option>
      {#each kinds as kind}
        <option value={kind}>{copy[kind]}</option>
      {/each}
    </select>
  </div>
  {#if matches.length}
    <ul class="results" bind:this={results}>
      {#each matches as node (node.id)}
        <li><button type="button" aria-pressed={node.id === selected} onclick={() => choose(node)}>
          <i style:background={colors[node.kind]}></i>
          <strong>{node.title}</strong>
          <small>{copy[node.kind]}</small>
        </button></li>
      {/each}
    </ul>
  {:else}
    <p class="empty" role="status">{copy.noNodes}</p>
  {/if}
</dialog>

<style>
  dialog { width: min(32rem, calc(100vw - 2rem)); max-height: 85vh; margin: auto; padding: 1rem; border: 1px solid var(--border-ui); border-radius: .85rem; background: var(--surface); color: var(--text); box-shadow: var(--shadow); }
  dialog::backdrop { background: color-mix(in srgb, var(--bg) 65%, transparent); backdrop-filter: blur(3px); }
  .heading { display: flex; align-items: center; justify-content: space-between; gap: .75rem; }
  .heading h3 { margin: 0; color: var(--text); font-size: 1.05rem; text-transform: none; letter-spacing: normal; }
  .close { font-size: 1.25rem; min-width: 2.75rem; min-height: 2.75rem; padding: .25rem; }
  .filters { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: .55rem; margin-block: .75rem; }
  .filters input, .filters select { min-width: 0; min-height: 2.75rem; }
  .filters input { appearance: none; padding: .5rem .65rem; border: 1px solid var(--border-ui); border-radius: .5rem; background: var(--well); color: var(--text); }
  .results { list-style: none; padding: .2rem; margin: 0; max-height: min(45vh, 18rem); overflow: auto; }
  .results button { width: 100%; min-height: 2.75rem; padding: .45rem .55rem; border-color: transparent; background: transparent; text-align: left; display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: .6rem; }
  .results button:hover, .results button[aria-pressed="true"] { background: var(--select-soft); }
  .results strong { font-weight: 600; overflow-wrap: anywhere; }
  .results small, .empty { color: var(--muted); }
  .results i { display: block; width: .55rem; height: .55rem; border-radius: 50%; }
  .empty { margin: 1rem 0 .4rem; }
  @media (max-width: 390px) { .filters { grid-template-columns: minmax(0, 1fr); } }
</style>
