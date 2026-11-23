"""DANFSe (NT 008 v1.02) a partir de uma NFS-e com a estrutura real do Emissor Web.

A fixture é uma nota de produção com os dados trocados por fictícios. Os textos esperados são
os do DANFSe que o próprio Emissor Web gerou para a nota real (conferido em 23/11/2026).
"""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path

import pytest

from notinha import danfse
from notinha.cli import main
from notinha.danfse import DanfseError, Pessoa, gerar_danfse, montar

FIXTURE = Path(__file__).parent / "fixtures" / "nfse-emissor-web.xml"
XML = FIXTURE.read_bytes()


def _trocar(*pares: tuple[bytes, bytes]) -> bytes:
    xml = XML
    for de, para in pares:
        assert de in xml, de
        xml = xml.replace(de, para)
    return xml


def _paginas(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page[^s]", pdf))


def test_identificacao_da_nota() -> None:
    d = montar(XML)
    assert d.chave == "41072072211222333000181000000000000326110821890275"
    assert not d.homologacao
    assert d.municipio_cabecalho == "Município: Dois Vizinhos - PR"
    assert d.ambiente_gerador == "Ambiente Gerador: 2"  # código, como no PDF oficial
    assert d.tipo_ambiente == "Tipo de Ambiente: 1"
    assert d.dados_nfse == {
        "numero": "3",
        "competencia": "10/11/2026",
        "emissao_nfse": "10/11/2026 11:26:30",
        "numero_dps": "3",
        "serie_dps": "70000",
        "emissao_dps": "10/11/2026 11:26:30",
        "emitente": "Prestador",
        "situacao": "NFS-e Gerada",
        "finalidade": "-",  # a nota do Emissor Web não traz finNFSe (nota 12: traço)
    }


def test_prestador_completa_com_o_grupo_emit() -> None:
    d = montar(XML)
    assert d.prestador == Pessoa(
        documento="11.222.333/0001-81",
        inscricao="1234567",  # da DPS
        telefone="(46) 0000-0000",
        nome="EMPRESA TESTE LTDA",  # do emit: a DPS do Simples não traz nome
        municipio="Dois Vizinhos / PR",
        ibge_cep="41.07207 / 85.660-000",
        endereco="RUA DAS FLORES, 100, CENTRO",
        email="CONTATO@EMPRESA.TESTE",
    )
    assert d.simples_nacional == "Optante - Microempresa ou Empresa de ..."  # 37 caracteres
    assert d.regime_apuracao == (
        "Regime de apuração dos tributos federais e municipal pelo Simples Nacional"
    )


def test_tomador_e_blocos_ausentes() -> None:
    d = montar(XML)
    assert d.tomador is not None
    assert d.tomador.documento == "11.444.777/0001-61"
    assert d.tomador.endereco == "AV BRASIL, 16, SALA 1, CENTRO"
    assert d.tomador.municipio == "Dois Vizinhos / PR"  # nome tirado do próprio XML
    assert d.tomador.inscricao == "-" and d.tomador.email == "-"
    assert d.destinatario is None and d.intermediario is None


def test_servico_e_tributos() -> None:
    d = montar(XML)
    assert d.servico["codigo"] == "17.06.01 / -"
    assert d.servico["nbs"] == "1.1406.19.00"
    assert d.servico["local"] == "Dois Vizinhos / PR / -"
    assert d.servico["descricao_tributacao"].endswith("demais materiais publici...")  # 167
    assert d.servico["descricao"] == "Prestação de serviços"
    assert d.issqn is not None
    assert d.issqn["tipo"] == "Operação Tributável"
    assert d.issqn["retencao"] == "Não Retido"
    assert d.issqn["regime_especial"] == "Nenhum"
    assert d.issqn["incidencia"] == "Dois Vizinhos / PR / -"
    assert d.issqn["bc"] == "-" and d.issqn["aliquota"] == "-"  # Simples: ISS no DAS
    assert d.federal["descricao"] == "0 - PIS/COFINS/CSLL Não Retidos"
    assert d.federal["pis"] == "-"
    assert d.federal_pis_cofins  # competência de 2026: a linha de PIS/COFINS aparece
    # Nota sem grupo IBS/CBS: campos compostos com traço em cada parte e exclusões R$ 0,00.
    assert d.ibscbs["cst"] == "- / -"
    assert d.ibscbs["indicador"] == "- / - / - / -"
    assert d.ibscbs["red_aliquota"] == "- / - / -"
    assert d.ibscbs["aliquota_ibs"] == "- / -"
    assert d.ibscbs["exclusoes"] == "R$ 0,00"
    assert d.ibscbs["total_cbs"] == "-"
    assert d.totais["servico"] == "R$ 5.000,00"
    assert d.totais["liquido"] == "R$ 5.000,00"
    assert d.totais["ibscbs"] == "R$ 0,00" and d.totais["liquido_ibscbs"] == "R$ 0,00"
    assert d.totais_aproximados == (  # sem o pTotTribSN, como no PDF oficial
        "Totais aproximados dos Tributos cfe. Lei n° 12.741/2012: "
        "Federais: -; Estaduais: -; Municipais: -;"
    )


def test_homologacao_e_item_99() -> None:
    d = montar(_trocar((b"<tpAmb>1</tpAmb>", b"<tpAmb>2</tpAmb>")))
    assert d.homologacao and d.tipo_ambiente == "Tipo de Ambiente: 2"
    d = montar(_trocar((b"<cTribNac>170601</cTribNac>", b"<cTribNac>990101</cTribNac>")))
    assert d.municipio_cabecalho is None  # tabela 2.4.5: não exibir para o item 99


def test_pis_cofins_retidos() -> None:
    d = montar(
        _trocar(
            (
                b"<piscofins><CST>00</CST><tpRetPisCofins>0</tpRetPisCofins></piscofins>",
                b"<vRetCSLL>10.00</vRetCSLL><piscofins><CST>01</CST><vPis>3.25</vPis>"
                b"<vCofins>15.00</vCofins><tpRetPisCofins>1</tpRetPisCofins></piscofins>",
            )
        )
    )
    assert d.federal["contribuicoes"] == "R$ 28,25"  # CSLL + PIS + COFINS (NT 008 v1.02)
    assert d.federal["pis"] == "R$ 0,00" and d.federal["cofins"] == "R$ 0,00"


def test_informacoes_complementares_na_ordem_da_nt() -> None:
    xml = _trocar(
        (
            b"</cServ></serv>",
            b"</cServ><infoCompl><xInfComp>Contrato 12</xInfComp><xPed>PED-9</xPed>"
            b"</infoCompl></serv>",
        )
    )
    assert montar(xml).informacoes == "Inf. Cont.: Contrato 12 | Núm. Ped.: PED-9"


def test_destinatario_proprio_tomador() -> None:
    ibscbs = b"</valores><IBSCBS><indDest>0</indDest></IBSCBS></infDPS>"
    xml = _trocar((b"</valores></infDPS>", ibscbs))
    assert montar(xml).destinatario == "proprio_tomador"


@pytest.mark.parametrize(
    ("xml", "erro"),
    [
        (b"<nao-fecha", "XML inválido"),
        (b"<DPS xmlns='http://www.sped.fazenda.gov.br/nfse'/>", "NFS-e"),
    ],
)
def test_xml_que_nao_e_nfse(xml: bytes, erro: str) -> None:
    with pytest.raises(DanfseError, match=erro):
        montar(xml)


def test_formatos() -> None:
    assert danfse._moeda("17192.5") == "R$ 17.192,50"
    assert danfse._moeda(None) == "-"
    assert danfse._pct("2") == "2,00%"
    assert danfse._documento(None, "11144477735", None) == "111.444.777-35"
    assert danfse._documento("12ABC34501DE35", None, None) == "12.ABC.345/01DE-35"
    assert danfse._cod_tributacao("170601", "001") == "17.06.01 / 001"


@pytest.mark.parametrize("situacao", ["normal", "cancelada", "substituida"])
def test_pdf_de_uma_pagina(situacao: danfse.Situacao) -> None:
    pdf = gerar_danfse(XML, situacao)
    assert pdf.startswith(b"%PDF") and _paginas(pdf) == 1


def test_textos_longos_continuam_em_uma_pagina() -> None:
    longa = ("Serviço de criação de campanha publicitária com várias peças. " * 40)[:2000]
    descricao = "<xDescServ>Prestação de serviços</xDescServ>".encode()
    info = f"</cServ><infoCompl><xInfComp>{longa}</xInfComp></infoCompl></serv>"
    xml = _trocar(
        (descricao, f"<xDescServ>{longa}</xDescServ>".encode()),
        (b"</cServ></serv>", info.encode()),
    )
    d = montar(xml)
    assert len(d.informacoes) <= 2000
    assert _paginas(danfse.desenhar(d)) == 1


def test_cli_gera_o_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)  # sem .env: não precisa de certificado
    saida = tmp_path / "nota.pdf"
    assert main(["danfse", str(FIXTURE), "-o", str(saida), "--cancelada"]) == 0
    assert _paginas(saida.read_bytes()) == 1
    assert "marca d'água: cancelada" in capsys.readouterr().out


