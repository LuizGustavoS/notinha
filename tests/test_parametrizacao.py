"""API de Parâmetros Municipais contra uma sessão falsa, sem rede.

Os corpos seguem o formato conferido no serviço real (produção restrita, 30/09/2026).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import requests

from notinha.cli import formatar_convenio
from notinha.cliente import ClienteParametrizacao, Convenio, codigo_servico_completo
from notinha.config import ADN_URLS
from notinha.erros import ErroComunicacao, ValidacaoError

CONVENIO_ATIVO = {
    "parametrosConvenio": {
        "aderenteAmbienteNacional": 1,
        "aderenteEmissorNacional": 1,
        "situacaoEmissaoPadraoContribuintesRFB": 1,
        "aderenteMAN": 0,
        "permiteAproveitametoDeCreditos": True,
    },
    "mensagem": "Parâmetros do convênio recuperados com sucesso.",
}


class _Resp:
    def __init__(self, status: int, corpo: Any = None) -> None:
        self.status_code = status
        self._corpo = corpo
        self.text = str(corpo)

    def json(self) -> Any:
        if self._corpo is None:
            raise ValueError
        return self._corpo


class _Sessao:
    def __init__(self, *respostas: _Resp | Exception) -> None:
        self.respostas = list(respostas)
        self.urls: list[str] = []

    def get(self, url: str, **k: Any) -> _Resp:
        self.urls.append(url)
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _api(*respostas: _Resp | Exception) -> tuple[ClienteParametrizacao, _Sessao]:
    s = _Sessao(*respostas)
    return ClienteParametrizacao(s, ADN_URLS["homologacao"] + "/"), s  # type: ignore[arg-type]


def test_convenio_ativo() -> None:
    api, s = _api(_Resp(200, CONVENIO_ATIVO))
    c = api.convenio("4107207")
    assert s.urls == ["https://adn.producaorestrita.nfse.gov.br/parametrizacao/4107207/convenio"]
    assert c.ativo and c.aderente_emissor_nacional is True
    assert c.parametros["aderenteMAN"] == 0


def test_convenio_inativo_e_404_sem_erro() -> None:
    corpo = {"parametrosConvenio": None, "mensagem": "O convênio do município ainda não está ativo"}
    api, _ = _api(_Resp(404, corpo))
    c = api.convenio("3548807")
    assert not c.ativo and c.parametros == {}
    assert c.mensagem is not None and "não está ativo" in c.mensagem


def test_convenio_erro_vira_erro_comunicacao() -> None:
    api, _ = _api(_Resp(500, {"mensagem": "falhou"}))
    with pytest.raises(ErroComunicacao, match="falhou"):
        api.convenio("4107207")


def test_repete_uma_vez_se_o_handshake_falhar() -> None:
    api, s = _api(requests.ConnectionError("handshake"), _Resp(200, CONVENIO_ATIVO))
    assert api.convenio("4107207").ativo
    assert len(s.urls) == 2


def test_nao_repete_mais_de_uma_vez() -> None:
    api, s = _api(requests.ConnectionError("1"), requests.ConnectionError("2"))
    with pytest.raises(ErroComunicacao):
        api.convenio("4107207")
    assert len(s.urls) == 2


def test_timeout_de_leitura_nao_repete() -> None:
    api, s = _api(requests.ReadTimeout("lento"))
    with pytest.raises(ErroComunicacao):
        api.convenio("4107207")
    assert len(s.urls) == 1


def test_aliquota() -> None:
    corpo = {
        "aliquotas": {
            "17.06.01.000": [
                {"Incidencia": "SIM", "Aliq": 2.0, "DtIni": "2023-01-02T00:00:00", "DtFim": None}
            ]
        },
        "mensagem": "Alíquotas recuperadas com sucesso.",
    }
    api, s = _api(_Resp(200, corpo))
    aliquotas, _ = api.aliquotas("4107207", "170601", date(2026, 11, 9))
    assert s.urls[0].endswith("/parametrizacao/4107207/17.06.01.000/2026-11-09/aliquota")
    (a,) = aliquotas
    assert a.percentual == Decimal("2.0") and a.incidencia == "SIM" and a.fim is None


def test_aliquota_sem_dados() -> None:
    api, _ = _api(_Resp(404, {"aliquotas": None, "mensagem": "Nenhuma alíquota"}))
    assert api.aliquotas("4107207", "170601", date(2026, 11, 9)) == ([], "Nenhuma alíquota")


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [("170601", "17.06.01.000"), ("170601001", "17.06.01.001"), ("17.06.01.000", "17.06.01.000")],
)
def test_codigo_servico_completo(entrada: str, esperado: str) -> None:
    assert codigo_servico_completo(entrada) == esperado


@pytest.mark.parametrize("entrada", ["17060", "17.06.01", "abcdef"])
def test_codigo_servico_invalido(entrada: str) -> None:
    with pytest.raises(ValidacaoError):
        codigo_servico_completo(entrada)


def test_formatar_sem_emissor_nacional_aponta_e0039() -> None:
    params = {**CONVENIO_ATIVO["parametrosConvenio"], "aderenteEmissorNacional": 0}  # type: ignore[dict-item]
    texto = "\n".join(formatar_convenio("4107207", Convenio(True, params, None)))
    assert "Aderente aos emissores públicos nacionais: NÃO" in texto
    assert "E0039" in texto


def test_formatar_liberado_e_inativo() -> None:
    ativo = Convenio(True, CONVENIO_ATIVO["parametrosConvenio"], None)  # type: ignore[arg-type]
    assert "liberada" in formatar_convenio("4107207", ativo)[-1]
    inativo = Convenio(False, {}, "ainda não está ativo")
    assert "NÃO ativo" in formatar_convenio("4107207", inativo)[0]
