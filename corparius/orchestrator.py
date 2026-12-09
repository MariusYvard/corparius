"""Scheduler (cadences) and Runtime (the tick loop that runs a company day).

A tick is one simulated hour. An agent is due when the tick is a multiple of its
cadence, so the roster is naturally staggered instead of firing all at once.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace

from . import curator, documents, housestyle, inbox, readiness
from .agents import Executor
from .config.permissions import PermissionEngine
from .config.settings import Settings
from .hitl import ApprovalGate
from .kernel import clock
from .kernel.records import AgentRole
from .providers import llm
from .providers.llm import UNREACHABLE, HybridRouter
from .roster import ROSTER, AgentSpec
from .safety import CircuitBreaker, TokenBudget
from .skills import SkillLoader

log = logging.getLogger("corparius.orchestrator")


@dataclass
class RunContext:
    company: dict
    tick: int
    budget: TokenBudget
    breaker: CircuitBreaker
    data_path: str = "./data"
    memory: list[str] = field(default_factory=list)
    leads: list = field(default_factory=list)
    store: object = None
    role: str = ""
    structured: object = None  # the last structured.Result, when a tool asked for one
    skills: object = None  # a skills.SkillLoader, or None when skills are off
    memory_top_k: int = 0  # durable facts recalled per prompt; 0 disables recall
    # How this company writes: the charter that reaches the prompt and the rules that check the
    # answer. `None` means the shipped default, which is what every caller that does not set it
    # gets, so a plugin or a one-off console call is not writing without one.
    style: object = None
    # What the checker could not fix on the last draft, for a caller that wants to say so. An
    # em dash or a banned word needs the sentence rewritten, which is a judgment this does not make.
    style_violations: list = field(default_factory=list)
    # The company's own files, extracted once per tick. A pitch deck, a spec,
    # a price list: knowledge that had no way into a prompt at all before —
    # only the config, a hand-written skill, or nothing.
    documents: str = ""
    # The same files unrendered, so a turn can rank them against its own prompt. The rendered block
    # above is the fallback and stays the answer for every caller that does not fill this — the
    # console's one-off reads, a plugin's, a test's minimal context.
    #
    # `object`, not `list[Document]`, for the reason the rest of this dataclass is loose: a tool
    # effect receives this context and the type it declares is the surface a plugin can rely on.
    doc_files: list = field(default_factory=list)
    # The pictures among them, read and ready to send. The product said an image
    # was "offered to the models that accept images" for two releases while
    # `documents.images()` had no caller at all and nothing here could have sent
    # one. This is the field that makes the sentence true.
    images: list = field(default_factory=list)
    # What could not be sent, and why. Carried rather than dropped, because "no
    # silent truncation" covers a picture left behind as much as a cut document.
    images_skipped: list = field(default_factory=list)
    # The backlog task this turn is running, when there is one. `by_task_only` tools
    # exist to serve a task and `ask_operator`'s prompt already said "this task" —
    # while nothing put the task anywhere the prompt could read it. Set for the
    # duration of one tool call and cleared after, so a playbook turn can never read
    # a task left behind by the turn before it.
    task: dict | None = None


def _load_skills(settings, slug: str, store=None):
    """None rather than an empty loader when skills are off, so _messages has a
    single condition to check and a company with no skills pays nothing.

    `store` is passed here and only here: this is the loader that feeds real prompts, so it is
    the one that can honestly say a skill was used. The console builds loaders too — to render
    a catalogue and to warn about unscoped ones — and showing a skill on a page is not using
    it. Counting those would tell the curator that everything is in service.
    """
    if not getattr(settings, "skills_enabled", True):
        return None
    loader = SkillLoader.for_company(
        slug, max_chars=getattr(settings, "skill_max_chars", None), store=store
    )
    if loader.skills:
        log.info("%d skill(s) loaded for %s", len(loader.skills), slug)
    return loader if loader.skills else None


def _memory_top_k(settings) -> int:
    """0 when memory is off, which is the single condition _recall checks."""
    if not getattr(settings, "memory_enabled", True):
        return 0
    return max(0, int(getattr(settings, "memory_top_k", 5)))


def due_roles(
    tick: int,
    enabled: dict,
    paused: set[str] | None = None,
    overrides: dict[str, int] | None = None,
    session_start: bool = False,
    ready: set[str] | None = None,
    has_work: set[str] | None = None,
) -> list[AgentSpec]:
    """Which roles run this tick.

    `paused` is the set of roles the operator has told the CEO to stand down.
    Cadence answers "has enough time passed"; it has no way to answer "is this
    worth doing", and the two are not the same question. An operator who says
    "too early for cold emailing, I want a working prototype first" is answering
    the second, and until this argument existed the runtime could not hear it:
    the CEO replied that it would pause the campaigns and the next tick drafted
    another one.

    `ready` is the third question, and it is the company's own state rather than anybody's opinion:
    the set of `readiness.FACTS` that hold today. A role declaring `needs` is not scheduled until
    they do. The example config had been answering this by hand for as long as it has existed —
    `ads: false  # off until there is budget to spend` — which is an operator maintaining a fact the
    runtime could have read. Passing `None` means "do not gate", which is what every caller that
    only wants to reason about the clock passes.
    """
    paused = paused or set()
    overrides = overrides or {}
    specs = []
    for role, spec in ROSTER.items():
        if spec.cadence_hours is None:
            continue
        if not enabled.get(role.value, False):
            continue
        if role.value in paused:
            continue
        # The CEO is the one role whose turn should follow an event, not a
        # clock. Twelve hours meant that starting a run, watching it produce
        # something wrong, and starting it again changed nothing until half a
        # day had passed — the operator could not get a decision out of it when
        # a decision was exactly what was wanted. So it runs at the top of every
        # session as well as on its cadence.
        if session_start and role is AgentRole.CEO:
            specs.append(spec)
            continue
        # Nothing to do yet. Not an error and not a pause: a company with no published page has
        # no use for an outreach turn, and spending one is how a run produces motion instead of
        # work. `held_roles` below is what says so out loud.
        #
        # **A filed task outranks the gate**, which is the other half and not a softening of it. The
        # gate answers "is this role idle"; an approved task is somebody having decided otherwise,
        # and a decision that silently never runs is the same defect seen from the other side. The
        # role is scheduled, claims its task, and its playbook still skips what it cannot do.
        held = ready is not None and spec.needs and not set(spec.needs) <= ready
        if held and role.value not in (has_work or set()):
            continue
        # "social once a day, not every two hours" is a sentence, not a YAML
        # edit. The operator's own period wins over the roster's default.
        every = overrides.get(role.value) or spec.cadence_hours
        # The offset is what makes the stagger real. `tick % every` put every role on hour 0 —
        # Python's modulo stays non-negative for a positive divisor, so a role with an offset
        # larger than the tick simply has not started yet, which is the intent.
        if (tick - spec.offset_hours) % every == 0:
            specs.append(spec)
    return specs


def held_roles(
    enabled: dict,
    ready: set[str],
    paused: set[str] | None = None,
    has_work: set[str] | None = None,
) -> dict[str, list]:
    """Roles that are on, not paused, and waiting on the company rather than on the clock.

    Returned as `{role: [facts it is missing]}` because "held" alone is a bug report and "held until
    you publish a site" is something to act on. A capability that is silently never reached is the
    failure mode this project keeps finding in its own product; a gate with no explanation would be
    a new one.
    """
    paused = paused or set()
    waiting: dict[str, list] = {}
    for role, spec in ROSTER.items():
        if spec.cadence_hours is None or not enabled.get(role.value, False):
            continue
        if role.value in paused or not spec.needs:
            continue
        # A role with an approved task is not waiting on the company; it runs. Saying otherwise
        # would put a fix in front of an operator whose work is already scheduled.
        if role.value in (has_work or set()):
            continue
        lacking = [need for need in spec.needs if need not in ready]
        if lacking:
            waiting[role.value] = lacking
    return waiting


def cadence_overrides(store, slug: str) -> dict[str, int]:
    """Per-role periods the operator set in the CEO chat, in hours."""
    if store is None:
        return {}
    out: dict[str, int] = {}
    try:
        for d in store.directives(slug, "cadence"):
            try:
                hours = int(d.get("note") or 0)
            except (TypeError, ValueError):
                continue
            if d.get("target") and hours > 0:
                out[d["target"]] = hours
    except Exception:  # noqa: BLE001 - an unreadable directive must not stop a run
        return {}
    return out


def model_overrides(store, slug: str) -> dict[str, str]:
    """Per-role model pins the operator set, as `{role: "target:name"}`.

    The gap this closes: only three tiers are configurable, and nine of the ten
    roles take theirs from one of them. So giving the design agent a model that can
    read a picture meant moving the whole normal tier — measured on the owner's own
    configuration, that trades 535 tok/s for 49 across the CEO, outreach, support
    and design to gain vision on one of them. The alternative was editing
    `agents.py`, which is not configuration.

    Validated here rather than trusted: an unknown provider prefix would make every
    turn of that role fall through the chain to local, which looks like a slow day
    rather than a typo.
    """
    if store is None:
        return {}
    out: dict[str, str] = {}
    try:
        for d in store.directives(slug, "model"):
            role, model = d.get("target"), str(d.get("note") or "").strip()
            if role and model and _known_target(model):
                out[role] = model
    except Exception:  # noqa: BLE001 - an unreadable directive must not stop a run
        return {}
    return out


def _known_target(model: str) -> bool:
    """`target:name` with a target this build routes to, prefix spelled out.

    Deliberately **not** written on top of `split_target`, which defaults an unknown
    prefix to local so that a bare Ollama tag like `gemma4:e4b` works in the tier
    settings. That default makes `opnerouter:typo` indistinguishable from an Ollama
    tag — both come back as local — so a pin validated through it would accept the
    typo and quietly send every turn of that role to Ollama.

    A pin therefore has to name its target: `local:gemma4:e4b`, not `gemma4:e4b`.
    The refusal is reported, so the operator learns the prefix rather than
    wondering why one role got slow.
    """
    from .config.provider_table import OPENAI_COMPAT_PROVIDERS

    prefix, sep, rest = str(model or "").partition(":")
    if not sep or not rest.strip():
        return False
    return prefix in ("local", "cloud", "claudecode") or prefix in OPENAI_COMPAT_PROVIDERS


def paused_roles(store, slug: str) -> set[str]:
    """Roles under a live `pause` directive. Read fresh every tick, so telling
    the CEO to stop takes effect on the next one rather than on a restart."""
    if store is None:
        return set()
    try:
        return {d["target"] for d in store.directives(slug, "pause") if d.get("target")}
    except Exception:  # noqa: BLE001 - a directive table that cannot be read must not stop a run
        return set()


class Runtime:
    def __init__(self, settings, store):
        self.settings = settings
        self.store = store
        self.router = HybridRouter(settings)

    def run(self, company: dict, ticks: int = 6, loop: bool = False, should_stop=None) -> dict:
        """should_stop() is polled at every tick and at each day boundary, so a
        loop started from the console can be stopped within one tick instead of
        running until the process dies."""
        should_stop = should_stop or (lambda: False)
        slug = company["slug"]
        self._refresh_repo(slug)
        # Programs the company wrote, from earlier runs. Stopped here rather than left because the
        # lifetime is the only real bound on them: memory cannot be capped the same way on all three
        # platforms, so a leak is answered by a clock. A company runs unattended for days and the
        # start of a day is when somebody is watching.
        from .providers import apprunner

        for gone in apprunner.sweep():
            log.info("%s: stopped after its lifetime", gone)
        budgets = company.get("budgets", {})
        gate = ApprovalGate(
            self.store, PermissionEngine.from_settings(self.settings, company, self.store)
        )
        executor = Executor(self.router, gate, self.store, self.settings)
        enabled = company.get("agents", {})

        skills = _load_skills(self.settings, slug, self.store)
        memory_top_k = _memory_top_k(self.settings)
        start = int(self.store.load_state(slug).get("tick", 0))
        # Yesterday's summaries. Re-read at every day boundary below: read once
        # here and a --loop company writes an EOD summary every day and never
        # reads one, planning each morning as if it had just been born.
        memory = self.store.recent_outputs(slug, "write_eod_summary", 3)
        days = 0
        ran = 0
        frozen = False
        stopped = False
        models_used: set[str] = set()
        tokens_used = 0
        end_reason = "completed"
        last = {"mode": CircuitBreaker.NORMAL, "budget_used": 0, "frozen": False}
        while True:
            end_reason = "completed"
            budget = TokenBudget(
                budgets.get("session_tokens", self.settings.session_token_budget),
                budgets.get("cost_budget", self.settings.session_cost_budget),
                # A ceiling for a named role, which is also a floor nobody else can
                # spend. Design runs once every 24 ticks with the most expensive turn
                # in the company; support runs every 3. One shared pool means support
                # spends it first and design arrives at a closed till.
                budgets.get("role_tokens") or {},
            )
            breaker = CircuitBreaker(
                budgets.get("tokens_per_minute", self.settings.tokens_per_minute_limit)
            )
            done_ticks = 0
            for offset in range(ticks):
                if should_stop():
                    stopped = True
                    end_reason = "operator_stop"
                    break
                models_used.add("mock" if self.settings.llm_mock else "configured")
                tick = start + offset
                done_ticks = offset + 1
                # Read alongside the text, once per tick and not once per agent.
                # Said when something is left behind: a picture over the size cap
                # or past the per-call limit is named in the log rather than
                # vanishing between the folder and the prompt.
                allowed = max(0, int(getattr(self.settings, "image_max_per_call", llm.MAX_IMAGES)))
                if allowed:
                    tick_images, tick_skipped = llm.read_images(
                        documents.images(slug), limit=allowed
                    )
                else:
                    # The operator said never. Not read, not encoded, not counted
                    # as skipped-for-size: refused on purpose, and said once.
                    tick_images, tick_skipped = [], []
                    if documents.images(slug):
                        log.info("tick %d: pictures on file but CORP_IMAGE_MAX_PER_CALL is 0", tick)
                for reason in tick_skipped:
                    log.info("tick %d image not sent — %s", tick, reason)
                # Read fresh every tick, like the cadence and pause directives:
                # pinning a role's model in the CEO chat takes effect on the next
                # tick rather than on a restart.
                pins = model_overrides(self.store, slug)
                # Answers arrive between ticks, from whichever surface the
                # operator happened to be in front of. Reading them back here is
                # what turns "held" into "moving again" without the run having
                # to be restarted.
                freed = self.store.release_waiting_tasks(slug)
                if freed["released"] or freed["refused"]:
                    log.info(
                        "tick %d unblocked %d task(s), %d refused",
                        tick,
                        freed["released"],
                        freed["refused"],
                    )
                ctx = RunContext(
                    company=company,
                    tick=tick,
                    budget=budget,
                    breaker=breaker,
                    data_path=self.settings.data_path,
                    memory=memory,
                    store=self.store,
                    skills=skills,
                    memory_top_k=memory_top_k,
                    # Read once per tick rather than per agent: extraction
                    # touches the disk, and every agent in a tick sees the
                    # same files.
                    # Once per tick, like the documents and for the same reason: it is a file
                    # read, and every agent in a tick writes to the same charter.
                    style=housestyle.load(slug),
                    documents=documents.context(slug),
                    # The same files, unrendered, so each turn can rank them against its own prompt.
                    # "Every agent in a tick sees the same files" is true and was quietly doing more
                    # work than that: it also meant every agent read the same 6 000 characters,
                    # chosen by modification time, whatever it was about to do. The disk is still
                    # touched once; the *selection* is per turn, and selection is arithmetic.
                    # Whole, not cut to 4 000 characters each: these are indexed rather than
                    # sent, and `documents.load` carries why the cut became the binding
                    # constraint the moment there was a map in front of them.
                    doc_files=documents.load(slug, max_chars=0),
                    images=tick_images,
                    images_skipped=tick_skipped,
                )
                # The company's own state, read once per tick like the documents: four booleans off
                # one file test and three settings, and every role's gate answers from the same read.
                ready = {
                    fact
                    for fact, held in readiness.facts(
                        company, self.settings.data_path, slug
                    ).items()
                    if held
                }
                for spec in due_roles(
                    tick,
                    enabled,
                    paused_roles(self.store, slug),
                    cadence_overrides(self.store, slug),
                    ready=ready,
                    # Read fresh each tick, like the pauses: a task filed by the CEO three ticks ago
                    # has to reach its role on this one.
                    has_work=self.store.roles_with_approved_work(slug),
                    #  counts turns already taken in this session, so this is true
                    # exactly once per launch.
                    session_start=(ran == 0 and offset == 0),
                ):
                    # A pinned model replaces the tier's, for this role only. The
                    # roster spec is shared, so it is copied rather than mutated —
                    # writing to it would pin the model for every company in the
                    # process, which the console runs several of.
                    pinned = pins.get(spec.role.value)
                    if pinned and pinned != spec.model:
                        spec = replace(spec, model=pinned)
                        log.info("tick %d [%s] pinned to %s", tick, spec.role.value, pinned)
                    try:
                        for line in executor.run_turn(slug, spec, ctx):
                            log.info("tick %d [%s] %s", tick, spec.role.value, line)
                    except UNREACHABLE as exc:
                        # LLM unreachable even after retries: leave a trace the
                        # operator can see and stop cleanly instead of crashing.
                        log.error("tick %d [%s] LLM unreachable: %s", tick, spec.role.value, exc)
                        self.store.record_action(
                            slug,
                            "system",
                            "llm_unreachable",
                            {"agent": spec.role.value},
                            f"run stopped: {exc}. Check `python -m corparius.cli doctor`.",
                            False,
                        )
                        # A run that stops itself has to say so somewhere the
                        # operator looks. One row in the action log is not that.
                        inbox.notify(
                            self.store,
                            slug,
                            "system",
                            "The run stopped: no model could be reached",
                            f"{exc}. Run `corparius doctor` to see which tier is unreachable.",
                        )
                        frozen = True
                        end_reason = "model_unreachable"
                        break
                    # Graceful degradation: a SAFE breaker freezes the whole session.
                    if breaker.mode == CircuitBreaker.SAFE:
                        log.error("tick %d circuit breaker SECURISE: freezing session", tick)
                        self.store.record_action(
                            slug,
                            "system",
                            "circuit_breaker_freeze",
                            {"mode": breaker.mode},
                            "session frozen, operator alerted",
                            False,
                        )
                        inbox.notify(
                            self.store,
                            slug,
                            "system",
                            "The session froze: token velocity hit the ceiling",
                            "The circuit breaker reached SECURISE and stopped the day. The "
                            "ceiling that tripped is this company's own "
                            "`budgets.tokens_per_minute` in company.yaml — raise that, not "
                            "CORP_TOKENS_PER_MINUTE_LIMIT, which only applies when the "
                            "company sets none. Or open the spend breakdown and find what "
                            "is spending.",
                        )
                        frozen = True
                        end_reason = "circuit_breaker"
                        break
                if frozen:
                    break
                # **A spent budget ends the day, once.** Measured on the example company with a
                # 4 000-token ceiling: the budget ran out at the sixth tick and the run played all
                # twenty-four, producing eleven refusals out of twenty-six actions. Nearly half the
                # log was the company saying no to itself, and `ticks_run` came back 24 as though a
                # day had happened.
                #
                # The breaker already had this shape and the budget did not. Same treatment: stop,
                # say so where the operator looks, and let the next day open on a fresh ceiling,
                # because the budget is created per day rather than per run.
                if not budget.remaining:
                    end_reason = "token_budget"
                    log.warning("tick %d token budget spent: ending the day", tick)
                    self.store.record_action(
                        slug,
                        "system",
                        "budget_spent",
                        {"used": budget.used, "ceiling": budget.max_tokens},
                        f"day ended at tick {tick}: {budget.used}/{budget.max_tokens} tokens",
                        False,
                    )
                    inbox.notify(
                        self.store,
                        slug,
                        "system",
                        "The day stopped: the token budget is spent",
                        f"{budget.used} of {budget.max_tokens} tokens went before the day was "
                        "over, so the rest of it was not played rather than filled with refusals. "
                        "Raise `budgets.session_tokens` in company.yaml for this company, or "
                        "CORP_SESSION_TOKEN_BUDGET for every company that sets none. The spend "
                        "breakdown says which agent went through it.",
                    )
                    break
                if breaker.mode == CircuitBreaker.CONSERVATIVE:
                    log.warning("tick %d circuit breaker CONSERVATEUR: reduced posture", tick)
            # Only bank the hours actually played: a stop mid-morning must not
            # skip the company's clock to the end of the day.
            start += done_ticks
            ran += done_ticks
            tokens_used += budget.used
            self.store.save_state(slug, {"tick": start, "updated": time.time()})
            last = {"mode": breaker.mode, "budget_used": budget.used, "frozen": frozen}
            days += 1
            if frozen or stopped or not loop:
                break
            # The day boundary is where a long-lived loop catches up with the
            # world: what the operator changed, and what the company itself
            # learned yesterday.
            # Before the loader is rebuilt below, so tomorrow reads the swept folder. The
            # company writes skills for itself (tools.effects.write_skill) and this is the
            # half that keeps that from turning into spend on prompts nobody reads.
            curator.sweep(self.store, slug)
            memory = self.store.recent_outputs(slug, "write_eod_summary", 3)
            self.settings = Settings()
            self.router = HybridRouter(self.settings)
            # The gate is rebuilt for the same reason as the router: an operator
            # who tightens the permission mode mid-run expects tomorrow morning
            # to obey it, not the mode the process started with.
            gate = ApprovalGate(
                self.store, PermissionEngine.from_settings(self.settings, company, self.store)
            )
            skills = _load_skills(self.settings, slug, self.store)
            memory_top_k = _memory_top_k(self.settings)
            executor = Executor(self.router, gate, self.store, self.settings)
            # A floor on how fast a `--loop` run may go round, not a delay for its own sake: a day
            # whose every role is paused finishes in milliseconds, and without this the loop spins.
            # Through `kernel.clock` because that is the one place allowed to wait — the same argument
            # `kernel/proc.py` makes for `subprocess`, and what lets a `--loop` test patch one function
            # instead of taking a real second per simulated day.
            clock.pace()
        # A rule granted "for this run" that outlived the run would be a standing
        # authorisation the operator never gave.
        self.store.clear_run_rules(slug)
        repo = self._autocommit(slug, ran)
        # `ran`, not ticks * days: a run stopped mid-day did not play a full day,
        # and reporting that it did would be the console lying about its own work.
        return {
            "ticks_run": ran,
            "next_tick": start,
            "days": days,
            "tokens_used": tokens_used,
            "model_modes": sorted(models_used),
            "end_reason": end_reason,
            "stopped": stopped,
            "repo": repo,
            # **Roles that did not run because the company has nothing for them yet**, with what
            # each is waiting on. A gate that is silent is indistinguishable from a role that is
            # broken, and "reachable and never reached" is the failure this codebase keeps finding
            # in its own product — so the run says it, once, where the operator already looks.
            "held": held_roles(
                company.get("agents", {}) or {},
                {
                    fact
                    for fact, have in readiness.facts(
                        company, self.settings.data_path, slug
                    ).items()
                    if have
                },
                paused_roles(self.store, slug),
                self.store.roles_with_approved_work(slug),
            ),
            **last,
        }

    def _refresh_repo(self, slug: str) -> None:
        """Get current before working, which is the half that was missing.

        `_autocommit` below has always pushed at the end of a run and never fetched at the start, so
        a company whose remote had moved found out about it with the day's work already committed on
        top of a stale base. That is the one moment when the reconciliation is hardest: two rewritten
        copies of the same generated document, and a rebase with nothing to choose between them.

        Measured on a real install, and both sides were corparius: `after 3 tick(s)` on the remote
        and `after 6 tick(s)` locally, colliding on the end-of-day summary the CEO rewrites daily.
        Refreshing first makes that an ordinary edit with one parent.

        Same silence rule as the commit: a repository that cannot be reached is not a reason to
        refuse to run a day. It says so at info and carries on.
        """
        from .providers import companyrepo

        if not companyrepo.autocommit_enabled():
            return
        try:
            res = companyrepo.refresh(slug)
        except Exception as exc:  # defensive: refresh already swallows its own
            log.info("%s: could not refresh the repository (%s)", slug, exc)
            return
        if res.get("updated"):
            log.info("%s: repository brought up to date before the run", slug)
        elif res.get("error"):
            log.info("%s: repository not refreshed — %s", slug, res["error"])

    def _autocommit(self, slug: str, ran: int) -> dict:
        """Commit the company folder once the run is over, when the operator
        asked for it. Once per run and not once per tick: an agent changes
        company.yaml or skills/ rarely, and a commit per tick would bury the
        real edits under dozens of empty ones.

        Never raises. A repository that cannot be reached is not a reason to
        lose a run that already happened.
        """
        from .providers import companyrepo

        if not companyrepo.autocommit_enabled():
            return {"enabled": False}
        try:
            res = companyrepo.sync(slug, f"{slug}: automatic commit after {ran} tick(s)")
        except Exception as exc:  # defensive: sync already swallows its own
            return {"enabled": True, "ok": False, "error": str(exc)}
        # Said, not returned into a dict nobody reads. Measured: eight runs in a row
        # failed to push and every one of them reported it only in a value the caller
        # discarded, so a company's repository quietly stopped being a backup.
        if res.get("committed") and not res.get("pushed"):
            log.warning("%s: committed but not pushed — %s", slug, res.get("error"))
            # **A choice, not an instruction.** This notice used to end in "Resolve it by hand:
            # git pull --rebase in C:\\...", which asks somebody who chose a console to open a
            # terminal and finish corparius's own work. Everything git can be told to do is
            # corparius's job; what comes back here is only the part that is genuinely the
            # operator's — which of two versions of *their own* file survives — and it comes back
            # as two buttons with the consequence written next to them.
            clashes = self._repo_clashes(slug)
            inbox.notify(
                self.store,
                slug,
                "system",
                inbox.REPO_BEHIND,
                "Its work is committed locally and the push was refused: "
                f"{res.get('error') or 'no reason given'}. Until it goes through, this "
                "company only exists on this machine."
                + (
                    "\n\nBoth this machine and the remote changed "
                    + ", ".join(clashes)
                    + ". Choose which version survives; the other stays in the repository's "
                    "history either way."
                    if clashes
                    else ""
                ),
                fix="repo" if clashes else "",
                options=tuple(clashes),
            )
        elif res.get("recovered"):
            log.info("%s: the remote had moved; rebased onto it and pushed", slug)
            if res.get("note"):
                log.info("%s: %s", slug, res["note"])
        return {"enabled": True, **res}

    def _repo_clashes(self, slug: str) -> list[str]:
        """Which files the operator is being asked about. Read-only, and never fatal: a notice that
        could not list them is still worth showing, it just has one button fewer."""
        from .providers import companyrepo

        try:
            return companyrepo.conflicting_paths(slug)[:6]
        except Exception as exc:  # defensive: the notice matters more than the list
            log.info("%s: could not list the conflicting files (%s)", slug, exc)
            return []
