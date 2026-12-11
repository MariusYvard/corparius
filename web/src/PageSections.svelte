<script>
  let { label, items } = $props();

  function go(event, id) {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const heading = document.getElementById(id);
    if (!heading) return;
    event.preventDefault();
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "start" });
  }
</script>

{#if items.length > 1}
  <nav class="sections" aria-label={label}>
    {#each items as [id, title] (id)}
      <a href={`#${id}`} onclick={event => go(event, id)}>{title}</a>
    {/each}
  </nav>
{/if}

<style>
  .sections { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; padding: .3rem; padding-inline: .5rem; border: 1px solid var(--border); border-radius: .6rem; background: var(--surface); }
  a { display: inline-flex; align-items: center; min-height: 2rem; padding: .2rem .55rem; border-radius: .35rem; color: var(--text); font-size: .88rem; overflow-wrap: anywhere; }
  a:hover { background: var(--select-soft); }
  @media (max-width: 620px) { a { min-height: 2.75rem; } }
</style>
