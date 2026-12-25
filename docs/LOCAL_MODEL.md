# Xander's model, on the board

## Install it from Aurora (no shell needed)

Open **Xander → Local model** and press the model you want. Aurora downloads the
GGUF into its own `data/models/` folder, fetches a prebuilt `llama-server` for
64-bit Linux ARM from the llama.cpp releases, unpacks it, starts it on a free
loopback port and saves that endpoint and model id in its own settings. No root,
no system packages, no SSH session. The page shows real downloaded bytes,
the server's pid and port, and the exact reason if any step fails.

`deploy/orange-pi/install-local-model.sh` below is the optional shell path for
an offline board or for running the server under systemd instead of Aurora.

Xander has two halves, and only one of them needs a model.

**Without a model** — always available: the briefing (built from live metrics,
storage, notifications, jobs), plain-language diagnostics, "take me to Storage",
"what's wrong?", and proposals for a note, task, idea or reminder that wait for
confirmation.

**With a model** — free conversation. Aurora speaks the OpenAI-compatible chat
shape, so anything that serves `/v1/models` and `/v1/chat/completions` works:
llama.cpp, Ollama, LM Studio, or a hosted provider with a key.

## Where the configuration comes from

Aurora resolves the endpoint in this order:

1. **Saved on the Xander page** (`xander.local_enabled`, `xander.local_url`,
   `xander.local_model`). No API key is sent, because a model on your own
   hardware has no account to authenticate.
2. **Environment** — `AURORA_XANDER_BASE_URL`, `AURORA_XANDER_MODEL`,
   `AURORA_XANDER_KEY`. A loopback base URL counts as configured with no key,
   which is what makes "download a model and use it" work without pretending a
   key exists.

A hosted endpoint is never probed by `/api/v1/xander/model`; that route only
opens a read-only request to a local one, so opening the page cannot leak a
request to a third party.

## Choosing a model for 2 GB

See `deploy/orange-pi/README.md` for the table and the installer. The short
version: **Qwen2.5 0.5B Instruct Q4_K_M**, 491 MB, served by llama.cpp on
`127.0.0.1:8080`. It is fast enough to be useful and small enough that Aurora
and the OS keep their memory. A 1B model is the next step up; 1.5B on a 2 GB
board is not honest advice.

Quantisation matters more than the parameter count here: a `_Q4_K_M.gguf` file
is roughly a third of the full-precision weights with little practical loss at
this size. Avoid `Q2`/`Q3` for conversation — that is where the answers start
to fall apart.

## Failure is reported, never filled in

- `GET /api/v1/xander/model` returns `reachable: false` with the operating
  system's reason and a next step when nothing answers.
- A conversation turn against a dead endpoint returns **502** with code
  `unreachable`; nothing is appended to the transcript, so a failed turn cannot
  look like a reply.
- An endpoint that lists no models, or does not list the configured one, says
  exactly that instead of answering with a different model.
- `/models` returning non-JSON, an HTTP error, or a socket timeout each have
  their own message.

The model still has no shell, no file access and no settings access. A local
model is not given more authority than a hosted one: every write remains a
proposal the owner confirms.
