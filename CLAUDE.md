# CLAUDE.md

**notinha**: emissor de NFS-e Nacional para a Ltda do Luiz (ME/EPP optante do Simples Nacional), via API da
Sefin Nacional. Uso interno: emitir as notas da própria empresa, não é produto.

## Contexto fiscal (não mudar sem falar com o Luiz e o contador)

- ME/EPP do Simples é obrigada ao padrão nacional desde 01/11/2026 (Res. CGSN 191/2026).
- Leiaute **1.01** (`versao="1.01"`). Bindings da `nfelib==3.2.0` (fixada de propósito: é a
  que traz o pacote de produção; ver abaixo).
- **Produção e homologação estão em leiautes diferentes** (apurado em 23/11/2026, conferido de
  novo em 02/12/2026). Os pacotes se chamam "v1.01", então `versao` não distingue:
  - Produção: NT 004 + domínio de `tpRetPisCofins` da NT 007, XSD
    `NFSe-ESQUEMAS_XSD-v1.01-20260209`. Em 02/12/2026 a coluna Produção da página de
    atualizações ainda tinha "—" em todas as linhas da NT 009.
  - Produção restrita: NT 009 release 1 desde 20/10/2026 (XSD
    `NFSe-ESQUEMAS_XSD-PRODREST-v1.01-20261020`) e **release 2 desde 25/11/2026**
    (`esquemas-xsd-producao-restrita-20261124.zip`: "reorganização das informações do
    destinatário na estrutura da DPS", `verCalcIBSCBS`, campos novos de comércio exterior).
    Segundo a nfelib, na release 2 o `indDest` sai do grupo IBSCBS e fica obrigatório na raiz da
    `infDPS`, logo depois de `toma`.
  - A `nfelib==3.3.0` segue a **release 1** (tem `vAjusteBC`, sem `vDedRed`/`gReeRepRes`;
    bindings gerados em 03/11/2026), que hoje não é o leiaute de nenhum dos dois ambientes.
    Uma NFS-e real de produção emitida pelo Emissor Web em 09/11/2026 não valida no XSD dela:
    não tem `finNFSe` e põe `cNBS` depois de `xDescServ`. O `dps.py` não preenche `indDest`,
    então a DPS provavelmente leva `E1235` também na homologação (não conferido no XSD).
  - `nfelib` 3.3.1 (01/12/2026) trouxe o pacote da release 2 e a 3.3.2 (02/12/2026) desfez: os
    bindings de NFS-e da 3.3.2 são os mesmos da 3.3.0, então atualizar não muda nada. A release
    2 ficou no branch `nfse-nt009-r2` do akretion/nfelib (pré-release para homologação) e deve
    voltar numa versão estável em 07/12/2026. Regra nova da nfelib: versão estável só leva pacote
    que já está em produção ou é aditivo (`CHANGELOG_SCHEMAS.md`, campos `production_live_from`
    e `additive`).
  - **Não confirmado**: o changelog da nfelib diz que a produção aceita a release 1 desde
    01/12/2026 e que o cronograma do ADN põe as releases 1 a 3 em produção em 07/12/2026.
    Nenhuma página oficial lida em 02/12/2026 diz isso, e contradiz a NFS-e de 09/11. Não serve
    como liberação.
  - **Desde 07/12/2026 o sistema mira o leiaute de PRODUÇÃO** (decisão do Luiz, para não depender
    da prefeitura liberar a homologação). Em 07/12 a coluna Produção ainda tinha "—" em todas as
    linhas da NT 009, e a página "Documentação Atual" aponta `esquemas-xsd-v1.01-20260209.zip`.
    A `nfelib==3.2.0` traz esse pacote (difere do zip oficial só no pattern de `TSSerieDPS`, em
    que o oficial tem `^...$` e recusaria até as notas reais). As NFS-e reais de produção de
    outubro e novembro validam nesse XSD. O `dps.py` não manda `finNFSe` na raiz (nesse pacote
    ele só existe dentro do grupo IBSCBS).
  - Limites dessa escolha: tomador com CNPJ alfanumérico não passa no XSD de produção (só
    `[0-9]{14}`), então essa nota sai pelo Emissor Web. A DPS também não serve para a
    homologação, que está na release 2 da NT 009.
  - **Primeira emissão real em produção pelo sistema: 07/12/2026**, NFS-e nº 4 (DPS série 1 nº 2),
    `cStat` 100, com esse leiaute. A DPS não manda IM, telefone e e-mail do prestador (a Sefin
    aceitou assim, e o DANFSe sai com "Inscrição Municipal: -"). A nº 4 saiu também sem o grupo
    `tribFed/piscofins`, e o DANFSe ficou sem "0 - PIS/COFINS/CSLL Não Retidos"; desde então o
    `dps.py` manda esse grupo como o Emissor Web (`CST=00`, `tpRetPisCofins=0`).
  - Quando a NT 009 aparecer na coluna Produção de
    https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/atualizacoes-e-implantacoes:
    atualizar a `nfelib` para a versão com o pacote que entrar, voltar com o `finNFSe` na raiz,
    pôr o `indDest` na raiz se a release 2 for junto, e rodar os testes.
- Regime no XML: `opSimpNac=3`, `regApTribSN=1` (configurável), `regEspTrib=0`.
  Com essa combinação é PROIBIDO informar dedução/redução e benefício municipal.
- `pAliq` só vai no XML se o município de incidência NÃO estiver no Sistema Nacional
  (senão a Sefin usa a parametrização municipal).
- `pTotTribSN` (percentual aproximado do Simples) vem da config; vazio → `indTotTrib=0`.
- Valores tributários, códigos de serviço e regime são decisão do contador. Na dúvida,
  deixar `TODO` e perguntar, nunca chutar.
- Fonte da verdade: documentação técnica em https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica
  (Anexo I = leiaute + regras de negócio com os códigos E0xxx). Legislação muda: pesquisar a
  regra vigente antes de afirmar algo.

## Regras invioláveis

1. **Nunca emitir nem cancelar em produção sem o Luiz pedir explicitamente.** Testes e
   desenvolvimento só em `NFS_AMBIENTE=homologacao`. A CLI exige `--confirmo-producao` em
   produção (`emitir` e `cancelar`); não contornar. Pelo MCP/agente, produção exige também
   `NFS_MCP_PRODUCAO=true` no `.env` (só o Luiz liga), passa pelo hook
   `.claude/hooks/trava_notinha.py` e pela aprovação do Claude Code (`ask` em
   `.claude/settings.json`). Não afrouxar nenhuma dessas travas sem o Luiz pedir.
2. **Certificado A1 e senha nunca no repositório**, em log, em mensagem de erro ou em fixture.
   `.pfx`, `.p12`, `.pem` e `.env` estão no `.gitignore`.
3. **A chave privada não fica em disco.** `transporte.py` grava só um PEM cifrado com senha
   descartável e apaga na hora. Não trocar por arquivo em texto puro (era o problema da brans-nfe).
4. **`POST /nfse` nunca é repetido automaticamente.** Timeout, queda de conexão ou 5xx viram
   `EmissaoIndeterminada`; a recuperação é consultar `GET/HEAD /dps/{id}`. Sessão HTTP tem
   `max_retries=0`. Se a Sefin confirmar que a DPS não virou nota, `notinha descartar` marca
   `descartada` (manual, com espera mínima) e a nota sai de novo com número novo. Falha
   ANTES do POST vira `nao_enviada`, que não precisa de conferência.
5. **Número da DPS: sequencial, reservado antes do envio, nunca reutilizado** (`registro.py`).
   A sequência é por série e conta os dois ambientes, porque o Id da DPS não tem o ambiente.
6. Toda emissão passa por `servico.Emissor`. Não chamar `ClienteSefin.emitir` direto.
7. Guardar sempre o XML da DPS enviada e da NFS-e autorizada (`dados/xml/AAAA/MM/`). O
   caminho fica nas colunas `xml_dps`/`xml_nfse`; autorizada sem XML é baixada pelo
   `notinha reconciliar`.

## Arquitetura (`src/notinha/`)

| Módulo | Papel |
|---|---|
| `config.py` | Configuração via `.env` (prefixo `NFS_`), URLs da Sefin por ambiente |
| `certificado.py` | Carrega o .pfx em memória, extrai CNPJ (subject ou SAN ICP-Brasil) |
| `assinatura.py` | XMLDSig enveloped, C14N, RSA-SHA1 (padrão do manual) — origem brans-nfe |
| `transporte.py` | Sessão `requests` com mTLS, gzip+base64 |
| `modelos.py` | Modelos de entrada do projeto (`Nota`, `Tomador`, `Servico`) — não são o leiaute |
| `validacao.py` | CPF e CNPJ (inclusive alfanumérico, IN RFB 2.229/2024) |
| `dps.py` | Traduz `Nota` → DPS 1.01 (nfelib). Toda regra de preenchimento fica aqui |
| `evento.py` | Pedido de registro de evento (`pedRegEvento`); hoje só cancelamento (e101101) |
| `cliente.py` | Só HTTP: Sefin (emitir, DPS, NFS-e, eventos) e ADN (parâmetros municipais, distribuição de DF-e) |
| `acervo.py` | Acervo de notas: grava NFS-e e eventos vindos da emissão, do ADN (`sincronizar`) ou de XMLs (`importar`) |
| `registro.py` | SQLite: numeração e status das DPS (`dps`), acervo de notas (`nfse`), último NSU (`distribuicao`); grava os XMLs |
| `servico.py` | Orquestra emissão, idempotência e reconciliação |
| `danfse.py` | DANFSe (PDF) pela NT 008 v1.02, só a partir do XML autorizado (reportlab) |
| `servidor_mcp.py` | Servidor MCP (`notinha-mcp`): as funções do CLI como ferramentas para o agente `.claude/agents/notinha.md`, com a trava de produção |
| `cli.py` | `uv run notinha certificado|previa|emitir|consultar|reconciliar|descartar|cancelar|municipio|danfse|sincronizar|importar|listar` |

## Comandos

```bash
uv sync                     # instala dependências
uv run pytest               # testes (sem rede; mTLS testado contra servidor local)
uv run ruff check . && uv run ruff format .
uv run mypy src
uv run notinha certificado      # confere o certificado configurado
uv run notinha previa exemplos/nota-exemplo.json   # monta e assina sem enviar
```

Antes de concluir qualquer mudança: `pytest`, `ruff check` e `mypy src` passando.
Mudou `dps.py`? O teste que valida contra o XSD 1.01 tem que continuar passando.

## Pendências (ordem sugerida)

1. Primeira emissão em homologação. Feito em 23/11/2026: URL de homologação, mTLS e leitura
   de rejeição funcionaram; a DPS nº 1 foi recusada com `E0039`. Causa confirmada com
   `notinha municipio`: Dois Vizinhos tem `aderenteEmissorNacional` = 0 na produção restrita e 1
   em produção. **Homologação bloqueada até a prefeitura ativar o emissor nacional na produção
   restrita** (Painel Municipal). Falta: uma emissão aceita, para ver a resposta de sucesso;
   salvar respostas reais (sem dados sensíveis) em `tests/fixtures/`. Testar com `cNBS`.
   Desde 25/11/2026 a produção restrita está na release 2 da NT 009: quando a prefeitura
   liberar, a emissão aceita provavelmente vai exigir a nfelib da release 2 e o `indDest` no
   `dps.py` (ver "Contexto fiscal").
   Produção: desde 07/12/2026 o `dps.py` segue o leiaute de produção e a primeira nota real
   saiu nesse dia (ver "Contexto fiscal"). Falta guardar uma resposta de sucesso da Sefin (sem
   dados sensíveis) em `tests/fixtures/`.
2. Parâmetros municipais: `notinha municipio` consulta convênio e alíquota no ADN
   (`/parametrizacao`). Convênio conferido com o certificado real nos dois ambientes em
   23/11/2026. Falta: conferir a consulta de alíquota e guardar respostas em `tests/fixtures/`.
3. Cancelamento: `notinha cancelar` (e101101) feito, testado só sem rede: confere na Sefin antes
   de enviar (rodar de novo é seguro). A confirmar com resposta real: nome do campo do XML
   do evento (`cliente._xml_do_corpo`) e o GET `/nfse/{chave}/eventos/101101/1`. Falta a
   substituição (grupo `subst` + e105102).
4. DANFSe: `notinha danfse` feito pela NT 008 v1.02 e conferido em 23/11/2026 contra o PDF que o
   Emissor Web gerou para a mesma nota: texto idêntico. Onde portal e NT divergem, segue o
   portal (lista no docstring de `danfse.py`). Faltam: tabela IBGE completa de municípios
   (hoje só os nomes que o próprio XML traz) e gerar o PDF automaticamente no `emitir`.
5. Grupo IBS/CBS quando passar a ser exigido do Simples (acompanhar notas técnicas).
5b. Acervo: `notinha sincronizar` usa a distribuição do ADN (`/contribuintes/DFe/{NSU}?lote=true&
   cnpjConsulta=`), testada só sem rede. Formato da resposta (StatusProcessamento, LoteDFe,
   NSU, ArquivoXml) vem de projetos abertos: confirmar na primeira sincronização real e
   guardar uma resposta (sem dados sensíveis) em `tests/fixtures/`. Também a confirmar: se
   o NSU pedido volta no lote (o código tolera os dois jeitos).
6. Alerta de vencimento do certificado (30 dias).

## Estilo

- Português nos nomes de domínio (nota, tomador, prestador), como no leiaute.
- Tipagem estrita (mypy strict). Valores monetários sempre `Decimal`, nunca `float`.
- Erros de domínio em `erros.py`; não deixar exceção de `requests` vazar para fora do `cliente`.
