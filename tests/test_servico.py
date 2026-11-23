"""Emissor contra uma Sefin falsa: idempotência, status e guarda dos XMLs, sem rede."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from notinha import servico
from notinha.certificado import Certificado
from notinha.cliente import RetornoEmissao, RetornoEvento
from notinha.config import Config
from notinha.erros import (
    EmissaoIndeterminada,
    ErroComunicacao,
    EventoIndeterminado,
    OperacaoRecusada,
    RejeicaoSefin,
    ValidacaoError,
)
from notinha.modelos import Nota
from notinha.registro import Registro, Status
from notinha.servico import Emissor

from .conftest import CNPJ_TESTE

CHAVE = "K" * 50
TIMEOUT = EmissaoIndeterminada("?", "ReadTimeout")


def _responder(r: Any) -> Any:
    if isinstance(r, Exception):
        raise r
    return r


def _proximo(fila: list[Any]) -> Any:
    """Consome a fila; o último item vale para as chamadas seguintes."""
    return fila.pop(0) if len(fila) > 1 else fila[0]


class _SefinFalsa:
    """ClienteSefin falso. Cada item das filas é o valor devolvido ou a exceção levantada."""

    def __init__(
        self,
        emitir: Any = None,
        chaves: list[Any] | None = None,
        xmls: list[Any] | None = None,
    ) -> None:
        self.resposta_emitir = emitir
        self.chaves = chaves or [None]  # GET /dps/{id}
        self.xmls = xmls or ["<NFSe/>"]  # GET /nfse/{chave}
        self.posts = 0

    def emitir(self, id_dps: str, dps: bytes) -> RetornoEmissao:
        self.posts += 1
        return _responder(self.resposta_emitir)

    def chave_por_dps(self, id_dps: str) -> str | None:
        return _responder(_proximo(self.chaves))

    def consultar_nfse(self, chave: str) -> dict[str, Any]:
        xml = _responder(_proximo(self.xmls))
        return {"xml_nfse": xml} if xml else {}


def _ok(xml: str | None = "<NFSe/>") -> RetornoEmissao:
    return RetornoEmissao(chave_acesso=CHAVE, xml_nfse=xml, alertas=[], bruto={})


def _config(dados: Path, ambiente: str = "homologacao") -> Config:
    return Config(
        _env_file=None,
        ambiente=ambiente,
        cert_path=Path("nao-usado.pfx"),
        cert_senha="nao-usada",
        cnpj=CNPJ_TESTE,
        municipio_ibge="4107207",
        dados_dir=dados,
        percentual_simples=None,
    )


@pytest.fixture
def dados(tmp_path: Path) -> Path:
    return tmp_path / "dados"


def _emissor(dados: Path, cert: Certificado, sefin: _SefinFalsa, **cfg: Any) -> Emissor:
    return Emissor(_config(dados, **cfg), cert, sefin, Registro(dados))  # type: ignore[arg-type]


def _xmls(dados: Path, tipo: str) -> list[Path]:
    return sorted((dados / "xml").rglob(f"*-{tipo}.xml"))


def test_sucesso_guarda_os_dois_xmls(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em = _emissor(dados, certificado, _SefinFalsa(emitir=_ok()))
    r = em.emitir(nota)
    linha = em.registro.obter(r.id_dps)
    assert linha is not None and linha.status == Status.AUTORIZADA
    assert linha.chave_acesso == CHAVE
    assert len(_xmls(dados, "dps")) == len(_xmls(dados, "nfse")) == 1
    assert em.registro.autorizadas_sem_xml() == []


def test_sucesso_sem_xml_busca_na_sefin(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em = _emissor(dados, certificado, _SefinFalsa(emitir=_ok(xml=None), xmls=["<NFSe/>"]))
    r = em.emitir(nota)
    assert r.xml_nfse == "<NFSe/>"
    assert len(_xmls(dados, "nfse")) == 1


def test_sucesso_sem_xml_e_consulta_falha_nao_vira_erro(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    sefin = _SefinFalsa(emitir=_ok(xml=None), xmls=[ErroComunicacao("caiu", 503)])
    em = _emissor(dados, certificado, sefin)
    r = em.emitir(nota)  # não levanta: a nota existe
    assert r.chave_acesso == CHAVE and r.xml_nfse is None
    assert em.registro.autorizadas_sem_xml() == [(r.id_dps, CHAVE, "homologacao")]

    sefin.xmls = ["<NFSe/>"]
    (rec,) = em.reconciliar()
    assert rec.chave_acesso == CHAVE and rec.xml_nfse_salvo
    assert em.registro.autorizadas_sem_xml() == []


def test_rejeicao(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em = _emissor(dados, certificado, _SefinFalsa(emitir=RejeicaoSefin(400)))
    with pytest.raises(RejeicaoSefin):
        em.emitir(nota)
    assert em.registro.pendentes() == []


def test_indeterminada_recuperada(dados: Path, certificado: Certificado, nota: Nota) -> None:
    sefin = _SefinFalsa(emitir=TIMEOUT, chaves=[CHAVE])
    em = _emissor(dados, certificado, sefin)
    r = em.emitir(nota)
    assert r.chave_acesso == CHAVE and r.xml_nfse == "<NFSe/>"
    assert sefin.posts == 1  # POST nunca é repetido
    assert em.registro.pendentes() == []


def test_indeterminada_recuperada_sem_xml_nao_vira_erro(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    sefin = _SefinFalsa(emitir=TIMEOUT, chaves=[CHAVE], xmls=[ErroComunicacao("caiu")])
    em = _emissor(dados, certificado, sefin)
    r = em.emitir(nota)
    assert r.chave_acesso == CHAVE and r.xml_nfse is None
    linha = em.registro.obter(r.id_dps)
    assert linha is not None and linha.status == Status.AUTORIZADA


@pytest.mark.parametrize("consulta", [None, ErroComunicacao("caiu")])
def test_indeterminada_sem_resposta(
    dados: Path, certificado: Certificado, nota: Nota, consulta: Any
) -> None:
    sefin = _SefinFalsa(emitir=TIMEOUT, chaves=[consulta])
    em = _emissor(dados, certificado, sefin)
    with pytest.raises(EmissaoIndeterminada):
        em.emitir(nota)
    assert sefin.posts == 1
    ((id_dps, _),) = em.registro.pendentes()
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.INDETERMINADA


def test_falha_antes_do_post_vira_nao_enviada(
    dados: Path, certificado: Certificado, nota: Nota, monkeypatch: pytest.MonkeyPatch
) -> None:
    def quebra(*a: Any) -> bytes:
        raise RuntimeError("assinatura quebrou")

    monkeypatch.setattr(servico, "assinar", quebra)
    sefin = _SefinFalsa(emitir=_ok())
    em = _emissor(dados, certificado, sefin)
    with pytest.raises(RuntimeError):
        em.emitir(nota)
    assert sefin.posts == 0
    assert em.registro.pendentes() == []  # nada a conferir na Sefin
    assert em.registro.proximo_numero("homologacao", "1") == 2  # número não volta


def test_reconciliar_segue_apos_falha_de_comunicacao(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    sefin = _SefinFalsa(emitir=TIMEOUT, chaves=[None])
    em = _emissor(dados, certificado, sefin)
    for _ in range(3):
        with pytest.raises(EmissaoIndeterminada):
            em.emitir(nota)

    sefin.chaves = [ErroComunicacao("caiu"), CHAVE, None]
    r1, r2, r3 = em.reconciliar()
    assert r1.erro is not None and r1.chave_acesso is None
    assert r2.chave_acesso == CHAVE and r2.xml_nfse_salvo
    assert r3.erro is None and r3.chave_acesso is None
    assert [i for i, _ in em.registro.pendentes()] == [r1.id_dps, r3.id_dps]


def _indeterminada(dados: Path, cert: Certificado, nota: Nota) -> tuple[Emissor, _SefinFalsa, str]:
    sefin = _SefinFalsa(emitir=TIMEOUT, chaves=[None])
    em = _emissor(dados, cert, sefin)
    with pytest.raises(EmissaoIndeterminada):
        em.emitir(nota)
    return em, sefin, em.registro.pendentes()[0][0]


@pytest.fixture
def sem_espera(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(servico, "_ESPERA_PARA_DESCARTAR", timedelta(0))


def test_descartar_exige_espera(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em, _, id_dps = _indeterminada(dados, certificado, nota)
    with pytest.raises(OperacaoRecusada, match="Aguarde"):
        em.descartar(id_dps)


@pytest.mark.usefixtures("sem_espera")
def test_descartar(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em, sefin, id_dps = _indeterminada(dados, certificado, nota)
    assert em.descartar(id_dps) is None
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.DESCARTADA
    assert em.registro.pendentes() == []
    assert sefin.posts == 1  # descartar nunca reenvia
    with pytest.raises(OperacaoRecusada):
        em.descartar(id_dps)  # já descartada


@pytest.mark.usefixtures("sem_espera")
def test_descartar_quando_a_sefin_tem_a_nota(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    em, sefin, id_dps = _indeterminada(dados, certificado, nota)
    sefin.chaves = [CHAVE]
    assert em.descartar(id_dps) == CHAVE
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.AUTORIZADA


@pytest.mark.usefixtures("sem_espera")
def test_descartar_sem_resposta_nao_mexe(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em, sefin, id_dps = _indeterminada(dados, certificado, nota)
    sefin.chaves = [ErroComunicacao("caiu")]
    with pytest.raises(ErroComunicacao):
        em.descartar(id_dps)
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.INDETERMINADA


@pytest.mark.usefixtures("sem_espera")
def test_descartar_recusa_outro_ambiente(dados: Path, certificado: Certificado, nota: Nota) -> None:
    _, sefin, id_dps = _indeterminada(dados, certificado, nota)
    em_prod = _emissor(dados, certificado, sefin, ambiente="producao")
    with pytest.raises(OperacaoRecusada, match="homologacao"):
        em_prod.descartar(id_dps)


# --- Cancelamento --------------------------------------------------------------------------

CHAVE_OK = f"410720722{CNPJ_TESTE}000000000000126110531793423"
MOTIVO = servico.MotivoCancelamento.ERRO_EMISSAO
JUSTIFICATIVA = "Valor do serviço informado errado"


def _xml_cancelamento(chave: str = CHAVE_OK) -> str:
    return f"<evento><infEvento><chNFSe>{chave}</chNFSe><e101101/></infEvento></evento>"


class _SefinComEventos(_SefinFalsa):
    """Acrescenta os eventos: POST /nfse/{chave}/eventos e GET .../eventos/{tipo}/{nSeq}."""

    def __init__(
        self, *, post_evento: Any = None, get_evento: list[Any] | None = None, **kw: Any
    ) -> None:
        super().__init__(emitir=_ok_chave(), **kw)
        self.post_evento = post_evento or RetornoEvento(_xml_cancelamento(), {})
        self.get_evento = get_evento or [None]  # None = 404, o cancelamento não existe
        self.posts_evento = 0

    def registrar_evento(self, chave: str, pedido: bytes) -> RetornoEvento:
        self.posts_evento += 1
        return _responder(self.post_evento)

    def consultar_evento(self, chave: str, codigo: str, n_seq: int = 1) -> RetornoEvento | None:
        r = _responder(_proximo(self.get_evento))
        return RetornoEvento(r, {}) if isinstance(r, str) else r


def _ok_chave(chave: str = CHAVE_OK) -> RetornoEmissao:
    return RetornoEmissao(chave_acesso=chave, xml_nfse="<NFSe/>", alertas=[], bruto={})


def _emitida(dados: Path, cert: Certificado, nota: Nota, **kw: Any) -> tuple[Emissor, Any, str]:
    sefin = _SefinComEventos(**kw)
    em = _emissor(dados, cert, sefin)
    return em, sefin, em.emitir(nota).id_dps


def test_cancela_nota_emitida(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em, sefin, id_dps = _emitida(dados, certificado, nota)
    r = em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    assert not r.ja_estava_cancelada and r.identificador == id_dps
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.CANCELADA
    assert sefin.posts_evento == 1
    assert len(_xmls(dados, "pedido_cancelamento")) == len(_xmls(dados, "cancelamento")) == 1


def test_ja_cancelada_na_sefin_nao_reenvia(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    em, sefin, id_dps = _emitida(dados, certificado, nota, get_evento=[_xml_cancelamento()])
    r = em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    assert r.ja_estava_cancelada and sefin.posts_evento == 0
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.CANCELADA


def test_sem_resposta_mas_registrado(dados: Path, certificado: Certificado, nota: Nota) -> None:
    em, sefin, id_dps = _emitida(
        dados,
        certificado,
        nota,
        post_evento=EventoIndeterminado(CHAVE_OK, "timeout"),
        get_evento=[None, _xml_cancelamento()],  # antes do POST: não; depois: sim
    )
    em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.CANCELADA
    assert sefin.posts_evento == 1


@pytest.mark.parametrize(
    "erro",
    [EventoIndeterminado(CHAVE_OK, "timeout"), RejeicaoSefin(400)],
    ids=["sem_resposta", "rejeitado"],
)
def test_cancelamento_que_falha_nao_muda_status(
    dados: Path, certificado: Certificado, nota: Nota, erro: Exception
) -> None:
    em, sefin, id_dps = _emitida(dados, certificado, nota, post_evento=erro)
    with pytest.raises(type(erro)):
        em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    linha = em.registro.obter(id_dps)
    assert linha is not None and linha.status == Status.AUTORIZADA
    assert sefin.posts_evento == 1  # nunca repetido sozinho


def test_evento_de_outra_nota_nao_conta_como_cancelada(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    outra = CHAVE_OK[:-1] + "9"
    em, sefin, _ = _emitida(dados, certificado, nota, get_evento=[_xml_cancelamento(outra)])
    with pytest.raises(ErroComunicacao):
        em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    assert sefin.posts_evento == 0


def test_cancela_nota_de_fora_do_sistema(dados: Path, certificado: Certificado) -> None:
    sefin = _SefinComEventos()
    em = _emissor(dados, certificado, sefin)
    r = em.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
    assert r.identificador == CHAVE_OK
    assert len(_xmls(dados, "cancelamento")) == 1


def test_recusa_nota_de_outro_cnpj(dados: Path, certificado: Certificado) -> None:
    sefin = _SefinComEventos()
    em = _emissor(dados, certificado, sefin)
    alheia = "41072072257317171000166000000000000126110531793423"
    with pytest.raises(OperacaoRecusada, match="outro emitente"):
        em.cancelar(alheia, MOTIVO, JUSTIFICATIVA)
    assert sefin.posts_evento == 0


def test_justificativa_curta_nao_chega_na_sefin(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    em, sefin, _ = _emitida(dados, certificado, nota)
    with pytest.raises(ValidacaoError):
        em.cancelar(CHAVE_OK, MOTIVO, "curta")
    assert sefin.posts_evento == 0


def test_recusa_cancelar_em_outro_ambiente(
    dados: Path, certificado: Certificado, nota: Nota
) -> None:
    _, sefin, _ = _emitida(dados, certificado, nota)
    em_prod = _emissor(dados, certificado, sefin, ambiente="producao")
    with pytest.raises(OperacaoRecusada, match="homologacao"):
        em_prod.cancelar(CHAVE_OK, MOTIVO, JUSTIFICATIVA)
