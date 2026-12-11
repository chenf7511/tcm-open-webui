<h2>Open WebUI</h2>

**岐元中医智能体开发交接（2026-12-10）：请从 [START_HERE.md](START_HERE.md) 开始。** 完整新版在 `codex/care-platform-handoff-20261210` 分支；交接时 `main` 仍为上游基线。接续说明、Antigravity提示词、运行与测试方法均在交接入口中。

This fork powers the 岐元中医智能体 hospital workspace. See the [standalone platform and migration guide](docs/ops/care-standalone-platform-20261205.md) and [standalone verification record](docs/testing/care-standalone-platform-20261205.md), plus the [care workspace usage guide](docs/ops/care-hospital-platform-20261204.md). Upstream attribution and license are retained below.

Engineering release 2026.12.06.1 adds [institution usage and stable expert connection support](docs/ops/care-usage-and-expert-20261206.md), with an [iteration plan](docs/architecture/care-iteration-20261206.md), [next iterations and acceptance gates](docs/architecture/care-next-iterations-20261206.md), [cross-device contract](docs/architecture/care-cross-device-20261206.md), and [production verification evidence and clinical candidate limitations](docs/testing/care-iteration-20261206.md). The unpassed clinical prompt candidate is not part of the production change.

The clinical-context policy is documented in the [operations guide](docs/ops/care-context-policy.md) and [five-workstream acceptance record](docs/testing/care-context-acceptance-20261205.md). Context flags remain off by default; the standalone deployment explicitly enables the reviewed policy for all active institutions. Earlier records describing the single-institution pilot are historical, not the standalone rollout configuration.

For the separate platform super-admin account, institution and account management, see the [platform administration guide](docs/ops/care-platform-administration-20261204.md) and [administration verification record](docs/testing/care-platform-admin-20261204.md). See [branding and protected diagnostics](docs/ops/care-branding-and-diagnostics.md) for prompt provenance and diagnostic access.

<p>Open WebUI is <a href="https://docs.openwebui.com/"><strong>a home for AI</strong></a>: an extensible, easy-to-use, self-hosted platform built to run entirely offline. Connect local models through Ollama, use OpenAI-compatible APIs for local and cloud models, or add agents through <a href="https://docs.openwebui.com/features/open-terminal/agents">Agent Client Protocol (ACP)</a>.</p>

[English](README.md) |
[简体中文](README.zh.md) |
[繁體中文](README.zht.md) |
[한국어](README.ko.md) |
[Deutsch](README.de.md) |
[Español](README.es.md) |
[Français](README.fr.md) |
[Italiano](README.it.md) |
[Dansk](README.da.md) |
[日本語](README.ja.md) |
[Polski](README.pl.md) |
[Русский](README.ru.md) |
[Bosanski](README.bs.md) |
[العربية](README.ar.md) |
[Norsk](README.no.md) |
[Português (Brasil)](README.br.md) |
[ไทย](README.th.md) |
[Türkçe](README.tr.md) |
[Українська](README.uk.md) |
[বাংলা](README.bn.md) |
[Ελληνικά](README.gr.md) |
[Tiếng Việt](README.vi.md)

