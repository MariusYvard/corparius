"""One exchange with the CEO. Rank 5.

The console had this and a terminal did not, and the barrier was one line:
`state.chats.setdefault(slug, deque(...))`. Then the history was a parameter the caller owned —
honest, and still a limit: the console's deque died with the process and a terminal got a single
turn with no memory at all.

**Schema 21 built the table both docstrings pointed at**, so the history is neither a parameter nor
a deque now: it is read from and written to the store, and there is one conversation per company
whoever is typing. That is the argument `cmd_run` makes for recording a foreground run in `jobs`,
applied to a conversation — and it is what lets a phone read what the console said.

`history=` survives as an **override**, for a caller that wants a one-shot with no memory and no
trace. Nothing in the product passes it; `tests/test_ceo_chat.py` does, because "answer this once
and remember nothing" is a real thing to be able to ask for and a silent inability to ask for it
would be worse than a parameter.

The reply and the action are two halves of one answer. `directives.apply` is what makes the
sentence true, and if it changed something the change is appended — because the CEO answering
"I will pause the campaigns" and changing nothing is the failure this shape exists to end.
"""

from __future__ import annotations

import logging

import requests

from .. import structured
from ..kernel import i18n
from ..kernel.records import AgentRole
from ..providers.llm import HybridRouter
from ..roster import ROSTER
from . import directives

log = logging.getLogger("corparius.app.chat")


