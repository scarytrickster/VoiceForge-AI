from groq import APIStatusError, APITimeoutError, AsyncGroq, RateLimitError

from app.core.config import settings
from app.llm.provider import (
    ChatMessage,
    Completion,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
    TokenUsage,
)


class GroqProvider:
    async def generate(self, messages: list[ChatMessage]) -> Completion:
        secret = settings.groq_api_key
        model = settings.groq_model.strip()
        if not secret or not secret.get_secret_value().strip() or not model:
            raise ProviderNotConfigured

        try:
            async with AsyncGroq(
                api_key=secret.get_secret_value().strip(), timeout=25.0, max_retries=0
            ) as client:
                result = await client.chat.completions.create(
                    model=model, messages=messages, max_completion_tokens=1024
                )
            choice = result.choices[0]
            content = choice.message.content
            if choice.finish_reason != "stop" or not isinstance(content, str):
                raise ProviderError
            usage = result.usage
            return Completion(
                content=content,
                usage=TokenUsage(
                    usage.prompt_tokens, usage.completion_tokens, usage.total_tokens
                ) if usage else None,
            )
        except RateLimitError:
            raise ProviderRateLimited from None
        except APITimeoutError:
            raise TimeoutError from None
        except APIStatusError as exc:
            if exc.status_code in (401, 403, 404):
                raise ProviderNotConfigured from None
            raise ProviderError from None
        except Exception:
            # Malformed responses and SDK exceptions may contain sensitive data.
            raise ProviderError from None
