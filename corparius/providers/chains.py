"""LangChain message handling at the boundary of the Corparius model router."""

from langchain_core.messages import convert_to_openai_messages
from langchain_core.prompt_values import PromptValue
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import RunnableLambda
from langsmith import tracing_context

from ..kernel.records import LLMResult

_prompt = ChatPromptTemplate.from_messages([MessagesPlaceholder("messages")])


def invoke_chat(router, messages: list[dict], *args, **kwargs) -> LLMResult:
    """Run a local chain without giving LangChain credentials or tool permissions."""

    def generate(prompt: PromptValue) -> LLMResult:
        payload = convert_to_openai_messages(prompt.to_messages())
        return router.generate(payload, *args, **kwargs)

    # Each invocation carries business documents or agent context. Do not send
    # those upstream to a tracing service even if its environment flags are set.
    with tracing_context(enabled=False):
        return (_prompt | RunnableLambda(generate)).invoke(
            {"messages": messages}, config={"callbacks": []}
        )
