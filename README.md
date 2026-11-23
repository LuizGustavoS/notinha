# notinha · Emissor de NFS-e Nacional

Emite as notas fiscais de serviço da própria empresa (ME/EPP do Simples Nacional) direto na
API da **Sefin Nacional**, pela linha de comando. Uso interno, não é produto.

**Passo a passo de instalação e uso, do CLI e do MCP:** [docs/instalacao-e-uso.md](docs/instalacao-e-uso.md)

```mermaid
flowchart LR
    J["📄 nota.json<br/>(o que você preenche)"] --> D["✍️ DPS assinada<br/>certificado A1"]
    D -->|"POST /nfse"| S[("🏛️ Sefin Nacional")]
    S -->|"NFS-e autorizada"| X["🗂️ dados/xml/<br/>DPS + NFS-e"]
    D --> X
    B[("🔢 dados/nfs.sqlite3<br/>numeração e status")] -. "reserva o número<br/>antes de enviar" .-> D
```

> **⚠️ Antes de emitir em produção**
> Hoje a produção e a homologação estão em leiautes diferentes, e este sistema segue o da
> homologação (NT 009). Até a NT 009 entrar em produção (prevista para 01/12/2026), emita em
> produção pelo Emissor Web. Detalhes em [CLAUDE.md](CLAUDE.md), seção "Contexto fiscal".

## Sumário

