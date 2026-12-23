# AI providers

![OpenAI does all four AI jobs with one key. Claude reads, sorts and answers, while the search index stays on OpenAI or Ollama. Ollama does everything on your machine.](images/providers.svg)

Switch in **Settings → AI**: pick a provider, add its key, save. It sets the recommended models, and you can still give each job its own. The search index does not move with the switch; moving it means a full re-index.

There is no automatic fallback from one provider to another.

## Claude

Create a key in the Claude Console. Keep an OpenAI key, or use Ollama, for the search index.

## Ollama

Pull the default models:

```bash
ollama pull gemma3:27b
ollama pull gemma3:12b
ollama pull qwen3:30b
ollama pull nomic-embed-text
```

Before the first start, add this under `environment:` in `docker-compose.yml`:

```yaml
    LLM_PROVIDER: ollama
    EMBEDDING_PROVIDER: ollama
    OLLAMA_BASE_URL: http://ollama:11434/v1/
    EMBEDDING_MODEL: nomic-embed-text
    EMBEDDING_DIMENSIONS: "768"
```

The address follows the same rules as [your Paperless address](install.md#connect-paperless). A model that answers questions must support tool calls; `gemma3` does not.