def test_cli_arquivo_inexistente(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["danfse", str(tmp_path / "nao-existe.xml")]) == 1
    assert "não deu para ler" in capsys.readouterr().err


def test_logomarca_oficial_no_pacote() -> None:
    logo = resources.files("notinha").joinpath("recursos/logo-nfse.png")
    assert logo.is_file()
    assert logo.read_bytes().startswith(b"\x89PNG")


def test_linhas_vazias_do_issqn_saem() -> None:
    issqn = montar(XML).issqn
    assert issqn is not None
    rotulos = [linha[0][0] for linha in danfse.linhas_issqn_impressas(issqn)]
    # Regime "Nenhum" e benefício vazio: as duas linhas ** saem, como no PDF oficial.
    assert rotulos == ["Tipo de Tributação do ISSQN", "BC ISSQN"]
    com_regime = {**issqn, "regime_especial": "Estimativa"}
    assert len(danfse.linhas_issqn_impressas(com_regime)) == 3


def test_formatos_do_pdf_oficial() -> None:
    assert danfse._fone("4699052367") == "(46) 9905-2367"
    assert danfse._fone("46999052367") == "(46) 99905-2367"
    assert danfse._ibge("4107207") == "41.07207"
    assert danfse._limite("a" * 40, 37) == "a" * 37 + "..."
    assert danfse._partes("Dois Vizinhos", "PR", None) == "Dois Vizinhos / PR / -"


def test_espacos_repetidos_saem_como_um() -> None:
    d = montar(_trocar((b"<xCpl>SALA 1</xCpl>", b"<xCpl>SALA  1</xCpl>")))
    assert d.tomador is not None and d.tomador.endereco == "AV BRASIL, 16, SALA 1, CENTRO"
