"""Acervo de notas: importação, sincronização com o ADN e listagem, sem rede."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests

from notinha.acervo import Acervo, AcervoError, resumo_nfse, sincronizar
from notinha.cli import formatar_notas, main
from notinha.cliente import ClienteDistribuicao, DocumentoDistribuido, LoteDistribuicao
from notinha.erros import ErroComunicacao
from notinha.registro import Registro, Status
from notinha.transporte import gzip_b64

from .conftest import CNPJ_TESTE

NS = "http://www.sped.fazenda.gov.br/nfse"
FIXTURE = Path(__file__).parent / "fixtures" / "nfse-emissor-web.xml"
NFSE = FIXTURE.read_bytes()
CHAVE = "41072072211222333000181000000000000326110821890275"
TOMADOR = "11444777000161"


def _evento(chave: str = CHAVE, codigo: str = "e101101") -> bytes:
    return (
        f'<evento versao="1.01" xmlns="{NS}"><infEvento Id="EVT{chave}101101001">'
        "<nSeqEvento>1</nSeqEvento><dhProc>2026-11-12T10:00:00-03:00</dhProc>"
        f'<pedRegEvento versao="1.01"><infPedReg Id="PRE{chave}101101"><tpAmb>1</tpAmb>'
        f"<CNPJAutor>{CNPJ_TESTE}</CNPJAutor><chNFSe>{chave}</chNFSe><{codigo}>"
        "<xDesc>Cancelamento de NFS-e</xDesc><cMotivo>1</cMotivo>"
        f"<xMotivo>Erro na emissão da nota</xMotivo></{codigo}></infPedReg></pedRegEvento>"
        "</infEvento></evento>"
    ).encode()


@pytest.fixture
def registro(tmp_path: Path) -> Registro:
    return Registro(tmp_path / "dados")


# --- Leitura do XML -----------------------------------------------------------------------


def test_resumo_da_nfse() -> None:
    r = resumo_nfse(NFSE)
    assert r.chave == CHAVE and r.ambiente == "producao"
    assert r.id_dps == "DPS410720721122233300018170000000000000000003"
    assert r.dados["numero"] == "3"
    assert r.dados["emitente_doc"] == CNPJ_TESTE
    assert r.dados["tomador_doc"] == TOMADOR
    assert r.dados["tomador_nome"] == "CLIENTE EXEMPLO LTDA"
    assert r.dados["valor_servico"] == "5000.00"
    assert r.dados["competencia"] == "2026-11-10"


def test_xml_que_nao_e_nota() -> None:
    with pytest.raises(AcervoError):
        resumo_nfse(b"<nao-fecha")


# --- Acervo -------------------------------------------------------------------------------


def test_importar_e_reimportar(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    assert acervo.guardar(NFSE) == "nova"
    assert acervo.guardar(NFSE) == "atualizada"
    (nota,) = registro.notas("producao")
    assert nota.papel == "emitida" and nota.origem == "externa" and nota.situacao == "autorizada"
    assert nota.valor_servico == Decimal("5000.00")
    xml = registro.xml_da_nota(CHAVE)
    assert xml is not None and xml.parent.name == "11" and xml.read_bytes() == NFSE


def test_nota_recebida(registro: Registro) -> None:
    assert Acervo(registro, TOMADOR).guardar(NFSE) == "nova"
    assert registro.notas("producao") == []  # padrão: só emitidas
    (nota,) = registro.notas("producao", papel="recebida")
    assert nota.emitente_nome == "EMPRESA TESTE LTDA"


def test_cancelamento(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    assert acervo.guardar(_evento()) == "evento_sem_nota"  # nota ainda não importada
    acervo.guardar(NFSE)
    assert acervo.guardar(_evento()) == "evento"
    assert registro.notas("producao")[0].situacao == "cancelada"
    acervo.guardar(NFSE)  # reimportar a nota não desfaz o cancelamento
    assert registro.notas("producao", situacao="cancelada")[0].chave_acesso == CHAVE


def test_substituicao_e_outros_eventos(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    acervo.guardar(NFSE)
    assert acervo.guardar(_evento(codigo="e202201")) == "ignorado"  # confirmação do prestador
    assert acervo.guardar(_evento(codigo="e105102")) == "evento"
    assert registro.notas("producao")[0].situacao == "substituida"


def test_nota_emitida_por_este_sistema(registro: Registro) -> None:
    id_dps = "DPS410720721122233300018170000000000000000003"
    registro.reservar("producao", "70000", lambda n: id_dps)
    registro.atualizar(id_dps, Status.AUTORIZADA, chave=CHAVE)
    acervo = Acervo(registro, CNPJ_TESTE)
    acervo.guardar(NFSE)
    (nota,) = registro.notas("producao")
    assert nota.origem == "sistema"
    assert nota.xml is not None and Path(nota.xml).name == f"{id_dps}-nfse.xml"
    assert registro.autorizadas_sem_xml() == []  # a linha da DPS também ficou com o XML
    acervo.guardar(_evento())
    linha = registro.obter(id_dps)
    assert linha is not None and linha.status == Status.CANCELADA


def test_filtro_por_mes(registro: Registro) -> None:
    Acervo(registro, CNPJ_TESTE).guardar(NFSE)
    assert len(registro.notas("producao", mes="2026-11")) == 1
    assert registro.notas("producao", mes="2026-10") == []
    assert registro.notas("homologacao") == []


# --- Distribuição do ADN ------------------------------------------------------------------


class _Distribuicao:
    """ClienteDistribuicao falso: cada chamada devolve o próximo lote da fila."""

    def __init__(self, *lotes: list[DocumentoDistribuido]) -> None:
        self.lotes = list(lotes)
        self.pedidos: list[tuple[int, str]] = []

    def lote(self, nsu: int, cnpj: str) -> LoteDistribuicao:
        self.pedidos.append((nsu, cnpj))
        docs = self.lotes.pop(0) if self.lotes else []
        return LoteDistribuicao(status="DOCUMENTOS_LOCALIZADOS", documentos=docs)


def _doc(nsu: int, xml: bytes | None) -> DocumentoDistribuido:
    return DocumentoDistribuido(nsu=nsu, chave=CHAVE, tipo="NFSE", xml=xml)


def test_sincronizar_continua_do_ultimo_nsu(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    # O 2º lote repete o NSU 2 (a API pode devolver o próprio NSU pedido) e para.
    fake = _Distribuicao([_doc(1, NFSE), _doc(2, _evento())], [_doc(2, _evento())])
    r = sincronizar(fake, acervo, "producao", pausa=0)  # type: ignore[arg-type]
    assert (r.novas, r.eventos, r.lotes, r.ultimo_nsu) == (1, 1, 1, 2)
    assert fake.pedidos == [(0, CNPJ_TESTE), (2, CNPJ_TESTE)]
    assert registro.ultimo_nsu("producao", CNPJ_TESTE) == 2

    fake2 = _Distribuicao([])
    sincronizar(fake2, acervo, "producao", pausa=0)  # type: ignore[arg-type]
    assert fake2.pedidos == [(2, CNPJ_TESTE)]  # começa de onde parou


def test_sincronizar_registra_avisos_e_segue(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    fake = _Distribuicao([_doc(1, None), _doc(2, b"<quebrado"), _doc(3, NFSE)])
    r = sincronizar(fake, acervo, "producao", pausa=0)  # type: ignore[arg-type]
    assert r.novas == 1 and r.ultimo_nsu == 3 and len(r.avisos) == 2


class _Resp:
    def __init__(self, status: int, corpo: Any) -> None:
        self.status_code = status
        self._corpo = corpo
        self.text = str(corpo)

    def json(self) -> Any:
        return self._corpo


class _Sessao:
    def __init__(self, *respostas: _Resp | Exception) -> None:
        self.respostas = list(respostas)
        self.chamadas: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, params: dict[str, str] | None = None, **k: Any) -> _Resp:
        self.chamadas.append((url, params or {}))
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _cliente(*respostas: _Resp | Exception) -> tuple[ClienteDistribuicao, _Sessao]:
    s = _Sessao(*respostas)
    return ClienteDistribuicao(s, "https://adn.x/"), s  # type: ignore[arg-type]


def test_lote_da_distribuicao() -> None:
    corpo = {
        "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS",
        "LoteDFe": [
            {"NSU": 7, "ChaveAcesso": CHAVE, "TipoDocumento": "NFSE", "ArquivoXml": gzip_b64(NFSE)}
        ],
    }
    c, s = _cliente(_Resp(200, corpo))
    lote = c.lote(6, CNPJ_TESTE)
    assert s.chamadas == [
        ("https://adn.x/contribuintes/DFe/6", {"lote": "true", "cnpjConsulta": CNPJ_TESTE})
    ]
    (doc,) = lote.documentos
    assert doc.nsu == 7 and doc.xml == NFSE and doc.tipo == "NFSE"


def test_lote_aceita_camel_case_e_404() -> None:
    corpo = {"loteDFe": [{"nsu": "8", "arquivoXml": gzip_b64(NFSE)}]}
    c, _ = _cliente(_Resp(200, corpo), _Resp(404, {"StatusProcessamento": "NENHUM_DOCUMENTO"}))
    assert c.lote(7, CNPJ_TESTE).documentos[0].nsu == 8
    assert c.lote(8, CNPJ_TESTE).documentos == []


def test_lote_recusado_mostra_o_motivo() -> None:
    corpo = {
        "StatusProcessamento": "REJEICAO",
        "Erros": [{"Codigo": "E2245", "Descricao": "Não há procuração"}],
    }
    c, _ = _cliente(_Resp(400, corpo))
    with pytest.raises(ErroComunicacao, match="E2245: Não há procuração"):
        c.lote(0, "99999999000191")


def test_lote_repete_uma_vez_no_handshake() -> None:
    c, s = _cliente(requests.ConnectionError("handshake"), _Resp(404, {}))
    assert c.lote(0, CNPJ_TESTE).documentos == []
    assert len(s.chamadas) == 2


# --- CLI ----------------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.chdir(tmp_path)
    for nome in ("AMBIENTE", "PERCENTUAL_SIMPLES", "SERIE_DPS", "REGIME_APURACAO_SN"):
        monkeypatch.delenv(f"NFS_{nome}", raising=False)
    monkeypatch.setenv("NFS_CERT_PATH", str(tmp_path / "nao-usado.pfx"))
    monkeypatch.setenv("NFS_CERT_SENHA", "x")
    monkeypatch.setenv("NFS_CNPJ", CNPJ_TESTE)
    monkeypatch.setenv("NFS_MUNICIPIO_IBGE", "4107207")
    monkeypatch.setenv("NFS_DADOS_DIR", str(tmp_path / "dados"))
    return tmp_path


def test_cli_importar_e_listar(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evento = env / "cancelamento.xml"
    evento.write_bytes(_evento())
    assert main(["importar", str(FIXTURE), str(evento)]) == 0
    saida = capsys.readouterr().out
    assert "nota nova" in saida and "evento aplicado" in saida

    assert main(["listar"]) == 0  # .env em homologação: aponta para produção
    assert "--ambiente producao" in capsys.readouterr().out

    assert main(["listar", "--ambiente", "producao"]) == 0
    saida = capsys.readouterr().out
    assert "CLIENTE EXEMPLO LTDA" in saida and "cancelada" in saida and CHAVE in saida


def test_cli_importar_arquivo_ruim(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ruim = env / "ruim.xml"
    ruim.write_bytes(b"<nao-fecha")
    assert main(["importar", str(ruim)]) == 1
    assert "XML inválido" in capsys.readouterr().err


def test_total_ignora_canceladas(registro: Registro) -> None:
    acervo = Acervo(registro, CNPJ_TESTE)
    acervo.guardar(NFSE)
    acervo.guardar(_evento())
    texto = "\n".join(formatar_notas(registro.notas("producao")))
    assert "1 nota(s), 0 autorizada(s). Total das autorizadas: R$ 0,00" in texto
