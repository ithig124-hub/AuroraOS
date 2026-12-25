# Aurora on an Orange Pi Zero 3: local model

## Install it from Aurora (no shell needed)

Open **Xander → Local model** and press the model you want. Aurora downloads the
GGUF into its own `data/models/` folder, fetches a prebuilt `llama-server` for
64-bit Linux ARM from the llama.cpp releases, unpacks it, starts it on a free
loopback port and saves that endpoint and model id in its own settings. No root,
no system packages, no SSH session. The page shows real downloaded bytes,
the server's pid and port, and the exact reason if any step fails.

`deploy/orange-pi/install-local-model.sh` below is the optional shell path for
an offline board or for running the server under systemd instead of Aurora.

Xander works without a model: the briefing, diagnostics, navigation and
proposals are built from Aurora's own data. This kit adds the optional half —
free-form conversation answered on the board itself, with no account, no key
and no request leaving the house.

## What fits in 2 GB

The board has 2 GB of RAM and no NPU, so the model must leave room for Armbian
and Aurora. That means a quantised GGUF under about 0.5 GB, served by
llama.cpp.

| Model | File | Verdict |
| --- | --- | --- |
| **Qwen2.5 0.5B Instruct, Q4_K_M** | 491 MB | **Default.** Serves in well under 1 GB resident; the best coherence at this size. |
| Llama 3.2 1B Instruct, Q4_K_M | ~0.8 GB | Fits, slower, smarter. Try it if the 0.5B is too limited. |
| Gemma 3 270M | ~0.2 GB | Smallest and fastest; only simple instructions. |
| Qwen2.5 1.5B Instruct, Q4_K_M | ~1.0 GB | Too tight with a 2 GB board once the OS and Aurora are resident. The unit's `MemoryMax` will stop it rather than let it OOM the machine. |

Speed is the honest trade: a 4-core A53 generates a few tokens per second, so
expect short answers to take seconds, not milliseconds. Xander is capped at
about 120 words for this reason.

## Install

On the Pi, from this directory:

```bash
sudo ./install-local-model.sh
```

It installs build tools, builds `llama-server`, downloads
`qwen2.5-0.5b-instruct-q4_k_m.gguf` from
[`Qwen/Qwen2.5-0.5B-Instruct-GGUF`](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF),
and enables `aurora-llama.service` on `127.0.0.1:8080`. It waits for
`/v1/models` to answer before reporting success.

Override with environment variables if you need to:

```bash
sudo MODEL_FILE=Llama-3.2-1B-Instruct-Q4_K_M.gguf \
     MODEL_URL=https://huggingface.co/... \
     ./install-local-model.sh
```

## Point Aurora at it

Aurora → **Xander → Local model**:

- tick **Use a local model**
- endpoint `http://127.0.0.1:8080/v1` (Ollama: `http://127.0.0.1:11434/v1`)
- model: press **Test connection** and pick the id the server lists
- **Save**, then ask something in the conversation

The settings live in Aurora's database, so they survive a restart and follow the
board. `AURORA_XANDER_BASE_URL` / `AURORA_XANDER_MODEL` still work as the
environment fallback for an existing deployment; a saved local model takes
precedence.

## Ollama instead

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:0.5b
```

Ollama listens on `127.0.0.1:11434` and exposes the same OpenAI-compatible
shape. Use that URL and the model id Ollama reports.

## If Aurora says it cannot reach the model

- `systemctl status aurora-llama` and `journalctl -u aurora-llama -n 50`.
- `curl http://127.0.0.1:8080/v1/models` — if that fails, Aurora is right and
  the model server is the problem.
- Starting a model on another machine in the house? Bind it to the LAN
  (`--host 0.0.0.0`) and expect no authentication on that port: keep it on a
  trusted network or behind a firewall.
- Aurora never invents a reply when the server is down; the turn fails with the
  operating system's reason.

## Uninstall

```bash
sudo systemctl disable --now aurora-llama
sudo rm /etc/systemd/system/aurora-llama.service
sudo rm -rf /srv/aurora-models /opt/llama.cpp
sudo systemctl daemon-reload
```

Aurora keeps working: untick the local model and the briefing is unaffected.