def once(store, settings, slug: str, message: str, history=None, lang: str = "en") -> dict:
    # The store is the conversation. `history=` overrides it for a caller that wants a turn with no
    # memory; `remember` follows it, because writing turns to a conversation this call refused to
    # read from would leave a transcript with a hole in the middle.
    remember = history is None
    # **No copy on the override path.** `once` appends the two turns to the list it was given, and two
    # tests pin that — a caller that keeps a list across calls is keeping a conversation, which is the
    # whole reason the parameter existed before the table did. Copying it here silently broke that and
    # they said so.
    history = store.chat_history(slug) if remember else history
    st = store.status(slug)
    tick = int(store.load_state(slug).get("tick", 0))
    open_tasks = store.list_tasks(slug, "approved")[:5]
    spec = ROSTER[AgentRole.CEO]
    snapshot = (
        f"Company snapshot: tick {tick}, {st['actions']} actions logged, "
        f"{st['tokens']} tokens spent, {st['pending_approvals']} approvals pending, "
        f"{st['open_tasks']} open tasks. Top open tasks: "
        + ("; ".join(t["title"] for t in open_tasks) or "none")
        + "."
    )
    system = (
        f"{spec.system_prompt} You are chatting with your human operator through "
        f"the corparius console. Be concise and concrete; reference the snapshot "
        # Not "Write 'reply' in French". A model reads that as an instruction to
        # translate the word, and answers "Réponse" — reproduced live against
        # llama-3.3-70b, three questions in a row, each answered with the label
        # instead of an answer. Name the field and the language separately.
        f"when relevant. The `reply` field holds your answer to the operator, "
        f"written in {'French' if lang == 'fr' else 'English'}; do not put a label "
        f"or a heading in it, only what you want to say. "
        f"Set 'intent' to one of {', '.join(directives.CEO_ACTIONS)} ONLY when the operator is "
        f"clearly asking to do that thing now; otherwise 'answer'. You never execute; "
        f"the operator confirms with a button. "
        # The part that makes the answer true rather than polite.
        f"You DO have real powers, and using them is how your answer becomes true "
        f"rather than polite. Roles: {', '.join(directives.PAUSABLE)}. "
        f"`pause` / `resume`: role names, when the operator does or does not want that "
        f"kind of work for now. A paused role stops on the next tick and the backlog "
        f"stops queueing for it. "
        f"`focus`: one short sentence when they say what the company should concentrate "
        f"on; it replaces the routine backlog until they change it. Empty string clears it. "
        f'`cadence`: {{"social": 24}} to change how many hours between a role\'s turns. '
        # Added to the schema and to _apply_directives without ever being named
        # here, so the CEO could not know the power existed. Asked to put design
        # on claudecode:opus it answered "J'approuve l'utilisation de Claudecode
        # Opus pour le design" and wrote nothing — the empty promise, arriving
        # through the field meant to end it. A power the model is not told about
        # is a power nothing can reach.
        f'`model`: {{"design": "claudecode:opus"}} to put one role on one model, '
        f"without moving a whole tier. The value must carry the provider prefix "
        f"(`local:`, `cloud:`, `claudecode:` or a provider name), or it is refused. "
        f"Direct the operator to the approval panel for decisions on pending tool requests. "
        f"Never claim to have done any of these unless you put it in the field, and never "
        f"name a role that is not in the list above. Leave them empty for an ordinary "
        f"answer. {snapshot}"
    )
    messages = (
        [{"role": "system", "content": system}]
        + [{"role": m["role"], "content": m["text"]} for m in history]
        + [{"role": "user", "content": message}]
    )
    # One structured call classifies intent and writes the reply. The harness
    # returns the same shape whatever model answered; in mock or on a weak model
    # it falls back to intent=answer, so the chat degrades to plain conversation.
    router = HybridRouter(settings)
    # **A router that cannot reach anything raises, and this is the caller that has to survive it.**
    #
    # The chain catches each remote step and moves on ("trying next step"), but the local step is the
    # last resort: it retries once for an Ollama cold start and then lets the exception go. Measured
    # against a real console with every cloud key rate-limited and no Ollama running, that arrived at
    # the operator as an **HTTP 500 with a traceback in the server log** — from the tab whose whole
    # job is to be asked what is going on.
    #
    # Not repaired in the router, deliberately. Returning an empty answer there would turn "nothing
    # could be reached" into "the model said nothing", and those want different actions from an
    # operator: start Ollama or fix a key, versus try again or change tier. So the failure is caught
    # here, where there is a sentence to put it in, and the two stay distinguishable.
    unreachable = ""
    try:
        result = structured.ask(router, messages, directives.CEO_SCHEMA, difficulty=spec.difficulty)
    except (requests.RequestException, OSError) as exc:
        log.warning("chat: no model could be reached (%s)", exc)
        result = structured.Result({}, ok=False, attempts=0, source="", raw="", usages=[])
        unreachable = i18n.pick(
            lang,
            "No model could be reached. Every cloud step failed or is rate-limited and the local "
            "one did not answer — check the Providers tab, and that Ollama is running if you use "
            "it. Nothing was sent and nothing changed.",
            "Aucun modèle n'a pu être joint. Toutes les étapes cloud ont échoué ou sont limitées "
            "en débit, et la locale n'a pas répondu — voyez l'onglet Providers, et qu'Ollama "
            "tourne si vous vous en servez. Rien n'a été envoyé et rien n'a changé.",
        )
    for u in result.usages:
        store.record_usage(slug, "ceo", u.input_tokens, u.output_tokens)
    # `or message` echoed the operator's own question back at them, which reads
    # like an answer and is not one. When the model said nothing usable, say so.
    reply = (result.data.get("reply") or "").strip()
    unanswered = not reply
    if unreachable:
        reply = unreachable
    elif unanswered:
        reply = i18n.pick(
            lang,
            "The model did not answer. It may be rate-limited or the tier may be "
            "misconfigured — the Providers tab shows which one replied.",
            "Le modèle n'a pas répondu. Il est peut-être limité en débit, ou le palier "
            "est mal configuré — l'onglet Providers montre lequel a répondu.",
        )
    # Act on it, then report what actually happened. The CEO used to answer
    # "I will pause the campaigns" and change nothing; now the sentence and the
    # state agree, or the sentence is corrected.
    suggested = {key: value for key, value in result.data.items() if key != "approve"}
    changed = directives.apply(store, slug, suggested, lang)
    if changed:
        reply = "\n\n".join(part for part in (reply, changed) if part)
        unanswered = False
    intent = result.data.get("intent", "answer")
    proposal = None
    if intent in directives.CEO_ACTIONS and not result.fell_back:
        spec_a = dict(directives.CEO_ACTIONS[intent])
        body = dict(spec_a["body"])
        if intent == "run_day":
            body["ticks"] = max(1, min(int(result.data.get("ticks", 24)), 48))
        proposal = {
            "intent": intent,
            "endpoint": spec_a["endpoint"],
            "body": body,
            "needs_company": not spec_a.get("no_company"),
            "label": i18n.pick(lang, spec_a["label_en"], spec_a["label_fr"]),
        }
    provider, _, model = result.source.partition(":")  # "mock:haiku" -> mock, haiku
    turn = {
        "role": "assistant",
        "text": reply,
        "model": model,
        "provider": provider,
        "unanswered": unanswered,
    }
    history.append({"role": "user", "text": message})
    history.append(turn)
    if remember:
        # Both turns, and the operator's first: a transcript that kept only the answers would read
        # like the CEO talking to itself.
        store.add_chat_turn(slug, "user", message)
        store.add_chat_turn(slug, "assistant", reply, model, provider, unanswered)
    return {
        "ok": True,
        "reply": reply,
        # So the page can render a failure as a failure rather than as the CEO
        # having said something odd.
        "unanswered": unanswered,
        "model": model,
        "provider": provider,
        "proposal": proposal,
        "history": list(history),
    }
