<script>
  /**
   * The shell: pick a company, pick a language, hold the credential, show a tab.
   *
   * One tab so far, and that is deliberate — the plan's order is tab by tab so each one can be
   * looked at in a browser as it lands. A styled empty frame would say less about whether the
   * direction is right than one page an operator can actually read.
   *
   * Two things it does before anything else, and both come from the v1 contract:
   *
   *   * `GET /api/v1/meta` — the versions, so this can refuse a core too old for it rather than
   *     failing one request at a time, and `capabilities`, so a button is hidden instead of
   *     discovering a 404;
   *   * `GET /api/session` — whether a credential is required at all. Still the legacy path, and
   *     the one place this console reads one: it is the resource that exists to be readable before
   *     you can authenticate, and it has no v1 spelling yet.
   */
  import { onMount, tick } from "svelte";
  import TabIcon from "./TabIcon.svelte";
  import CEO from "./CEO.svelte";
  import Documents from "./Documents.svelte";
  import Operations from "./Operations.svelte";
  import Plugins from "./Plugins.svelte";
  import Overview from "./Overview.svelte";
  import Practice from "./Practice.svelte";
  import Providers from "./Providers.svelte";
  import Settings from "./Settings.svelte";
  import Showcase from "./Showcase.svelte";
  import Workflows from "./Workflows.svelte";
  import Knowledge from "./Knowledge.svelte";
  import { get, post, Refused } from "./api.js";
  import { LANGUAGES, load, translator } from "./i18n.js";
  import { loadTheme } from "./theme.js";
  // The mark as geometry rather than as a bitmap; see `Mark.svelte` for why the raster went.
  import Mark from "./Mark.svelte";
  import Segmented from "./Segmented.svelte";
  import Ticked from "./Ticked.svelte";
  import WorkspaceJump from "./WorkspaceJump.svelte";

  // The starting language is resolved and its table awaited in `main.js`, before this mounts, so
  // the first paint is already in the right language.
  let { lang: initial } = $props();
  // svelte-ignore state_referenced_locally
  // Capturing the initial value is the intent, not a slip: `main.js` resolves the starting language
  // and awaits its table before mounting, and from here on the switcher below owns `lang`. The
  // warning is right to fire by default — reading a prop non-reactively usually is a mistake — so it
  // is silenced with the reason rather than left to sit in the build output where the next one hides.
  let lang = $state(initial);
  let t = $derived(translator(lang));

  let meta = $state(null);
  let companies = $state([]);
  let company = $state(localStorage.getItem("corparius-company") || "");
  let token = $state(localStorage.getItem("corparius-token") || "");
  let tokenRequired = $state(false);
  let failure = $state(null);
  let booting = $state(false);
  let bootToken;
  let bootSequence = 0;
  let jump = $state.raw(null);
  let tabRail = $state.raw(null);
  let pageTitle = $state.raw(null);
  let practiceOpen = $state(new URLSearchParams(location.search).get("practice") === "1");
  let showcaseId = $state(new URLSearchParams(location.search).get("showcase") || "");

  function showShowcase(id) {
    showcaseId = id;
    const url = new URL(location.href);
    if (id) url.searchParams.set("showcase", id);
    else url.searchParams.delete("showcase");
    history.replaceState(history.state, "", url);
  }

  function showPractice(open) {
    practiceOpen = open;
    const url = new URL(location.href);
    if (open) url.searchParams.set("practice", "1");
    else url.searchParams.delete("practice");
    history.replaceState(history.state, "", url);
  }

  // Making a company, from the header that switches between them. There was no way to do it from
  // this console at all: the picker listed what existed and stopped there, so the answer to "start a
  // second company" was the terminal or the old page. Three fields, which is what
  // `company.validate` actually requires: a name, what it sells, and a line about it. Everything
  // else takes a default from the same validator the editor uses, because a wizard that asked for
  // twelve would be a wall in front of the one gesture that has to be easy.
  let making = $state(false);
  let madeName = $state("");
  let madeLine = $state("");
  let madeProduct = $state("");
  let makeFailed = $state("");
  let makeBusy = $state(false);
  let dialog = $state(null);

  // The flag drives the element, in one place. Calling `showModal()` on an element that is already
  // open throws, and `close()` on a closed one fires `close` again, so both are guarded: this effect
  // has to be able to run whenever anything else in the component changes.
  $effect(() => {
    if (!dialog) return;
    if (making && !dialog.open) dialog.showModal();
    if (!making && dialog.open) dialog.close();
  });

  // The contract this build was written against. A core that answers a different number is not
  // one this console can talk to, and saying so beats failing one request at a time.
  const SPEAKS = 1;

  // The tabs that exist, in the order they are rebuilt. One per commit, so each can be looked at in
  // a browser as it lands — a styled empty frame would say less about whether the direction is right
  // than one page an operator can read. The remaining `nav.*` keys are in the table already and get
  // their entry when their component does; listing a name with nothing behind it would be a tab that
  // opens onto nothing, which is the same lie as a button that does nothing.
  const TABS = [
    { id: "overview", component: Overview },
    { id: "workflows", component: Workflows },
    { id: "knowledge", component: Knowledge },
    { id: "operations", component: Operations },
    { id: "documents", component: Documents },
    { id: "providers", component: Providers },
    { id: "ceo", component: CEO },
    { id: "settings", component: Settings },
    { id: "plugins", component: Plugins },
  ];
  const savedTab = localStorage.getItem("corparius-tab");
  const initialTab = TABS.find(entry => entry.id === savedTab)?.id ?? TABS[0].id;
  let tab = $state(initialTab);
  let shown = $derived(TABS.find((entry) => entry.id === tab) ?? TABS[0]);
  let canNavigate = $derived(meta?.api_version === SPEAKS && company && !practiceOpen && !showcaseId &&
    !(tokenRequired && !token) && !failure);

  /**
   * Which panels exist in the document. A panel is built the first time it is *wanted* and is never
   * torn down again.
   *
   * ## Why this replaced `{#key shown.id}`
   *
   * Keying on the tab id remounted the component on every switch, which threw away its data and left
   * an empty frame on screen until the fetch came back. Measured on the real console, panel height in
   * the frames after a click:
   *
   * ```text
   *   operations   49px → 578px at 146ms → 610px at 238ms
   *   providers    49px → 1479px at 149ms → 1598px at 2173ms   (the Ollama probe)
   *   settings     49px → 1380px at 119ms
   *   plugins      49px → 641px at 61ms
   * ```
   *
   * Four of seven tabs opened as a 49-pixel shell and then grew by a factor of twelve to thirty. That
   * is what "loading in fits and starts" is, mechanically: not a slow request — 61ms is not slow —
   * but a layout that starts at nothing and jumps to its real size after it. And the data was already
   * in `api.js`'s cache, so most of those refetches answered 304 and rebuilt a view that had been
   * thrown away for nothing.
   *
   * The remount was there for a real reason, stated in the comment it replaces: two tabs poll
   * different resources on different cadences, and a component left mounted would keep polling the
   * wrong endpoints. That is answered directly instead — every tab takes `active`, and a poller that
   * is not the current tab is torn down while its state stays. The interval is what must stop; the
   * rendered view is what must not.
   */
  let built = $state([initialTab]);

  function want(id) {
    if (!built.includes(id)) built = [...built, id];
  }

  function pickTab(id) {
    if (!TABS.some(entry => entry.id === id)) return;
    want(id);
    tab = id;
    localStorage.setItem("corparius-tab", id);
  }

  async function revealTab(id) {
    pickTab(id);
    await tick();
    pageTitle?.focus();
    pageTitle?.scrollIntoView({ block: "start" });
  }

  function navigateTabs(event, id) {
    const index = TABS.findIndex(entry => entry.id === id);
    const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 };
    if (!Object.hasOwn(moves, event.key)) return;
    event.preventDefault();
    const next = TABS[(moves[event.key] + TABS.length) % TABS.length];
    tabRail?.querySelector(`#tab-${next.id}`)?.focus();
  }

  $effect(() => {
    const item = tabRail?.querySelector(`#tab-${tab}`);
    if (!item) return;
    const bar = tabRail.getBoundingClientRect();
    const box = item.getBoundingClientRect();
    if (box.left < bar.left) tabRail.scrollLeft += box.left - bar.left;
    if (box.right > bar.right) tabRail.scrollLeft += box.right - bar.right;
  });

  function openSections(event) {
    if (!canNavigate || !(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLowerCase() !== "k") return;
    if (document.querySelector("dialog[open]")) return;
    event.preventDefault();
    jump?.open();
  }

  async function choose(next) {
    await load(next);
    lang = next;
    localStorage.setItem("corparius-lang", next);
    document.documentElement.lang = next;
  }

  function pickCompany(slug) {
    company = slug;
    localStorage.setItem("corparius-company", slug);
  }

  function saveToken(value) {
    token = value.trim();
    localStorage.setItem("corparius-token", token);
    boot();
  }

  async function boot() {
    const credential = token;
    if (booting && bootToken === credential) return;
    const sequence = ++bootSequence;
    bootToken = credential;
    booting = true;
    try {
      const session = await get("/api/session", { revalidate: false });
      if (sequence !== bootSequence) return;
      tokenRequired = Boolean(session.token_required);
      const currentMeta = await get("/api/v1/meta");
      if (sequence !== bootSequence) return;
      if (currentMeta.api_version !== SPEAKS || (tokenRequired && !credential)) {
        meta = currentMeta;
        failure = null;
        return;
      }
      const list = await get("/api/v1/companies", { token: credential });
      if (sequence !== bootSequence) return;
      companies = list.companies ?? [];
      // The theme, here rather than in the tab that edits it. It is stored on this corparius so it
      // follows the operator; reading it only when Settings mounts meant every other tab rendered
      // dark first and then changed under them.
      loadTheme(credential);
      if (!companies.includes(company)) pickCompany(companies[0] ?? "");
      meta = currentMeta;
      failure = null;
    } catch (e) {
      if (sequence === bootSequence) failure = e instanceof Refused ? e : new Refused(0, { error: { message: String(e) } });
    } finally {
      if (sequence === bootSequence) booting = false;
    }
  }

  async function makeCompany() {
    const name = madeName.trim();
    if (!name || makeBusy) return;
    makeBusy = true;
    makeFailed = "";
    try {
      // `lang` goes with it: a company created from the French console writes French, and the
      // charter, the site copy and every agent prompt read that field. Leaving it out would make
      // the operator's own language a setting they have to find afterwards.
      const made = await post(
        "/api/v1/companies",
        { name, product: madeProduct.trim(), one_liner: madeLine.trim(), lang },
        { token },
      );
      companies = made.companies ?? [...companies, made.slug];
      pickCompany(made.slug);
      making = false;
      madeName = "";
      madeLine = "";
      madeProduct = "";
      await revealTab("overview");
    } catch (e) {
      // Kept in the dialog rather than thrown at the page: a refused name is something to correct
      // in the field it came from, and replacing the console with an error screen would lose it.
      makeFailed = e instanceof Refused ? e.message : String(e);
    } finally {
      makeBusy = false;
    }
  }

  onMount(() => {
    document.documentElement.lang = lang;
    boot();
  });

  // While the core is unreachable, keep asking. A restart takes a few seconds and the console finding
  // that out by itself is the difference between "it broke" and "it was busy". Only while `failure` is a
  // transport failure — a 401 or a version mismatch is an answer, and retrying an answer is a loop.
  $effect(() => {
    if (!failure || failure.code) return;
    const timer = setInterval(boot, 3000);
    return () => clearInterval(timer);
  });
</script>

<svelte:window onkeydown={openSections} />
<div class="shell">
<header class="top">
  <div class="wrap">
    <div class="brand">
      <Mark />
      <span class="name">corparius</span>
      <span class="dim">{t("brand.console")}</span>
    </div>
    <span class="spacer"></span>
    {#if companies.length > 1}
      <select class="workspace-company"
        aria-label={t("header.company")}
        value={company}
        onchange={(e) => pickCompany(e.currentTarget.value)}
      >
        {#each companies as slug}<option value={slug}>{slug}</option>{/each}
      </select>
    {:else if companies.length === 1}
      <span class="workspace-company company-tag" title={company}>
        <span class="sr-only">{t("header.company")}</span>{company}
      </span>
    {/if}
    <!-- Outside the `length > 1` guard on purpose: an operator with exactly one company has no
         picker, and they are the one most likely to want a second.

         `wiz.newOption` rather than a new string. The old page put "+ New company…" *inside* the
         picker as an extra option, which is where an operator learned to look for it, and the
         wording is theirs. It is a button here because a `<select>` that sometimes performs an
         action instead of selecting is a control that lies about what it is. -->
    <button class="quiet new-co" onclick={() => (making = true)}>{t("wiz.newOption")}</button>
    <!-- The shared control: one outline, one seam, one answer. Two loose buttons said the two
         languages were two independent toggles — and this component's own copy of the rule was the
         reason the *unselected* segment read as active in light mode. -->
    <Segmented
      label="language"
      quiet
      value={lang}
      options={LANGUAGES.map((code) => ({ value: code, label: code }))}
      onpick={choose}
    />
  </div>
</header>

<!-- A real `<dialog>`, driven by `showModal()` rather than by the `open` attribute. The distinction
     is the whole reason to use the element: `open` renders it in the normal flow with no backdrop,
     no focus trap and no Escape, which is a `<div>` wearing a dialog's name. `showModal()` is what
     the platform gives, and every one of those behaviours written by hand is a thing to get wrong.
     `onclose` keeps the flag in step with the dismissals this component never hears about. -->
<dialog class="make-co" bind:this={dialog} onclose={() => (making = false)}>
  <form
    onsubmit={(e) => {
      e.preventDefault();
      makeCompany();
    }}
  >
    <h2>{t("company.new")}</h2>
    <p class="muted">{t("wiz.desc")}</p>
    <label for="new-co-name">{t("wiz.name")}</label>
    <!-- svelte-ignore a11y_autofocus -->
    <input id="new-co-name" bind:value={madeName} autocomplete="off" autofocus required />
    <!-- The product, and it is not optional however much a two-field dialog would like it to be:
         `company.validate` refuses an offer with no product, so a form that omitted it would post,
         be refused, and show "offer.product is required" to somebody who was never asked. Measured
         against the running console, which is how it was found. -->
    <label for="new-co-product">{t("wiz.product")}</label>
    <input
      id="new-co-product"
      bind:value={madeProduct}
      placeholder={t("wiz.productPh")}
      autocomplete="off"
      required
    />
    <label for="new-co-line">{t("company.oneLiner")}</label>
    <input id="new-co-line" bind:value={madeLine} autocomplete="off" />
    {#if makeFailed}<p class="bad">{makeFailed}</p>{/if}
    <div class="row">
      <button type="button" class="quiet" onclick={() => (making = false)}>{t("task.cancel")}</button>
      <button
        type="submit"
        class="primary"
        disabled={makeBusy || !madeName.trim() || !madeProduct.trim()}
      >
        {t("wiz.create")}
      </button>
    </div>
  </form>
</dialog>

{#if canNavigate}
  <!-- `role="tablist"` on a `div`, not on the `<nav>` it started as: `nav` already carries an
       implicit `navigation` role and Svelte's a11y pass says so. Full pattern rather than half of
       it — `aria-controls` and a `tabpanel` — because tabs a screen reader cannot follow are
       decoration, and the shipped page had this right.

       It lives outside `main` and spans the window, which is what the 46rem column could not do: a
       tab strip inset in a narrow column reads as a widget on a page rather than as the navigation
       of an application. -->
  <nav class="tabs" aria-label={t("brand.console")}>
    <div class="wrap nav-shell">
      <div class="tab-strip" bind:this={tabRail} role="tablist" aria-label={t("brand.console")}>
        {#each TABS as entry (entry.id)}
          <button
          role="tab"
          id={`tab-${entry.id}`}
          aria-controls={`panel-${entry.id}`}
          aria-selected={tab === entry.id}
          tabindex={tab === entry.id ? 0 : -1}
          onclick={() => pickTab(entry.id)}
          onkeydown={(event) => navigateTabs(event, entry.id)}
          onpointerenter={() => want(entry.id)}
          onfocus={() => want(entry.id)}
        >
          <TabIcon id={entry.id} />{t("nav." + entry.id)}
          </button>
        {/each}
      </div>
      <button class="section-jump quiet" type="button" aria-haspopup="dialog" aria-keyshortcuts="Control+k Meta+k"
        aria-label={`${t("shell.navigate")} · ${t("nav." + shown.id)}`} onclick={() => jump?.open()}>
        <span class="jump-desktop">{t("shell.navigate")}</span>
        <span class="jump-mobile"><TabIcon id={shown.id} />{t("nav." + shown.id)}</span>
        <span aria-hidden="true">⌄</span>
      </button>
    </div>
  </nav>
  <WorkspaceJump entries={TABS} current={tab} {t} onPick={revealTab} bind:this={jump} />
{/if}

<main class="wrap">
  {#if failure?.code === "unauthenticated" || (tokenRequired && !token)}
    <!-- The one form this console has. `unauthenticated` is a code, not a sentence, which is why
         this branch can exist at all: the old page matched on prose. -->
    <section class="card gate" aria-busy={booting}>
      <h2>{t("token.needed")}</h2>
      <form
        onsubmit={(e) => {
          e.preventDefault();
          saveToken(e.currentTarget.elements.token.value);
        }}
      >
        <input name="token" type="password" required aria-label={t("token.placeholder")} placeholder={t("token.placeholder")} />
        <button class="primary" type="submit" disabled={booting}>{t("token.save")}</button>
      </form>
    </section>
  {:else if failure}
    <!-- A state, not a banner. When the core is not answering there is nothing else on the page, so a red
         strip in the top-left corner of an empty window was the whole design of the most common failure
         an operator will ever see. It says what happened, what it probably is, and keeps trying — a
         restarting server comes back on its own, and having to press reload to find that out is the
         console making its problem the operator's. -->
    <section class="down" aria-busy={booting}>
      <Mark size={44} />
      <h1>{t("conn.title")}</h1>
      <p class="desc"><Ticked text={t("conn.hint")} /></p>
      <p class="reason mono" role="alert">{failure.message}</p>
      <div class="actions">
        <button class="primary" onclick={boot} disabled={booting}>{t("conn.retry")}</button>
        {#if !failure.code}<span class="muted small">{t("conn.retrying")}</span>{/if}
      </div>
    </section>
  {:else if meta && meta.api_version !== SPEAKS}
    <!-- Refusing once, by version, rather than failing one request at a time. This is the whole
         reason `meta` carries three of them. -->
    <p class="banner danger" role="alert">
      {t("shell.version").replace("{expected}", String(SPEAKS)).replace("{actual}", String(meta.api_version))}
    </p>
  {:else if !meta}
    <p class="muted" role="status">{t("shell.loading")}</p>
  {:else if showcaseId}
    <Showcase {token} {t} {lang} runId={showcaseId} onRun={showShowcase} close={() => showShowcase("")} />
  {:else if practiceOpen}
    <Practice {token} {t} close={() => showPractice(false)} />
  {:else if !company}
    <section class="card gate">
      <h1>{t("wiz.title")}</h1>
      <div class="actions">
        <button class="primary" onclick={() => (making = true)}>{t("company.new")}</button>
        <button type="button" onclick={() => showPractice(true)}>{t("practice.open")}</button>
        <button type="button" onclick={() => showShowcase("1")}>{t("showcase.open")}</button>
      </div>
    </section>
  {:else}
    <!-- The heading is `shown`, the panels are `built`. Only one is ever visible; the others keep
         their scroll position, their open rows and their filter text, which is the second half of
         what "instant" means to somebody clicking back and forth. -->
    <!-- The page's own top. Every tab went from a 76px header straight into a card, so the largest
         text on any screen was a 16.5px card title and nothing said where you were but a 2px tab
         underline. The subtitle is a key per tab rather than a reused sentence: seven tabs that all
         describe themselves the same way describe none of themselves. -->
    <header class="page-head">
      <h1 tabindex="-1" bind:this={pageTitle}>{t("nav." + shown.id)}</h1>
      <p class="desc">{t("sub." + shown.id)}</p>
      {#if shown.id === "overview"}
        <details class="demo-menu">
          <summary>{t("shell.demos")}</summary>
          <div class="actions">
            <button type="button" class="quiet" onclick={() => showPractice(true)}>{t("practice.open")}</button>
            <button type="button" class="quiet" onclick={() => showShowcase("1")}>{t("showcase.open")}</button>
          </div>
        </details>
      {/if}
    </header>
    {#each TABS as entry (entry.id)}
      {#if built.includes(entry.id)}
        <!-- `enter` plays once, when the panel is built, because that is the only time there is
             anything to cover: a return visit has its content already and an animation on it would
             be 440ms of theatre in front of a view that was ready. -->
        <div
          class="enter"
          role="tabpanel"
          id={`panel-${entry.id}`}
          aria-labelledby={`tab-${entry.id}`}
          hidden={entry.id !== tab}
        >
          <!-- `onTab` lets a card whose call to action is "Open Providers" actually open it. Only
               Overview reads it; the others ignore an extra prop.
               `active` is the half that lets a panel survive being left: it says whether this is the
               tab in front of the operator, and every poller in here is torn down when it is not. -->
          {#key company}
            <entry.component
              capabilities={meta.capabilities}
              {lang}
              {company}
              {token}
              active={entry.id === tab}
              onTab={revealTab}
            />
          {/key}
        </div>
      {/if}
    {/each}
  {/if}
</main>

<footer class="foot">
  <div class="wrap"><div class="rule">
  {#if meta}
    v{meta.app_version} · api {meta.api_version} · schema {meta.schema_version}
    {#if !meta.capabilities.durable_jobs}<span> · no durable jobs</span>{/if}
  {/if}
  </div></div>
</footer>
</div>

<style>
  /* Only what belongs to the shell. Everything shared — the card, the buttons, the inputs, the tab
     strip, the wrap — is in `console.css`, because eight components each growing their own `.card`
     is how they drifted apart in the first place. */

  /* The credential form is the one thing an operator may see before anything else, so it is centred
     and narrow rather than a full-width card with an input floating at the top of it. */
  .gate { max-width: 30rem; margin: 8vh auto 0; }

  /* The unreachable state: centred, in the middle of the window, with the mark to say the console itself
     is fine and it is the server that is missing. */
  .down {
    max-width: 34rem;
    margin: 12vh auto 0;
    display: grid;
    justify-items: center;
    text-align: center;
    gap: 14px;
  }
  .down h1 { font-size: 21px; font-weight: 650; letter-spacing: -0.015em; }
  .down .desc { margin: 0; }
  .down .reason { color: var(--danger); background: var(--danger-soft); border-radius: 8px; padding: 7px 12px; }
  .down .actions { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; justify-content: center; }
  .gate form { display: flex; gap: 8px; }
  .gate input { flex: 1; }
</style>
