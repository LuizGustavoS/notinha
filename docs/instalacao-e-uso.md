# notinha · Instalação e uso (CLI e MCP)

Guia passo a passo para instalar o **notinha** e usar de dois jeitos:

- **CLI**: comandos no terminal (`uv run notinha emitir ...`).
- **MCP**: pelo Claude, em português (*"emite a nota da RJ Corretora"*), com o agente
  `notinha` e as travas de emissão.

Os dois usam o mesmo código, o mesmo `.env` e o mesmo banco em `dados/`. Detalhes de cada
assunto (erros, cancelamento, DANFSe, acervo) estão no [README](../README.md); as regras do
projeto, no [CLAUDE.md](../CLAUDE.md).

## Sumário

1. [Antes de começar](#1-antes-de-começar)
2. [Instalação](#2-instalação)
3. [Configuração (.env)](#3-configuração-env)
4. [Conferindo se está tudo certo](#4-conferindo-se-está-tudo-certo)
5. [Usando pelo CLI](#5-usando-pelo-cli)
6. [Usando pelo MCP (Claude)](#6-usando-pelo-mcp-claude)
7. [Produção: o que precisa estar ligado](#7-produção-o-que-precisa-estar-ligado)
8. [Problemas comuns](#8-problemas-comuns)
9. [Atualizar e fazer backup](#9-atualizar-e-fazer-backup)

---

## 1. Antes de começar

| Precisa de | Para quê | Como conseguir |
|---|---|---|
| **uv** | instala o Python certo e as dependências | `curl -LsSf https://astral.sh/uv/install.sh \| sh` ou `brew install uv` |
| **Python 3.11+** | o uv cuida disso sozinho | — |
| **Certificado A1** (`.pfx`) da empresa | autenticar na Sefin e no ADN, e assinar as notas | o arquivo e a senha do e-CNPJ |
| **Claude Code** *(só para o MCP)* | conversar com o agente | app desktop ou `claude` no terminal |

Guarde o `.pfx` **fora da pasta do projeto**. Ele nunca vai para o git, mas é melhor nem estar
por perto.

## 2. Instalação

```bash
cd ~/git/nfs          # a pasta do projeto
uv sync               # cria o .venv e instala tudo (inclusive o servidor MCP)
```

Pronto: os comandos `notinha` (CLI) e `notinha-mcp` (servidor MCP) ficam disponíveis via
`uv run`.

## 3. Configuração (.env)

```bash
cp .env.example .env
```

Abra o `.env` no editor e preencha:

| Variável | O que é | Exemplo |
|---|---|---|
| `NFS_AMBIENTE` | `homologacao` (teste, sem valor fiscal) ou `producao` | `homologacao` |
| `NFS_CERT_PATH` | caminho do `.pfx` | `/Users/voce/certificados/empresa.pfx` |
| `NFS_CERT_SENHA` | senha do `.pfx` (nunca aparece em tela nem em erro) | — |
| `NFS_CNPJ` | CNPJ da empresa, igual ao do certificado | `11.222.333/0001-81` |
| `NFS_MUNICIPIO_IBGE` | código IBGE do município (7 dígitos) | `4107207` |
| `NFS_SERIE_DPS` | série da numeração; não troque sem motivo | `1` |
| `NFS_REGIME_APURACAO_SN` | `1` = federais e ISS pelo Simples (decisão do contador) | `1` |
| `NFS_PERCENTUAL_SIMPLES` | percentual aproximado de tributos; vazio = não informa | `6` |
| `NFS_MCP_PRODUCAO` | libera produção **pelo MCP**; desligado por padrão (ver [seção 7](#7-produção-o-que-precisa-estar-ligado)) | `false` |

Os comandos procuram o `.env` e a pasta `dados/` **na pasta atual**: rode sempre da raiz do
projeto. O servidor MCP vai para a raiz sozinho.

## 4. Conferindo se está tudo certo

```bash
uv run notinha certificado                     # CNPJ, titular e validade do certificado
uv run notinha municipio --ambiente producao   # o município aceita emissão pela API?
uv run notinha listar                          # notas do acervo (vazio na primeira vez)
```

| Se aparecer | Significa |
|---|---|
| `Validade: ... (N dias)` | certificado e senha certos |
| `Aderente aos emissores públicos nacionais: sim` | o município aceita emissão pela API naquele ambiente |
| `Config inválido: NFS_...` | falta ou está errada uma variável do `.env` |

---

## 5. Usando pelo CLI

Todos os comandos rodam com `uv run` na frente. `uv run notinha <comando> --help` mostra as
opções.

### 5.1 Trazer as notas que já existem

```bash
uv run notinha sincronizar --ambiente producao   # tudo do CNPJ no ADN (só leitura)
uv run notinha importar ~/Downloads/*.xml         # ou XMLs baixados do portal
```

A sincronização traz as notas emitidas (inclusive pelo Emissor Web), as recebidas e os
cancelamentos. Pode rodar quantas vezes quiser: ela continua de onde parou.

### 5.2 Consultar

```bash
uv run notinha listar                            # emitidas, com total das autorizadas
uv run notinha listar --mes 2026-11 --todas      # emitidas e recebidas de novembro
uv run notinha listar --canceladas
uv run notinha consultar <chave-de-acesso>       # a nota direto na Sefin
```

### 5.3 Emitir

1. **Monte o rascunho** em `dados/notas/` (um JSON por nota; copie um anterior do mesmo
   cliente). Exemplo fictício em [`exemplos/nota-exemplo.json`](../exemplos/nota-exemplo.json).
2. **Prévia** (monta e assina, sem enviar):
   ```bash
   uv run notinha previa dados/notas/2026-11-10-cliente.json
   ```
3. **Emissão:**
   ```bash
   uv run notinha emitir dados/notas/2026-11-10-cliente.json
   ```
   Em produção, o comando também exige `--confirmo-producao`.
4. **PDF:**
   ```bash
   uv run notinha danfse dados/xml/2026/11/DPS4107…0001-nfse.xml
   ```

Se o envio ficar sem resposta, **não emita de novo**:

```bash
uv run notinha reconciliar
```

Se a Sefin confirmar que não gerou a nota, espere 30 minutos e rode
`uv run notinha descartar <Id da DPS>`.

### 5.4 Cancelar

```bash
uv run notinha cancelar <chave> --motivo erro-emissao \
  --justificativa "Valor do serviço informado errado"
```

Os motivos são `erro-emissao`, `nao-prestado` ou `outros`; a justificativa tem de 15 a 255
caracteres. Em produção, acrescente `--confirmo-producao`.

### Referência rápida

| Comando | O que faz | Fala com a Sefin/ADN? |
|---|---|:---:|
| `certificado` | mostra CNPJ, titular e validade | — |
| `municipio [--ambiente] [--servico]` | convênio e adesões do município; alíquota do ISS | ✅ só lê |
| `sincronizar [--ambiente]` | traz as notas do CNPJ do ADN | ✅ só lê |
| `importar <xml>...` | põe XMLs de notas ou cancelamentos no acervo | — |
| `listar [--mes] [--recebidas\|--todas] [--canceladas]` | lista o acervo com total | — |
| `consultar <chave>` | mostra uma NFS-e direto na Sefin | ✅ só lê |
| `previa <json>` | monta e assina a DPS, sem enviar | — |
| `emitir <json> [--confirmo-producao]` | emite a nota | ✅ envia |
| `reconciliar` | resolve envios sem resposta | ✅ só lê |
| `descartar <id-dps>` | dá como perdida uma DPS que a Sefin não recebeu | ✅ só lê |
| `cancelar <chave> --motivo --justificativa` | cancela (evento e101101) | ✅ envia |
| `danfse <xml> [-o pdf] [--cancelada\|--substituida]` | gera o PDF da nota | — |

---

## 6. Usando pelo MCP (Claude)

### 6.1 O que é

O MCP (Model Context Protocol) deixa o Claude usar as funções do notinha como **ferramentas**.
O servidor `notinha-mcp` roda na sua máquina; o agente `notinha` sabe o procedimento de emissão
e só enxerga essas ferramentas.

```mermaid
flowchart LR
    V["você<br/>(em português)"] --> A["agente notinha"]
    A --> M["servidor notinha-mcp<br/>(na sua máquina)"]
    M --> S[("Sefin / ADN")]
    M --> D[("dados/<br/>banco e XMLs")]
```

### 6.2 Ativar no Claude Code

Nada a instalar além da [seção 2](#2-instalação). O projeto já traz:

| Arquivo | Papel |
|---|---|
| `.mcp.json` | registra o servidor `notinha` (`uv run notinha-mcp`) |
| `.claude/agents/notinha.md` | o agente e as regras de emissão |
| `.claude/settings.json` | quais ferramentas pedem aprovação, e o hook de trava |
| `.claude/hooks/trava_notinha.py` | auditoria e bloqueio de produção não liberada |

1. **Abra o Claude Code nesta pasta.** Se ele já estava aberto, feche e abra de novo.
2. **Aprove o servidor do projeto** quando o Claude Code perguntar. Para conferir, use `/mcp`:
   o `notinha` deve aparecer conectado.
3. **Peça em português.** O Claude chama o agente `notinha` sozinho; dá para pedir direto
   ("usa o agente notinha para...").

### 6.3 Exemplos de pedidos

| Você pede | O que acontece |
|---|---|
| *"Quanto faturei em novembro?"* | `listar_notas` e o total das autorizadas, sem pedir aprovação |
| *"Sincroniza as notas com o portal"* | `sincronizar` (só leitura no ADN) |
| *"Gera o PDF da nota 3"* | `gerar_danfse`, com a marca d'água certa se estiver cancelada |
| *"Emite a nota da RJ Corretora de dezembro, mesmo valor"* | rascunho → prévia com o resumo → pede o seu "sim" → `emitir_nota` (abre a janela de aprovação) → PDF |
| *"Cancela a nota 3, valor errado"* | mostra a nota, confirma motivo e justificativa → `cancelar_nota` (janela de aprovação) |
| *"O município aceita emissão em homologação?"* | `consultar_municipio` |

### 6.4 As ferramentas

| Ferramenta | O que faz | Pede aprovação? |
|---|---|:---:|
| `listar_notas` | acervo, com filtros e total | — |
| `detalhar_nota` | todos os campos de uma nota | — |
| `listar_rascunhos` | os JSONs em `dados/notas/` | — |
| `salvar_rascunho` | grava um rascunho (não emite) | — |
| `previa` | monta e assina sem enviar; devolve o resumo | — |
| `consultar_municipio` | convênio e alíquota | — |
| `sincronizar` | traz as notas do ADN | — |
| `reconciliar` | resolve envios sem resposta | — |
| `gerar_danfse` | gera o PDF ao lado do XML | — |
| `emitir_nota` | emite a nota do rascunho | ✅ **sempre** |
| `cancelar_nota` | cancela uma nota | ✅ **sempre** |
| `descartar_dps` | dá como perdida uma DPS sem resposta | ✅ **sempre** |

### 6.5 As travas da emissão

Uma emissão pelo MCP passa por quatro camadas. Qualquer uma pode parar a nota:

| # | Camada | O que garante |
|---|---|---|
| 1 | **Agente** | prévia com o **ambiente** e o seu "sim" antes; não inventa código de serviço; envio sem resposta vira `reconciliar`, nunca uma nova emissão |
| 2 | **Aprovação do Claude Code** | a janela com os parâmetros, a cada emissão, cancelamento ou descarte |
| 3 | **Hook** | registra a tentativa em `dados/auditoria-mcp.jsonl` e barra produção sem liberação, antes de a ferramenta rodar |
| 4 | **Servidor** | produção só com `NFS_MCP_PRODUCAO=true` e `confirmo_producao`; ambiente sempre o do `.env` |

> **⚠️ Em modos do Claude Code que aprovam tudo sozinhos**, a camada 2 não aparece. As camadas
> 3 e 4 continuam valendo.

### 6.6 Em outro cliente MCP (opcional)

Para usar o servidor fora do Claude Code (por exemplo, no app Claude Desktop), registre-o com
o caminho completo da pasta:

```json
{
  "mcpServers": {
    "notinha": {
      "command": "uv",
      "args": ["run", "--directory", "/Users/voce/git/nfs", "notinha-mcp"]
    }
  }
}
```

**Atenção:** fora do Claude Code **não existem** o agente, a janela de aprovação configurada no
projeto nem o hook. Ficam só a trava do servidor (camada 4) e o que o próprio cliente pedir
de aprovação. Mantenha `NFS_MCP_PRODUCAO` desligado nesses clientes.

Para testar as ferramentas sem o Claude, use o MCP Inspector (precisa de Node.js):

```bash
npx @modelcontextprotocol/inspector uv run notinha-mcp
```

---

## 7. Produção: o que precisa estar ligado

| Para emitir/cancelar em produção pelo... | Precisa |
|---|---|
| **CLI** | `NFS_AMBIENTE=producao` no `.env` **e** `--confirmo-producao` no comando |
| **MCP** | `NFS_AMBIENTE=producao` **e** `NFS_MCP_PRODUCAO=true` no `.env`, o agente passar `confirmo_producao` (só se você pediu produção) **e** você aprovar a janela |

> **⚠️ Hoje: não emita em produção pelo notinha.** A produção ainda valida as notas no leiaute
> antigo (NT 004), e o notinha gera o leiaute novo (NT 009), previsto para entrar em produção em
> 01/12/2026. Até lá, emita pelo Emissor Web e use o notinha para consultar, sincronizar e gerar
> os PDFs. Detalhes em "Contexto fiscal" no [CLAUDE.md](../CLAUDE.md).

## 8. Problemas comuns

| Sintoma | O que fazer |
|---|---|
| `Config inválido: NFS_...` | corrija a variável no `.env` |
| `Senha do certificado inválida ou arquivo corrompido` | confira `NFS_CERT_PATH` e `NFS_CERT_SENHA` |
| `CNPJ do certificado (...) difere do configurado` | `NFS_CNPJ` tem de ser o mesmo do certificado |
| `ConnectionError ... Connection reset by peer` | instabilidade do ADN; rode de novo (a sincronização continua de onde parou) |
| `Rejeitado (HTTP 400): E0039` | o município não aderiu ao emissor nacional naquele ambiente; confira com `notinha municipio` e fale com a prefeitura |
| `A nota PODE ter sido gerada` | **não emita de novo**: `notinha reconciliar` |
| `notinha` não aparece em `/mcp` | feche e abra o Claude Code na pasta do projeto e aprove o servidor; teste `uv run notinha-mcp` no terminal (ele fica esperando, sem mostrar nada: isso é normal; saia com Ctrl+C) |
| Agente recusa produção (`NFS_MCP_PRODUCAO`) | é a trava funcionando; libere no `.env` só quando for hora (seção 7) |

## 9. Atualizar e fazer backup

```bash
git pull            # se o projeto estiver num repositório remoto
uv sync             # atualiza as dependências
uv run pytest       # confere se está tudo funcionando
```

**Backup:** a pasta `dados/` tem o banco de numeração, os XMLs (registro fiscal, guarde pelo
prazo legal) e as notas. Copie a pasta inteira, com nenhum comando rodando:

```bash
tar czf ~/Backups/notinha-dados-$(date +%F).tar.gz dados
```

**Nunca apague `dados/nfs.sqlite3`:** a numeração recomeçaria do 1.
