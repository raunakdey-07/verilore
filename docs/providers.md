# Models

Verilore uses one small model, to find lines by meaning. It does not write: the model that does is
yours, and Verilore never sees it.

## The search model

`all-MiniLM-L6-v2`, run by ONNX Runtime on your processor. It is downloaded once, and your documents
are not sent anywhere. `EMBEDDING_MODEL` names another `sentence-transformers` model, for example a
multilingual one. Only the default is tested against a real index.

Vectors from two models cannot be compared. Each stored vector carries the name of its model, and a
question asked with another one is refused (`ProviderIncompatibleModelError`): mixed, they would give
wrong answers that look right. After a change of model, run `verilore reindex <corpus>`.

### Use your own

Anything with these works in its place (`verilore/api/services/embedder.py`):

```python
class EmbeddingProvider(Protocol):
    @property
    def model_name(self) -> str: ...
    @property
    def dimension(self) -> int: ...
    @property
    def version(self) -> str: ...
    def embed(self, texts: list[str]) -> list[list[float]]: ...
    def embed_single(self, text: str) -> list[float]: ...
```

`dimension` has to be the index's. `version` is `"{model_name}:{dimension}"`. Vectors have length 1,
because the index compares them by cosine, and `embed([])` returns `[]`.
`tests/test_provider_conformance.py` runs a provider through all of this, with no key and no network.

A reranker (`verilore/api/services/reranker.py`) is optional. It may change the order of what was found
and never adds to it.

## The model that writes

Yours. Give it the text of a brief, and put what it writes through `check`.
[`verilore.write`](integration/guide.md#write-with-your-model-checked) does both around one function
of yours, `text -> text`, for any vendor. No vendor's package is installed with Verilore.

One route does call a model: `POST /api/query/ask`, for which `LLM_PROVIDER` names Ollama or any
server that speaks OpenAI's API. With `"mode": "memory"` it returns the lines and calls none.

## When a model fails

A failure is an error, and never an empty answer. An empty answer would say that your documents do not
know.

| What happened | Error | Worth trying again |
|---|---|---|
| The key or the settings were refused | `ProviderAuthenticationError` | no |
| No answer in time | `ProviderTimeoutError` | yes |
| Too many requests | `ProviderRateLimitError` | yes |
| It is down for now | `ProviderUnavailableError` | yes |
| The answer was unusable | `ProviderMalformedResponseError` | no |
| The model does not match the index | `ProviderIncompatibleModelError` | no |
| It understood and declined | `ProviderRefusedError` | no |

`except ProviderError` catches them all. The provider's own text is left out, because it often repeats
the prompt or the key. Its request id is kept.
