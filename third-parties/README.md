# third-parties — banchi VSCode (non committati)

Questa cartella ospita SOLO materiale di lettura per confrontare Longrun con
l'ecosistema VSCode-open. I clone veri non si committano mai (vedi `.gitignore`).

| candidato | repo | licenza | perché guardarlo |
|---|---|---|---|
| vscode (upstream) | https://github.com/microsoft/vscode | MIT | riferimento Code-OSS, verità su Extension API (`src/vs/workbench/api/`, `extensions/`) |
| vscodium | https://github.com/VSCodium/vscodium | MIT | build senza telemetria, Open-VSX — esempio "total open" più pulito |
| openvscode-server | https://github.com/gitpod-io/openvscode-server | EPL/MIT | VSCode come server web, confronto con `:8790` |
| positron | https://github.com/posit-dev/positron | Elastic-2.0 | esempio di quanto costa mantenere un fork pesante |

Regole:

- Clone solo shallow e filtrato, mai commit:
  `git clone --depth 1 --filter=blob:none --sparse <url> third-parties/<nome>`
  poi `git sparse-checkout set --no-cone <soli path che servono>`.
- Leggere solo quello che serve: `src/vs/workbench/api/`, `extensions/`,
  `git log --oneline -5`. Niente build Electron in questo repo.

## Clone effettuato (2026-12-09, worktree `evo/vscode-analysis`)

- Repo: `https://github.com/microsoft/vscode.git`, HEAD `fcd69c2`
  (`git ls-remote ... HEAD` = stessa SHA: clone fedele all'upstream).
- Checkout sparse: `package.json`, `LICENSE.txt`, `README.md`, `resources`,
  `src/vs/workbench/api`, `extensions` → **151M** invece di ~5GB.
- `package.json`: `name: code-oss-dev`, versione `1.151.0` — il prodotto open
  si chiama Code-OSS, NON "Visual Studio Code" (il brand è del binario Microsoft).
- `LICENSE.txt`: MIT, copyright Microsoft 2015–present. Fork chiuso permesso
  (modello Cursor/Trae), basta tenere il copyright.
- `product.json` **assente** nel repo, zero riferimenti a `extensionsGallery`
  nei json clonati: Marketplace, telemetria e branding sono **iniettati alla
  build Microsoft**, non sono nel sorgente open. Chi forka li sostituisce
  (come fanno Cursor/Trae/VSCodium).
- Extension Host (`src/vs/workbench/api/common/`) espone tutto ciò che serve
  al modello B (extension tipo Roo-Code): `extHostChatAgents2`,
  `extHostChatSessions`, `extHostLanguageModels`, `extHostLanguageModelTools`,
  `extHostMcp`, `extHostCodeMapper`, `extHostAgentEditorComments`,
  `extHostSecrets` (token mai nel repo), `extHostWebview`, più i classici
  editor/terminal/diagnostica/SCM/debug/search/testing.
- `extensions/` built-in tutte open: linguaggi, `git`, `github`, `copilot`,
  `prompt-basics`, `notebook-renderers`, `tunnel-forwarding`, ...

## Conclusione (conferma B, con prove dal clone)

- La direzione è **B: VSCode thin-client di Longrun via extension MIT**
  (`MyRepos/longrun-vscode/`), server Python AGPL intatto sulla `:8790`.
- Le API per farlo esistono e sono open: chat agents, language-model tools,
  MCP, secrets, webview — nessuna richiede il binario closed Microsoft.
- La direzione A (harness Python dentro Electron) resta scartata: rewrite
  TS + AGPL che contagia il fork + rebase/build pesante. Non è un limite
  ideologico: `code-oss-dev` 1.151.0 dimostra che il fork parte da MIT, ma
  Longrun è AGPL dalla nascita e copiarlo dentro cambierebbe la licenza
  del distribuito.
