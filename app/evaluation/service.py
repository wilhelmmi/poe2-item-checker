from functools import lru_cache

from app.core.chatgpt_plan import ChatGPTPlanError
from app.core.config import get_settings, read_openai_api_key
from app.evaluation.openai_provider import OpenAIEvaluationProvider
from app.evaluation.provider import EvaluationProvider, EvaluationProviderError


@lru_cache
def get_evaluation_provider() -> EvaluationProvider:
    try:
        settings = get_settings()
        api_key = None
        if settings.poe2_ai_provider == "chatgpt_plan":
            # Never silently fall back to usage billed to the API key.
            if settings.poe2_bind_address != "127.0.0.1":
                raise EvaluationProviderError(
                    "chatgpt_local_only",
                    "Für ChatGPT muss POE2_BIND_ADDRESS auf 127.0.0.1 gesetzt sein.", 503,
                )
            from app.api.chatgpt_plan import get_chatgpt_plan_session
            from app.evaluation.chatgpt_responses import ChatGPTResponsesClient

            session = get_chatgpt_plan_session()
            if not session.connected():
                raise EvaluationProviderError(
                    "chatgpt_not_connected", "Bitte zuerst mit ChatGPT verbinden.", 503
                )
            async def plan_token() -> str:
                try:
                    return await session.access_token()
                except ChatGPTPlanError as exc:
                    raise EvaluationProviderError(
                        exc.code, exc.public_message, exc.status_code
                    ) from None

            client = ChatGPTResponsesClient(
                plan_token, timeout=settings.evaluation_timeout_seconds,
                model=settings.chatgpt_plan_model,
            )
        else:
            api_key = read_openai_api_key(settings)
            if not api_key:
                raise EvaluationProviderError(
                    "provider_not_configured", "Die AI-Bewertung ist nicht konfiguriert.", 503
                )
            client = None
        return OpenAIEvaluationProvider(
            api_key=api_key or "", model=(
                settings.chatgpt_plan_model or "chatgpt-plan"
                if client is not None else settings.openai_model
            ),
            reasoning_effort=settings.openai_reasoning_effort,
            timeout=settings.evaluation_timeout_seconds, max_retries=settings.evaluation_max_retries,
            max_input_chars=settings.evaluation_max_input_chars,
            max_output_tokens=settings.evaluation_max_output_tokens,
            rate_limit_per_minute=settings.evaluation_rate_limit_per_minute, client=client,
            # A single requested comparison consumes at most one plan inference.
            resolve_modifiers=client is None,
        )
    except EvaluationProviderError:
        raise
    except Exception as exc:
        # Initialization details may contain environment values or local paths; keep them private.
        raise EvaluationProviderError(
            "provider_not_configured", "Die AI-Bewertung ist nicht konfiguriert.", 503
        ) from exc