1. [Instalação e configuração](#1-instalação-e-configuração)
2. [Comandos](#2-comandos)
3. [Emitindo uma nota](#3-emitindo-uma-nota)
4. [Quando algo dá errado](#4-quando-algo-dá-errado)
5. [Cancelamento](#5-cancelamento)
6. [O PDF da nota (DANFSe)](#6-o-pdf-da-nota-danfse)
7. [Acervo de notas: sincronizar, importar e listar](#7-acervo-de-notas-sincronizar-importar-e-listar)
8. [Pelo Claude: servidor MCP e agente](#8-pelo-claude-servidor-mcp-e-agente)
9. [A pasta `dados/`: notas, banco de numeração e XMLs](#9-a-pasta-dados-notas-banco-de-numeração-e-xmls)
10. [Desenvolvimento](#10-desenvolvimento)

---

## 1. Instalação e configuração

```bash
uv sync                 # instala as dependências
cp .env.example .env    # depois preencha o .env (ver tabela abaixo)
uv run notinha certificado  # confere caminho, senha e validade do certificado
```

O `.env` fica fora do git. As variáveis principais (todas com prefixo `NFS_`; a lista
completa e comentada está no `.env.example`):

| Variável | Para quê | Exemplo |
|---|---|---|
| `NFS_AMBIENTE` | `homologacao` (teste, sem valor fiscal) ou `producao` | `homologacao` |
| `NFS_CERT_PATH` | caminho do certificado A1 (`.pfx`), de preferência fora do projeto | `/Users/voce/cert/empresa.pfx` |
| `NFS_CERT_SENHA` | senha do `.pfx`; nunca aparece em tela nem em erro | — |
| `NFS_CNPJ` | CNPJ da empresa; tem de ser o mesmo do certificado | `11.222.333/0001-81` |
| `NFS_MUNICIPIO_IBGE` | código IBGE do município (7 dígitos, não é o CEP) | `4107207` |
| `NFS_SERIE_DPS` | série da numeração; não troque sem motivo | `1` |
| `NFS_REGIME_APURACAO_SN` | `1` = federais e ISS pelo Simples (decisão do contador) | `1` |
| `NFS_PERCENTUAL_SIMPLES` | percentual aproximado de tributos; vazio = não informa | `6` |

Rode os comandos **sempre da raiz do projeto**: o `.env` e a pasta `dados/` são procurados na
pasta atual.

### Conferindo o certificado

`notinha certificado` abre o certificado indicado no `.env` e mostra:

```text
CNPJ:     11222333000181
Titular:  EMPRESA EXEMPLO LTDA
Validade: 25/09/2027 (306 dias)
```

Serve para confirmar caminho e senha. Não acessa a Sefin. Também não compara o CNPJ com o
`NFS_CNPJ` nem barra certificado vencido: essas conferências ficam com o `previa` e o
`emitir`.

---

## 2. Comandos

| Comando | O que faz | Fala com a Sefin? | Exige `--confirmo-producao` em produção? |
|---|---|:---:|:---:|
| `notinha certificado` | mostra CNPJ, titular e validade do certificado | — | — |
| `notinha previa <nota.json>` | monta e assina a DPS e imprime, **sem enviar nem reservar número** | — | — |
| `notinha emitir <nota.json>` | emite a nota | ✅ envia | ✅ |
| `notinha consultar <chave>` | mostra os dados de uma NFS-e | ✅ só lê | — |
| `notinha reconciliar` | confere envios que ficaram sem resposta e baixa XMLs que faltam | ✅ só lê | — |
| `notinha descartar <id-dps>` | dá como perdida uma DPS que a Sefin confirma não ter recebido | ✅ só lê | — |
| `notinha cancelar <chave> ...` | cancela uma NFS-e (evento e101101) | ✅ envia | ✅ |
| `notinha municipio` | mostra convênio e adesões do município (`--servico` traz a alíquota do ISS) | ✅ só lê (ADN) | — |
| `notinha danfse <nfse.xml>` | gera o PDF da nota (DANFSe) a partir do XML autorizado | — | — |
| `notinha sincronizar` | traz do ADN as notas do CNPJ (emitidas aqui, no Emissor Web e recebidas) | ✅ só lê (ADN) | — |
| `notinha importar <xml>...` | põe no acervo XMLs de notas ou cancelamentos baixados à mão | — | — |
| `notinha listar` | lista as notas do acervo local, com total do período | — | — |

Todos rodam com `uv run` na frente (ex.: `uv run notinha reconciliar`). `notinha <comando> --help`
mostra as opções de cada um.

---

## 3. Emitindo uma nota

A nota é um JSON com o que muda de uma nota para outra. Os dados da empresa vêm do `.env`.

```json
{
  "competencia": "2026-11-09",
  "valor": "17192.50",
  "servico": {
    "codigo_tributacao_nacional": "170601",
    "codigo_nbs": "114061900",
    "descricao": "Prestação de serviços"
  },
  "tomador": {
    "documento": "11.444.777/0001-61",
    "nome": "CLIENTE EXEMPLO LTDA",
    "endereco": { "municipio_ibge": "4107207", "cep": "85660-000",
                  "logradouro": "RUA X", "numero": "16", "bairro": "CENTRO" }
  },
  "iss_retido_pelo_tomador": false
}
```

Códigos de serviço e valores tributários são decisão do contador.

| Pasta | O que guarda | Vai para o git? |
|---|---|:---:|
| [`exemplos/`](exemplos/) | notas fictícias, para referência | ✅ |
| `dados/notas/` | as notas reais da empresa (têm dados de clientes) | ❌ (`dados/` está no `.gitignore`) |

```bash
uv run notinha previa dados/notas/2026-11-10-rj-corretora.json   # 1. confere o XML, sem enviar
uv run notinha emitir dados/notas/2026-11-10-rj-corretora.json   # 2. emite (no ambiente do .env)
```

Em produção são **duas travas**: `NFS_AMBIENTE=producao` no `.env` **e**
`--confirmo-producao` no comando.

---

## 4. Quando algo dá errado

**Envio sem resposta nunca se repete com `emitir`**: a nota pode ter sido gerada, e repetir
criaria uma nota em duplicidade. O caminho é este:

```mermaid
flowchart TD
    E["notinha emitir"] --> R{"A Sefin respondeu?"}
    R -->|"sim, autorizou"| OK["✅ autorizada"]
    R -->|"sim, recusou"| REJ["❌ rejeitada<br/>(número perdido; corrija e emita de novo)"]
    R -->|"não: timeout, queda, erro 5xx"| IND["⏳ indeterminada"]
    IND --> REC["notinha reconciliar"]
    REC -->|"a Sefin tem a nota"| OK
    REC -->|"a Sefin não tem"| ESP["espere 30 min<br/>notinha descartar (Id da DPS)"]
    ESP --> NOVA["emita de novo<br/>(com número novo)"]
```

Mensagens comuns:

| Você vê | O que significa | O que fazer |
|---|---|---|
| `A nota PODE ter sido gerada...` (saída com código 3) | envio sem resposta | `notinha reconciliar`; se a Sefin não tiver a nota, esperar 30 min e `notinha descartar <id-dps>` |
| `Rejeitado (HTTP 400): E0039 ...` | o município não aderiu ao emissor nacional **neste ambiente** | `notinha municipio` para confirmar; quem libera é a prefeitura |
| `Rejeitado ...: E1235 ...` | XML fora do schema que o ambiente espera | ver "Contexto fiscal" no [CLAUDE.md](CLAUDE.md) |
| `Aviso: o XML da NFS-e não foi guardado` | nota autorizada, mas o XML não veio | `notinha reconciliar` baixa depois |
| `Config inválido: NFS_...` | variável faltando ou errada no `.env` | corrigir o `.env` (a mensagem nunca mostra a senha) |

`notinha municipio --ambiente producao` consulta o outro ambiente sem mexer no `.env`. É só
leitura.

---

## 5. Cancelamento

```bash
uv run notinha cancelar <chave-de-acesso> --motivo erro-emissao \
  --justificativa "Valor do serviço informado errado"
```

| Motivo | Quando usar |
|---|---|
| `erro-emissao` | a nota saiu com erro |
| `nao-prestado` | o serviço não foi prestado |
| `outros` | qualquer outro caso (explique na justificativa) |

- A justificativa tem de ter de 15 a 255 caracteres.
- Serve também para nota emitida pelo Emissor Web, desde que seja do CNPJ configurado.
- Antes de enviar, confere na Sefin se a nota já está cancelada. Por isso, se der erro de
  comunicação, **rodar o mesmo comando de novo é seguro**.
- Prazo para cancelar e outras condições são regras da Sefin e voltam como rejeição.

---

## 6. O PDF da nota (DANFSe)

Desde 03/08/2026 a Receita não gera mais o PDF: é o emissor que monta, seguindo a
**NT 008/2026 v1.02**. O PDF sai do XML autorizado da NFS-e:

```bash
uv run notinha danfse dados/xml/2026/11/DPS4107…0001-nfse.xml          # PDF ao lado do XML
uv run notinha danfse ~/Downloads/nota.xml -o nota.pdf                  # XML baixado do portal
uv run notinha danfse nota.xml --cancelada                              # força a marca d'água
```

| O que sai no PDF | De onde vem |
|---|---|
| Todos os campos | só do XML da nota; o que não está no XML aparece como `-` |
| QR Code | link da consulta pública com a chave de acesso |
| "NFS-e SEM VALIDADE JURÍDICA" em vermelho | nota de homologação (`tpAmb` = 2) |
| Marca d'água **CANCELADA** | automática para nota cancelada por este sistema; `--cancelada` para as outras |
| Marca d'água **SUBSTITUÍDA** | `--substituida` |

Não precisa de certificado nem de `.env`: serve também para os XMLs baixados do Emissor Web.

> **Conferido contra o PDF oficial:** para a mesma nota, o texto é igual ao do DANFSe que o
> Emissor Web gera. Onde o portal e a NT divergem, segue-se o portal. Exemplos: ambiente em
> código ("2", "1"), "Total do IBS/CBS" R$ 0,00 sem o grupo IBS/CBS e totais aproximados
> sem o percentual do Simples.

---

## 7. Acervo de notas: sincronizar, importar e listar

O banco local guarda todas as notas da empresa, não só as emitidas por aqui:

```mermaid
flowchart LR
    E["notinha emitir"] --> A[("acervo<br/>dados/nfs.sqlite3")]
    S["notinha sincronizar<br/>(distribuição do ADN)"] --> A
    I["notinha importar<br/>(XMLs baixados)"] --> A
    A --> L["notinha listar"]
```

```bash
uv run notinha sincronizar --ambiente producao   # traz tudo do ADN (só leitura)
uv run notinha importar ~/Downloads/*.xml         # ou importa XMLs baixados do portal
uv run notinha listar --ambiente producao         # emitidas (padrão)
uv run notinha listar --mes 2026-11 --todas       # emitidas e recebidas de novembro
uv run notinha listar --canceladas
```

| Comando | Como funciona |
|---|---|
| `sincronizar` | Lê o feed do ADN (`/contribuintes/DFe/{NSU}`) a partir do último NSU guardado, lote a lote. Traz notas **emitidas** (inclusive pelo Emissor Web), **recebidas** (a empresa como tomadora) e cancelamentos. Pode ser interrompido: continua de onde parou. |
| `importar` | Faz o mesmo com arquivos: XML de NFS-e ou de evento de cancelamento/substituição. |
| `listar` | Mostra número, datas, cliente, valor, situação, origem (`sistema` = emitida por aqui, `externa` = Emissor Web ou outro) e a chave. No fim, o total das autorizadas. |

- **Reimportar ou sincronizar de novo** atualiza a nota, sem duplicar, e nunca desfaz um
  cancelamento.
- **Não existe "apagar":** nota fiscal não sai do registro. A sincronização também nunca
  mexe na numeração das DPS.
- **Formato da resposta do ADN:** segue o que projetos abertos já usam; ainda falta conferir
  com uma chamada real.

---

## 8. Pelo Claude: servidor MCP e agente

No Claude Code, aberto nesta pasta, dá para pedir em português: *"quanto faturei em
novembro?"*, *"gera o PDF da nota 3"*, *"emite a nota da RJ Corretora"*. Quem atende é o
agente **notinha** (`.claude/agents/notinha.md`), usando as ferramentas do servidor MCP
(`notinha-mcp`, registrado em `.mcp.json`). Na primeira vez, o Claude Code pede para aprovar o
servidor do projeto.

| Ferramentas | Quando pedem aprovação |
|---|---|
| `listar_notas`, `detalhar_nota`, `listar_rascunhos`, `previa`, `consultar_municipio`, `sincronizar`, `reconciliar`, `salvar_rascunho`, `gerar_danfse` | nunca: não emitem nada |
| `emitir_nota`, `cancelar_nota`, `descartar_dps` | **sempre**: o Claude Code mostra os parâmetros e espera o seu "sim" |

**As travas da emissão**, de fora para dentro:

```mermaid
flowchart LR
    A["agente<br/>prévia + seu sim"] --> P["Claude Code<br/>janela de aprovação"]
    P --> H["hook<br/>auditoria + produção"]
    H --> S["servidor MCP<br/>NFS_MCP_PRODUCAO"]
    S --> E["servico.Emissor<br/>mesmas regras do CLI"]
```

1. **Agente:** sempre mostra a prévia (tomador, valor, serviço, **ambiente**) e pede confirmação;
   nunca inventa código de serviço; envio sem resposta vira `reconciliar`, nunca uma nova
   emissão.
2. **Aprovação:** cada emissão, cancelamento ou descarte abre a janela do Claude Code
   (`.claude/settings.json`). Em modos que aprovam tudo sozinhos, ela não aparece: por isso
   existem as duas travas seguintes.
3. **Hook** (`.claude/hooks/trava_notinha.py`): registra toda tentativa em
   `dados/auditoria-mcp.jsonl` e barra produção sem liberação, antes de a ferramenta rodar.
4. **Servidor:** produção pelo MCP só com **`NFS_MCP_PRODUCAO=true` no `.env`** e
   `confirmo_producao` na chamada. Desligado por padrão; quem liga é você, no `.env`, que o
   agente não consegue editar. As ferramentas de escrita usam sempre o ambiente do `.env`.

> **⚠️ Mantenha `NFS_MCP_PRODUCAO` desligado** até a NT 009 entrar em produção (ver
> "Contexto fiscal" no [CLAUDE.md](CLAUDE.md)). O CLI não depende dessa variável: nele, a trava
> continua sendo o `--confirmo-producao`.

---

## 9. A pasta `dados/`: notas, banco de numeração e XMLs

Tudo o que é real e tem dado de cliente fica aqui, fora do git e num backup só.

```text
dados/
├── notas/                       ← os JSON das notas que você preenche (área sua)
│   └── 2026-11-10-rj-corretora.json
├── nfs.sqlite3                  ← controle de numeração e status (o "talão")
└── xml/                         ← gerado pelo sistema, não mexer
    └── 2026/
        └── 11/
            ├── DPS4107…0001-dps.xml                  ← DPS enviada
            ├── DPS4107…0001-nfse.xml                 ← NFS-e autorizada
            ├── DPS4107…0001-pedido_cancelamento.xml  ← pedido de cancelamento
            └── DPS4107…0001-cancelamento.xml         ← evento registrado
```

### Por que tem um SQLite no projeto

O `nfs.sqlite3` funciona como o **canhoto de um talão de notas**: cada DPS tem um número
sequencial, reservado antes do envio e nunca reutilizado, nem quando a nota é recusada. Esse
controle não pode ficar só na memória do programa nem num contador em arquivo de texto:

- **Reserva atômica:** duas emissões ao mesmo tempo nunca pegam o mesmo número.
- **Resiste a queda:** se o programa cair no meio da gravação, o número não se repete.
- **Status de cada envio:** é assim que o `reconciliar` sabe o que conferir e o que baixar.
- **Sem servidor:** é um arquivo só, e o SQLite já vem com o Python.

A numeração é separada por ambiente: homologação e produção contam cada uma a sua.

### A vida de uma DPS

```mermaid
stateDiagram-v2
    [*] --> reservada: número reservado
    reservada --> nao_enviada: falhou antes do envio
    reservada --> autorizada: Sefin gerou a NFS-e
    reservada --> rejeitada: Sefin recusou
    reservada --> indeterminada: sem resposta
    indeterminada --> autorizada: reconciliar achou a nota
    indeterminada --> descartada: descartar
    autorizada --> cancelada: cancelar
```

| Status | Significa | O número volta? |
|---|---|:---:|
| `reservada` | número separado; se ficar assim, o programa caiu no meio (o `reconciliar` confere) | não |
| `nao_enviada` | falhou antes de sair daqui (montagem, assinatura, disco) | não |
| `autorizada` | a Sefin gerou a NFS-e | não |
| `rejeitada` | a Sefin recusou; corrija e emita de novo | não |
| `indeterminada` | enviada sem resposta; rode `notinha reconciliar` | não |
| `descartada` | sem resposta, e a Sefin confirmou que não gerou a nota | não |
| `cancelada` | autorizada e depois cancelada | não |

Para olhar o banco (só leitura):

```bash
sqlite3 -header -column dados/nfs.sqlite3 \
  "SELECT ambiente, serie, numero, status, chave_acesso FROM dps ORDER BY ambiente, numero"
```

### O que nunca fazer com `dados/`

> **❌ Não apague o banco.** A numeração volta para 1 e colide com os números que a Sefin já
> recebeu. Você também perde o rastro dos envios que ficaram sem resposta.
>
> **❌ Não edite o banco à mão** nem renomeie os XMLs: o status e os caminhos guardados
> deixam de bater. A exceção é `dados/notas/`: ali os arquivos são seus, crie e edite à
> vontade.
>
> **❌ Não coloque no git.** Já está no `.gitignore`: as notas e os XMLs têm dados de
> clientes.

### Backup

Os XMLs são registro fiscal: guarde pelo prazo legal (confirme o prazo com o contador). Faça
o backup da pasta `dados/` inteira (notas, banco e XMLs), com nenhum comando `notinha` rodando:

```bash
tar czf ~/Backups/notinha-dados-$(date +%F).tar.gz dados
```

---

## 10. Desenvolvimento

```bash
uv run pytest                                  # testes (sem rede)
uv run ruff check . && uv run ruff format .    # lint e formatação
uv run mypy src                                # tipagem estrita
```

As regras do projeto (o que nunca fazer, contexto fiscal, arquitetura e pendências) estão
no [CLAUDE.md](CLAUDE.md). Leia antes de mexer no código.