[![Open WebUI Demo](https://cdn.openwebui.com/open-webui-demo.gif)](https://docs.openwebui.com/)

![GitHub stars](https://img.shields.io/github/stars/open-webui/open-webui?style=social)
![GitHub forks](https://img.shields.io/github/forks/open-webui/open-webui?style=social)
![GitHub watchers](https://img.shields.io/github/watchers/open-webui/open-webui?style=social)
![GitHub repo size](https://img.shields.io/github/repo-size/open-webui/open-webui)
![GitHub language count](https://img.shields.io/github/languages/count/open-webui/open-webui)
![GitHub top language](https://img.shields.io/github/languages/top/open-webui/open-webui)
![GitHub last commit](https://img.shields.io/github/last-commit/open-webui/open-webui?color=red)
[![Discord](https://img.shields.io/badge/Discord-Open_WebUI-blue?logo=discord&logoColor=white)](https://discord.gg/5rJgQTnV4s)
[![](https://img.shields.io/static/v1?label=Sponsor&message=Support&logo=GitHub&color=%23fe8e86)](https://github.com/sponsors/open-webui)

[Explore Open WebUI →](https://docs.openwebui.com/)

### Installation

#### Python

```bash
# With uv installed (macOS/Linux)
DATA_DIR=~/.open-webui uvx --python 3.12 open-webui@latest serve

# Or install and run with pip (Python 3.12)
pip install open-webui
open-webui serve
```

Then open [http://localhost:8080](http://localhost:8080).

#### Docker

```bash
docker run -d -p 3000:8080 --add-host=host.docker.internal:host-gateway -v open-webui:/app/backend/data --name open-webui --restart always ghcr.io/open-webui/open-webui:main
```

Then open [http://localhost:3000](http://localhost:3000).

| Image tag | Includes                                                                                 |
| --------- | ---------------------------------------------------------------------------------------- |
| `:main`   | Standard image with local AI dependencies                                                |
| `:slim`   | Lightweight image using external services for embeddings, document extraction, and voice |
| `:cuda`   | Open WebUI with CUDA acceleration                                                        |
| `:ollama` | Open WebUI bundled with Ollama                                                           |
| `:dev`    | Latest development build                                                                 |

Add these options to `docker run` before the image name as needed:

| Option                                               | Purpose                                                                                  |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `-e OLLAMA_BASE_URL=http://your-ollama-server:11434` | Connect to Ollama on another server                                                      |
| `-e OPENAI_API_KEY=your_secret_key`                  | Set your OpenAI API key                                                                  |
| `-e HF_HUB_OFFLINE=1`                                | Disable Hugging Face model downloads for offline use                                     |
| `--gpus all`                                         | Enable Nvidia GPU access for `:cuda` or `:ollama`; requires the Nvidia Container Toolkit |

See the [Docker installation guide](https://docs.openwebui.com/getting-started/quick-start/) for setup instructions and configuration options.

#### Desktop App

[Download the native desktop app](https://github.com/open-webui/desktop) for macOS, Windows, and Linux.

[Read the docs →](https://docs.openwebui.com/getting-started/)

### Ecosystem

- [Open Terminal](https://github.com/open-webui/open-terminal) / [Terminals (Enterprise)](https://github.com/open-webui/terminals): The action layer that turns Open WebUI into a full agent harness, with enterprise orchestration for per-user workspaces.
- [Knowledge Base Sync (oikb)](https://github.com/open-webui/oikb): Mirror folders, repos, buckets, and wikis into Open WebUI Knowledge Bases with incremental sync.
- [Open WebUI Computer](https://github.com/open-webui/computer): Your computer in any browser: files, editor, terminal, git, and optional AI agents, running on your real machine.

See the [ecosystem documentation](https://docs.openwebui.com/ecosystem/) for details.

### Troubleshooting and Updates

See the [troubleshooting guide](https://docs.openwebui.com/troubleshooting/) for connection issues and the [updating guide](https://docs.openwebui.com/getting-started/updating) to update your installation.

### Documentation

Start with the [current care capabilities and delivery status](docs/care-platform-status.md) for production state, release verification, offline regression commands, and remaining acceptance gates. Product release 2026.12.09.1 is active with unified native streaming and review of the same reply; see the [unified-stream delivery record](docs/testing/care-unified-stream-20261209.md) for the deployed artifacts and acceptance limits, and the [2026-12-10 handoff verification](docs/handoff/verification-20261210.md) for the fresh source-handoff regressions. The earlier [delivery and paired baseline record](docs/testing/care-config-baseline-20261207.md) retains the engineering audit of the collected baseline. Clinical quality and superiority have not been scored. The dated records below retain their original scope.

Engineering release 2026.12.07.3 was deployed and verified by 10:17:39 on 2026-12-07 (Beijing time), using runtime commit `969c82a`. See the [folder reference constraint and production acceptance record](docs/testing/care-folder-reference-20261207.md) for the forward-only migration, fresh 286 related checks, final-build browser and archive restoration checks, unchanged business rows and zero foreign-key violations. The [22-check concurrency acceptance record](docs/testing/care-concurrency-closeout-20261207.md) covers five simulated session endpoints, duplicate submissions and concurrent stops, including a repeat on the final build. The [migration and restore guidance](docs/ops/care-standalone-platform-20261205.md#发布备份与切换) and [stop guidance](docs/ops/care-usage-and-expert-20261206.md#共享档案主动停止202612072已上线) retain the operating limits. The earlier backup-copy drill verified 913 original-file references; full application recovery, offsite disaster recovery and old-service retirement remain separate gates. Clinical v8 and the 12 deployed context settings are unchanged by this engineering release.

Engineering release 2026.12.07.2 adds a visible incomplete warning when the author stops a shared-archive reply, while preserving the final received text and allowing the next queued request to proceed after stopping. See the [stop procedure and limits](docs/ops/care-usage-and-expert-20261206.md#共享档案主动停止202612072已上线) and [acceptance record with exact release artifacts](docs/testing/care-native-stop-20261207.md). Production 2026.12.07.2 was activated at 04:55:13 on 2026-12-07 (Beijing time); desktop/mobile live-stop, permissions, buffered-tail persistence and production checks are recorded separately. The [2026.12.07.1 interruption-recovery evidence](docs/testing/care-interruption-recovery-20261207.md) remains historical: a process crash can still lose text since the last checkpoint, and unknown usage remains subject to reconciliation.

For the 2026.12.06.3 original and adopted plan views, see the [reading instructions](docs/ops/care-hospital-platform-20261204.md#方案正文追溯) and [acceptance record](docs/testing/care-original-plan-view-20261206.md). The included [SMS worker isolation fix](docs/testing/care-sms-worker-20261206.md) was deployed separately. Reading an original plan establishes neither adoption nor execution, and these engineering checks do not validate clinical safety.

For the 2026.12.06.2 expert connection compatibility fix, see the [rollout evidence and reconnection instructions](docs/testing/care-expert-oauth-compat-20261206.md). Subsequent reauthorization, tool refresh and a fictional fixed-opinion round trip are recorded in the [current handoff](docs/handoff/care-platform-handoff-20261210.md#6-专家移动端和费用); real clinical expert review still requires business acceptance.

For care archive creation, see the [name-only entry and same-name verification instructions](docs/ops/care-hospital-platform-20261204.md) and [verification record](docs/testing/care-auto-archive-number-20261204.md). Existing institution numbers are optional; an automatically assigned archive number does not establish a person's identity.

Imported diagnosis, wellness, treatment-assistance and older report documents appear as read-only cards grouped by source encounter, with separate version selection and a chapter-based reader. See the [history viewing instructions](docs/ops/care-hospital-platform-20261204.md), [card and reader verification status](docs/testing/care-history-cards-20261204.md), and [initial history projection record](docs/testing/care-legacy-conversation-20261204.md); historical drafts are not automatically adopted.

See the [docs](https://docs.openwebui.com/) for configuration and usage, and the [roadmap](https://docs.openwebui.com/roadmap/) for planned work.

For Docker Compose, Kubernetes, and other setups, see the [installation docs](https://docs.openwebui.com/getting-started/).

### Support

[Open an issue](https://github.com/open-webui/open-webui/issues) or [start a discussion](https://github.com/open-webui/open-webui/discussions).

Find us on [Reddit](https://www.reddit.com/r/OpenWebUI/), [X](https://x.com/OpenWebUI), and [Discord](https://discord.gg/5rJgQTnV4s).

### Security

Report vulnerabilities privately through [GitHub security advisories](https://github.com/open-webui/open-webui/security). Security reports are accepted only through GitHub.

### Star History

<a href="https://star-history.com/#open-webui/open-webui&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=open-webui/open-webui&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=open-webui/open-webui&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=open-webui/open-webui&type=Date" />
  </picture>
</a>

#### License

Includes code under the Open WebUI License, which requires preserving the Open WebUI branding, and prior contributions under their original licenses. See [LICENSE](./LICENSE) and [LICENSE_HISTORY](./LICENSE_HISTORY) for terms and history.

[Enterprise](https://docs.openwebui.com/enterprise) · [Careers](https://careers.openwebui.com/) · [Sponsor](https://github.com/sponsors/open-webui)

Created by [Timothy Jaeryang Baek](https://github.com/tjbck).
