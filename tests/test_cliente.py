"""Cliente contra uma sessão falsa: garante a semântica de erro, sem rede."""

from __future__ import annotations

from typing import Any

import pytest
import requests

from notinha.cliente import ClienteSefin
from notinha.erros import EmissaoIndeterminada, ErroComunicacao, EventoIndeterminado, RejeicaoSefin
from notinha.transporte import gzip_b64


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
    def __init__(self, resp: _Resp | Exception) -> None:
        self.resp = resp
        self.chamadas = 0

    def post(self, *a: Any, **k: Any) -> _Resp:
        self.chamadas += 1
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def _cliente(resp: _Resp | Exception) -> tuple[ClienteSefin, _Sessao]:
    s = _Sessao(resp)
    return ClienteSefin(s, "https://x"), s  # type: ignore[arg-type]


def test_sucesso() -> None:
    xml = gzip_b64(b"<NFSe/>")
    c, _ = _cliente(_Resp(201, {"chaveAcesso": "K" * 50, "nfseXmlGZipB64": xml}))
    r = c.emitir("DPS1", b"<DPS/>")
    assert r.chave_acesso == "K" * 50
    assert r.xml_nfse == "<NFSe/>"


def test_rejeicao() -> None:
    corpo = {"erros": [{"Codigo": "E0001", "Descricao": "teste"}]}
    c, _ = _cliente(_Resp(400, corpo))
    with pytest.raises(RejeicaoSefin) as e:
        c.emitir("DPS1", b"<DPS/>")
    assert e.value.mensagens[0].codigo == "E0001"


@pytest.mark.parametrize(
    "resp", [requests.Timeout("lento"), requests.ConnectionError("caiu"), _Resp(503, "x")]
)
def test_indeterminada_sem_retry(resp: Any) -> None:
    c, s = _cliente(resp)
    with pytest.raises(EmissaoIndeterminada) as e:
        c.emitir("DPS1", b"<DPS/>")
    assert e.value.id_dps == "DPS1"
    assert s.chamadas == 1  # POST nunca é repetido automaticamente


class _SessaoEventos:
    def __init__(self, resp: _Resp | Exception) -> None:
        self.resp = resp
        self.chamadas: list[tuple[str, str]] = []

    def _responder(self, metodo: str, url: str) -> _Resp:
        self.chamadas.append((metodo, url))
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp

    def post(self, url: str, **k: Any) -> _Resp:
        return self._responder("POST", url)

    def request(self, metodo: str, url: str, **k: Any) -> _Resp:
        return self._responder(metodo, url)


def _cliente_eventos(resp: _Resp | Exception) -> tuple[ClienteSefin, _SessaoEventos]:
    s = _SessaoEventos(resp)
    return ClienteSefin(s, "https://x"), s  # type: ignore[arg-type]


def test_evento_registrado() -> None:
    c, s = _cliente_eventos(_Resp(201, {"eventoXmlGZipB64": gzip_b64(b"<evento/>")}))
    assert c.registrar_evento("CH", b"<pedRegEvento/>").xml_evento == "<evento/>"
    assert s.chamadas == [("POST", "https://x/nfse/CH/eventos")]


def test_evento_rejeitado() -> None:
    c, _ = _cliente_eventos(_Resp(400, {"erros": [{"codigo": "E1234", "descricao": "prazo"}]}))
    with pytest.raises(RejeicaoSefin) as e:
        c.registrar_evento("CH", b"<pedRegEvento/>")
    assert e.value.mensagens[0].codigo == "E1234"


@pytest.mark.parametrize("resp", [requests.Timeout("lento"), _Resp(502, "x")])
def test_evento_indeterminado_sem_retry(resp: Any) -> None:
    c, s = _cliente_eventos(resp)
    with pytest.raises(EventoIndeterminado):
        c.registrar_evento("CH", b"<pedRegEvento/>")
    assert len(s.chamadas) == 1


def test_consultar_evento() -> None:
    c, s = _cliente_eventos(_Resp(200, {"eventoXmlGZipB64": gzip_b64(b"<evento/>")}))
    ret = c.consultar_evento("CH", "101101")
    assert ret is not None and ret.xml_evento == "<evento/>"
    assert s.chamadas == [("GET", "https://x/nfse/CH/eventos/101101/1")]


def test_consultar_evento_inexistente() -> None:
    c, _ = _cliente_eventos(_Resp(404, {}))
    assert c.consultar_evento("CH", "101101") is None


def test_consultar_evento_200_sem_xml_nao_vira_existente() -> None:
    c, _ = _cliente_eventos(_Resp(200, {"algo": 1}))
    with pytest.raises(ErroComunicacao):
        c.consultar_evento("CH", "101101")
