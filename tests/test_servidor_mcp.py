"""Servidor MCP, travas de produção, hook e coerência com as permissões e o agente. Sem rede."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from notinha import servidor_mcp as srv
from notinha.acervo import Acervo
from notinha.erros import EmissaoIndeterminada
from notinha.modelos import Nota, RespostaEmissao, Servico, Tomador
from notinha.registro import Registro

from .conftest import CNPJ_TESTE

RAIZ = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "nfse-emissor-web.xml"
CHAVE = "41072072211222333000181000000000000326110821890275"
SENHA = "senha-do-certificado-nao-pode-vazar"
FISCAIS = {"emitir_nota", "cancelar_nota", "descartar_dps"}


def _ferramentas() -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(srv.servidor.list_tools())}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # sem .env
    for nome in ("AMBIENTE", "PERCENTUAL_SIMPLES", "SERIE_DPS", "MCP_PRODUCAO"):
        monkeypatch.delenv(f"NFS_{nome}", raising=False)
    monkeypatch.setenv("NFS_CERT_PATH", str(tmp_path / "nao-usado.pfx"))
    monkeypatch.setenv("NFS_CERT_SENHA", SENHA)
    monkeypatch.setenv("NFS_CNPJ", CNPJ_TESTE)
    monkeypatch.setenv("NFS_MUNICIPIO_IBGE", "4107207")
    monkeypatch.setenv("NFS_DADOS_DIR", str(tmp_path / "dados"))
    return monkeypatch


class _EmissorFalso:
    def __init__(self, erro: Exception | None = None) -> None:
        self.erro = erro
        self.emitidas: list[Nota] = []

    def emitir(self, nota: Nota) -> RespostaEmissao:
        if self.erro:
            raise self.erro
        self.emitidas.append(nota)
        return RespostaEmissao(id_dps="DPS1", numero_dps=1, chave_acesso=CHAVE, xml_nfse="<x/>")


@pytest.fixture
def emissor(env: pytest.MonkeyPatch) -> _EmissorFalso:
    falso = _EmissorFalso()
    env.setattr(srv, "_emissor", lambda cfg: falso)
    return falso


def _nota() -> Nota:
    return Nota(
        competencia=date(2026, 11, 23),
        valor=Decimal("1500.00"),
        servico=Servico(codigo_tributacao_nacional="170601", descricao="Campanha publicitária"),
        tomador=Tomador(documento="11.444.777/0001-61", nome="CLIENTE EXEMPLO LTDA"),
    )


# --- Registro das ferramentas e coerência com permissões e agente --------------------------


def test_ferramentas_e_marcacoes() -> None:
    ferramentas = _ferramentas()
    assert len(ferramentas) == 12
    destrutivas = {n for n, t in ferramentas.items() if t.annotations.destructive_hint}
    assert destrutivas == FISCAIS


def test_permissoes_pedem_aprovacao_so_nas_fiscais() -> None:
    config = json.loads((RAIZ / ".claude" / "settings.json").read_text(encoding="utf-8"))
    perm = config["permissions"]
    nomes = {f"mcp__notinha__{n}" for n in _ferramentas()}
    assert set(perm["ask"]) == {f"mcp__notinha__{n}" for n in FISCAIS}
    assert set(perm["allow"]) | set(perm["ask"]) == nomes  # nenhuma ferramenta esquecida
    assert not set(perm["allow"]) & set(perm["ask"])
    matcher = config["hooks"]["PreToolUse"][0]["matcher"]
    assert all(f in matcher for f in FISCAIS)


def test_agente_tem_todas_as_ferramentas_e_so_elas() -> None:
    texto = (RAIZ / ".claude" / "agents" / "notinha.md").read_text(encoding="utf-8")
    linha = next(li for li in texto.splitlines() if li.startswith("tools:"))
    ferramentas = {t.strip() for t in linha.removeprefix("tools:").split(",")}
    assert ferramentas == {f"mcp__notinha__{n}" for n in _ferramentas()}


def test_servidor_registrado_no_projeto() -> None:
    mcp = json.loads((RAIZ / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["notinha"]["args"] == ["run", "notinha-mcp"]


# --- Trava de produção no servidor ---------------------------------------------------------


def test_producao_bloqueada_sem_liberacao(env: pytest.MonkeyPatch, emissor: _EmissorFalso) -> None:
    env.setenv("NFS_AMBIENTE", "producao")
    srv.salvar_rascunho("nota", _nota())
    with pytest.raises(ToolError, match="NFS_MCP_PRODUCAO"):
        srv.emitir_nota("nota.json", confirmo_producao=True)
    with pytest.raises(ToolError, match="NFS_MCP_PRODUCAO"):
        srv.cancelar_nota(CHAVE, "erro-emissao", "Valor informado errado", confirmo_producao=True)
    assert emissor.emitidas == []


def test_producao_liberada_ainda_exige_confirmacao(
    env: pytest.MonkeyPatch, emissor: _EmissorFalso
) -> None:
    env.setenv("NFS_AMBIENTE", "producao")
    env.setenv("NFS_MCP_PRODUCAO", "true")
    srv.salvar_rascunho("nota", _nota())
    with pytest.raises(ToolError, match="confirmo_producao"):
        srv.emitir_nota("nota.json")
    assert emissor.emitidas == []
    r = srv.emitir_nota("nota.json", confirmo_producao=True)
    assert r["chave"] == CHAVE and r["ambiente"] == "producao"
    assert len(emissor.emitidas) == 1


def test_homologacao_nao_pede_confirmacao(emissor: _EmissorFalso) -> None:
    srv.salvar_rascunho("nota", _nota())
    assert srv.emitir_nota("nota.json")["ambiente"] == "homologacao"


def test_envio_sem_resposta_manda_reconciliar(env: pytest.MonkeyPatch) -> None:
    env.setattr(srv, "_emissor", lambda cfg: _EmissorFalso(EmissaoIndeterminada("DPS1", "timeout")))
    srv.salvar_rascunho("nota", _nota())
    with pytest.raises(ToolError, match="NÃO emita de novo. Rode reconciliar"):
        srv.emitir_nota("nota.json")


def test_erro_de_config_nao_mostra_a_senha(env: pytest.MonkeyPatch) -> None:
    env.delenv("NFS_CNPJ")
    with pytest.raises(ToolError) as exc:
        srv.listar_notas()
    assert "NFS_CNPJ" in str(exc.value) and SENHA[:8] not in str(exc.value)


# --- Rascunhos ------------------------------------------------------------------------------


def test_rascunhos(env: pytest.MonkeyPatch) -> None:
    srv.salvar_rascunho("cliente", _nota())
    (r,) = srv.listar_rascunhos()
    assert r["arquivo"] == "cliente.json" and r["valor"] == "1500.00"
    with pytest.raises(ToolError, match="já existe"):
        srv.salvar_rascunho("cliente", _nota())
    srv.salvar_rascunho("cliente", _nota(), sobrescrever=True)


@pytest.mark.parametrize("nome", ["../fora.json", "sub/nota.json", ".env", ""])
def test_rascunho_so_dentro_de_dados_notas(env: pytest.MonkeyPatch, nome: str) -> None:
    with pytest.raises(ToolError, match="só o nome do arquivo"):
        srv.salvar_rascunho(nome, _nota())


# --- Leitura do acervo ----------------------------------------------------------------------


def test_listar_detalhar_e_danfse(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    registro = Registro(tmp_path / "dados")
    Acervo(registro, CNPJ_TESTE).guardar(FIXTURE.read_bytes())
    r = srv.listar_notas(ambiente="producao")
    assert r["total_autorizadas"] == "5000.00"
    assert r["notas"][0]["tomador"] == "CLIENTE EXEMPLO LTDA"
    assert srv.detalhar_nota(CHAVE)["chave"] == CHAVE

    registro.marcar_situacao(CHAVE, "cancelada")
    env.setenv("NFS_AMBIENTE", "producao")
    pdf = srv.gerar_danfse(CHAVE)
    assert pdf["situacao"] == "cancelada" and Path(pdf["pdf"]).read_bytes().startswith(b"%PDF")


def test_nota_fora_do_acervo(env: pytest.MonkeyPatch) -> None:
    with pytest.raises(ToolError, match="sincronizar"):
        srv.gerar_danfse(CHAVE)


# --- Hook PreToolUse ------------------------------------------------------------------------


def _hook(tmp_path: Path, entrada: str, **env_extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "CLAUDE_PROJECT_DIR": str(tmp_path),
        "NFS_CERT_PATH": str(tmp_path / "x.pfx"),
        "NFS_CERT_SENHA": SENHA,
        "NFS_CNPJ": CNPJ_TESTE,
        "NFS_MUNICIPIO_IBGE": "4107207",
        "NFS_DADOS_DIR": str(tmp_path / "dados"),
        **env_extra,
    }
    return subprocess.run(
        [sys.executable, str(RAIZ / ".claude" / "hooks" / "trava_notinha.py")],
        input=entrada,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _evento(confirmo: bool) -> str:
    return json.dumps(
        {
            "tool_name": "mcp__notinha__emitir_nota",
            "tool_input": {"arquivo": "nota.json", "confirmo_producao": confirmo},
        }
    )


def test_hook_bloqueia_producao_sem_liberacao(tmp_path: Path) -> None:
    r = _hook(tmp_path, _evento(True))
    assert r.returncode == 2 and "NFS_MCP_PRODUCAO" in r.stderr
    auditoria = (tmp_path / "dados" / "auditoria-mcp.jsonl").read_text(encoding="utf-8")
    assert '"decisao": "bloqueado: produção não liberada"' in auditoria
    assert SENHA not in auditoria and SENHA not in r.stderr


def test_hook_deixa_seguir_para_aprovacao(tmp_path: Path) -> None:
    assert _hook(tmp_path, _evento(False)).returncode == 0  # homologação/sem produção
    assert _hook(tmp_path, _evento(True), NFS_MCP_PRODUCAO="true").returncode == 0
    linhas = (tmp_path / "dados" / "auditoria-mcp.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(linhas) == 2


def test_hook_com_entrada_invalida_bloqueia(tmp_path: Path) -> None:
    assert _hook(tmp_path, "isto não é json").returncode == 2
