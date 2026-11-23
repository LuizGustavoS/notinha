"""Config lida do ambiente (como vem do .env: tudo texto) e mensagens de erro da CLI."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from notinha.cli import main
from notinha.config import Config

from .conftest import CNPJ_TESTE

SENHA = "senha-que-nao-pode-aparecer"


@pytest.fixture
def ambiente(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    """Variáveis mínimas, sem .env (cwd vazio) e sem NFS_* herdado do terminal."""
    monkeypatch.chdir(tmp_path)
    for nome in ("REGIME_APURACAO_SN", "PERCENTUAL_SIMPLES", "AMBIENTE", "SERIE_DPS"):
        monkeypatch.delenv(f"NFS_{nome}", raising=False)
    monkeypatch.setenv("NFS_CERT_PATH", str(tmp_path / "nao-existe.pfx"))
    monkeypatch.setenv("NFS_CERT_SENHA", SENHA)
    monkeypatch.setenv("NFS_CNPJ", CNPJ_TESTE)
    monkeypatch.setenv("NFS_MUNICIPIO_IBGE", "4107207")
    return monkeypatch


@pytest.mark.parametrize("valor", ["1", "2", "3"])
def test_regime_vindo_do_env(ambiente: pytest.MonkeyPatch, valor: str) -> None:
    ambiente.setenv("NFS_REGIME_APURACAO_SN", valor)
    assert Config().regime_apuracao_sn == int(valor)  # type: ignore[call-arg]


@pytest.mark.parametrize("valor", ["0", "4", "x"])
def test_regime_invalido(ambiente: pytest.MonkeyPatch, valor: str) -> None:
    ambiente.setenv("NFS_REGIME_APURACAO_SN", valor)
    with pytest.raises(ValidationError):
        Config()  # type: ignore[call-arg]


def test_percentual_vazio_vira_none(ambiente: pytest.MonkeyPatch) -> None:
    ambiente.setenv("NFS_PERCENTUAL_SIMPLES", "")
    assert Config().percentual_simples is None  # type: ignore[call-arg]


def test_erro_de_config_nao_mostra_a_senha(
    ambiente: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ambiente.delenv("NFS_CNPJ")  # campo obrigatório faltando: o pydantic mostraria o input
    assert main(["certificado"]) == 1
    erro = capsys.readouterr().err
    assert "NFS_CNPJ" in erro
    assert SENHA[:6] not in erro


def test_url_adn_por_ambiente(ambiente: pytest.MonkeyPatch) -> None:
    ambiente.delenv("NFS_ADN_URL", raising=False)
    assert Config().url_adn == "https://adn.producaorestrita.nfse.gov.br"  # type: ignore[call-arg]
    ambiente.setenv("NFS_AMBIENTE", "producao")
    assert Config().url_adn == "https://adn.nfse.gov.br"  # type: ignore[call-arg]
    ambiente.setenv("NFS_ADN_URL", "https://outro")
    assert Config().url_adn == "https://outro"  # type: ignore[call-arg]
