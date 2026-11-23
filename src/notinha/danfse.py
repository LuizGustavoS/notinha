"""DANFSe (PDF) gerado localmente conforme a NT 008/2026, versão 1.02 (14/07/2026).

A API de DANFSe do ADN foi suspensa em 03/08/2026 (NT 008, item 1): o PDF é do emissor.
O que a NT pede e onde está aqui:
- 2.1: só o que está no XML autorizado da NFS-e; campo sem informação vira "-" (nota 12).
- 2.2: uma página A4 retrato, margem de 0,2 cm, borda de 1 pt, divisórias de 0,5 pt, cinza 5%
  no cabeçalho, nos títulos dos blocos e nos campos "Emitente da NFS-e" e "Valor Líquido da
  NFS-e + IBS/CBS".
- 2.4: Arial nos títulos e Microsoft Sans Serif no conteúdo (Helvetica se não estiverem
  instaladas); título de bloco 7 pt negrito maiúsculo, rótulo 6 pt negrito, conteúdo 7 pt.
- 2.4.3: cabeçalho com a logomarca oficial, QR Code da consulta pública e "NFS-e SEM VALIDADE
  JURÍDICA" em homologação.
- 2.4.5: posições e tamanhos da tabela, em cm a partir da borda da folha; limite de caracteres
  de cada campo com reticências.
- 2.3: tomador, destinatário e intermediário ausentes viram uma linha só; linhas do ISSQN sem
  dado (as marcadas com ** no Anexo I) são suprimidas; a sobra vai para Informações
  Complementares.
- 2.5: marca d'água "CANCELADA" ou "SUBSTITUÍDA". A situação não está no XML da nota, então
  quem chama informa.

Conferido em 23/11/2026 contra o DANFSe que o Emissor Web gerou para uma nota real. Onde o
gerador oficial e a NT divergem, segue-se o oficial (é o PDF com que o cliente compara):
- ambiente gerador e tipo de ambiente saem como código ("2", "1"), como na tabela 2.4.5;
- "Total do IBS/CBS" e "Valor Líquido + IBS/CBS" saem R$ 0,00 quando a nota não tem o grupo
  IBS/CBS, e "Exclusões e Reduções da BC" sai como a soma (R$ 0,00), não como traço;
- totais aproximados ignoram o pTotTribSN do Simples (só vTotTrib/pTotTrib);
- a linha de regime especial do ISSQN é suprimida quando o regime é "Nenhum";
- o canhoto (opcional na NT) é impresso.

Limitações conhecidas:
- Prestador: a DPS do Simples traz só CNPJ, IM e contato; nome e endereço vêm do grupo emit
  da NFS-e, que é o próprio prestador quando tpEmit = 1.
- Nome de município: o XML só tem o código IBGE do tomador. O nome sai dos pares código/nome
  que o próprio XML traz (emissão, prestação, incidência); fora disso, sai o código.
- Linha "Tipo de Tributação" do ISSQN e "Regime de Apuração" do prestador: segue-se o desenho
  do Anexo I e o PDF oficial, não as colunas da tabela 2.4.5 (que conflitam com o desenho).
"""

from __future__ import annotations

import dataclasses
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Literal

from lxml import etree
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .assinatura import NS_NFSE
from .erros import NfsError

URL_CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="
TEXTO_QR = (
    "A autenticidade desta NFS-e pode ser verificada pela leitura deste código QR ou pela "
    "consulta da chave de acesso no portal nacional da NFS-e"
)
Situacao = Literal["normal", "cancelada", "substituida"]

_NS = {"n": NS_NFSE}

# --- Descrições dos códigos (documentação do XSD 1.01 e PDF oficial) ----------------------
_TP_EMIT = {"1": "Prestador", "2": "Tomador", "3": "Intermediário"}
_C_STAT = {
    "100": "NFS-e Gerada",
    "102": "NFS-e de Decisão Judicial",
    "103": "NFS-e Avulsa",
    "107": "NFS-e MEI",
}
_FIN_NFSE = {"0": "NFS-e regular"}
_OP_SIMP_NAC = {
    "1": "Não Optante",
    "2": "Optante - Microempreendedor Individual (MEI)",
    "3": "Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)",
}
_REG_AP_SN = {
    "1": "Regime de apuração dos tributos federais e municipal pelo Simples Nacional",
    "2": "Regime de apuração dos tributos federais pelo Simples Nacional e ISSQN por fora do "
    "Simples Nacional conforme respectiva legislação municipal do tributo",
    "3": "Regime de apuração dos tributos federais e municipal por fora do Simples Nacional "
    "conforme respectivas legislações federal e municipal de cada tributo",
}
_REG_ESP = {
    "0": "Nenhum",
    "1": "Ato Cooperado (Cooperativa)",
    "2": "Estimativa",
    "3": "Microempresa Municipal",
    "4": "Notário ou Registrador",
    "5": "Profissional Autônomo",
    "6": "Sociedade de Profissionais",
    "9": "Outros",
}
_TRIB_ISSQN = {
    "1": "Operação Tributável",
    "2": "Imunidade",
    "3": "Exportação de Serviço",
    "4": "Não Incidência",
}
_RET_ISSQN = {"1": "Não Retido", "2": "Retido pelo Tomador", "3": "Retido pelo Intermediário"}
_IMUNIDADE = {
    "0": "Imunidade (tipo não informado na nota de origem)",
    "1": "Patrimônio, renda ou serviços, uns dos outros",
    "2": "Templos de qualquer culto",
    "3": "Patrimônio, renda ou serviços dos partidos políticos, entidades sindicais, "
    "instituições de educação e de assistência social",
    "4": "Livros, jornais, periódicos e o papel destinado a sua impressão",
    "5": "Fonogramas e videofonogramas musicais produzidos no Brasil",
}
_SUSPENSAO = {
    "1": "Exigibilidade Suspensa por Decisão Judicial",
    "2": "Exigibilidade Suspensa por Processo Administrativo",
}
_BENEFICIO = {
    "1": "Isenção",
    "2": "Redução da BC em %",
    "3": "Redução da BC em R$",
    "4": "Alíquota Diferenciada",
}
_RET_PIS_COFINS = {
    "0": "PIS/COFINS/CSLL Não Retidos",
    "1": "PIS/COFINS Retidos",
    "2": "PIS/COFINS Não Retidos",
    "3": "PIS/COFINS/CSLL Retidos",
    "4": "PIS/COFINS Retidos, CSLL Não Retido",
    "5": "PIS Retido, COFINS/CSLL Não Retido",
    "6": "COFINS Retido, PIS/CSLL Não Retido",
    "7": "PIS Não Retido, COFINS/CSLL Retidos",
    "8": "PIS/COFINS Não Retidos, CSLL Retido",
    "9": "COFINS Não Retido, PIS/CSLL Retidos",
}
# UF pelos dois primeiros dígitos do código IBGE do município.
_UF_IBGE = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL",
    "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR",
    "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}  # fmt: skip


class DanfseError(NfsError):
    """O XML não é de uma NFS-e autorizada que dê para representar."""


# --- Dados prontos para imprimir ----------------------------------------------------------


@dataclass(frozen=True)
class Pessoa:
    documento: str = "-"
    inscricao: str = "-"
    telefone: str = "-"
    nome: str = "-"
    municipio: str = "-"
    ibge_cep: str = "-"
    endereco: str = "-"
    email: str = "-"


@dataclass(frozen=True)
class Danfse:
    """Tudo o que vai no DANFSe, já formatado. Montado só a partir do XML da NFS-e."""

    homologacao: bool
    municipio_cabecalho: str | None  # None: não exibir (código de tributação do item 99)
    ambiente_gerador: str
    tipo_ambiente: str
    chave: str
    dados_nfse: dict[str, str]
    prestador: Pessoa
    simples_nacional: str
    regime_apuracao: str
    tomador: Pessoa | None
    destinatario: Pessoa | Literal["proprio_tomador"] | None
    intermediario: Pessoa | None
    servico: dict[str, str]
    issqn: dict[str, str] | None  # None: operação não sujeita ao ISSQN
    federal: dict[str, str]
    federal_pis_cofins: bool  # linha de PIS/COFINS próprios: competência até 2026 (nota 6)
    ibscbs: dict[str, str]
    totais: dict[str, str]
    informacoes: str
    totais_aproximados: str


def montar(xml_nfse: str | bytes) -> Danfse:
    """Lê o XML autorizado da NFS-e e devolve os campos do DANFSe formatados."""
    dados = xml_nfse.encode("utf-8") if isinstance(xml_nfse, str) else xml_nfse
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        raiz = etree.fromstring(dados, parser)
    except etree.XMLSyntaxError as exc:
        raise DanfseError(f"XML inválido: {exc}") from exc
    inf = raiz if etree.QName(raiz).localname == "infNFSe" else raiz.find("n:infNFSe", _NS)
    dps = inf.find("n:DPS/n:infDPS", _NS) if inf is not None else None
    if inf is None or dps is None:
        raise DanfseError("O XML não é de uma NFS-e autorizada (faltam infNFSe ou a DPS).")
    x = _Leitor(inf, dps)

    c_trib_nac = x.dps("serv/cServ/cTribNac") or ""
    tp_emit = x.dps("tpEmit")
    competencia = x.dps("dCompet") or ""

    return Danfse(
        homologacao=x.dps("tpAmb") == "2",
        municipio_cabecalho=(
            None
            if c_trib_nac.startswith("99")
            else f"Município: {_juntar(x.inf('xLocEmi'), x.inf('emit/enderNac/UF'), sep=' - ')}"
        ),
        ambiente_gerador=f"Ambiente Gerador: {x.inf('ambGer') or '-'}",
        tipo_ambiente=f"Tipo de Ambiente: {x.dps('tpAmb') or '-'}",
        chave=(inf.get("Id") or "").removeprefix("NFS"),
        dados_nfse={
            "numero": x.inf("nNFSe") or "-",
            "competencia": _data(competencia),
            "emissao_nfse": _data_hora(x.inf("dhProc")),
            "numero_dps": x.dps("nDPS") or "-",
            "serie_dps": x.dps("serie") or "-",
            "emissao_dps": _data_hora(x.dps("dhEmi")),
            "emitente": _desc(_TP_EMIT, tp_emit),
            "situacao": _limite(_desc(_C_STAT, x.inf("cStat")), 37),
            "finalidade": _limite(
                _desc(_FIN_NFSE, x.dps("finNFSe") or x.dps("IBSCBS/finNFSe")), 37
            ),
        },
        prestador=_prestador(x, emitente_e_prestador=tp_emit in (None, "1")),
        simples_nacional=_limite(_desc(_OP_SIMP_NAC, x.dps("prest/regTrib/opSimpNac")), 37),
        regime_apuracao=_limite(_desc(_REG_AP_SN, x.dps("prest/regTrib/regApTribSN")), 77),
        tomador=_pessoa(x, dps.find("n:toma", _NS)),
        destinatario=(
            "proprio_tomador"
            if x.dps("IBSCBS/indDest") == "0"
            else _pessoa(x, dps.find("n:IBSCBS/n:dest", _NS))
        ),
        intermediario=_pessoa(x, dps.find("n:interm", _NS)),
        servico={
            "codigo": _cod_tributacao(c_trib_nac, x.dps("serv/cServ/cTribMun")),
            "nbs": _nbs(x.dps("serv/cServ/cNBS")),
            "local": _partes(
                x.inf("xLocPrestacao"),
                _uf(x.dps("serv/locPrest/cLocPrestacao")),
                x.dps("serv/locPrest/cPaisPrestacao"),
            ),
            "descricao_tributacao": _limite(x.inf("xTribMun") or x.inf("xTribNac") or "-", 167),
            "descricao": _limite(x.dps("serv/cServ/xDescServ") or "-", 1297),
        },
        issqn=_issqn(x),
        federal=_federal(x),
        federal_pis_cofins=competencia[:4] <= "2026",
        ibscbs=_ibscbs(x),
        totais=_totais(x),
        informacoes=_informacoes(x),
        totais_aproximados=_totais_aproximados(x),
    )


class _Leitor:
    """Lê textos do XML pelo caminho, com espaços normalizados; None quando não há."""

    def __init__(self, inf: etree._Element, dps: etree._Element) -> None:
        self.inf_el, self.dps_el = inf, dps
        # Pares código IBGE → nome que a própria nota traz, para nomear municípios.
        self.municipios = {
            c: n
            for c, n in (
                (self.dps("cLocEmi"), self.inf("xLocEmi")),
                (self.dps("serv/locPrest/cLocPrestacao"), self.inf("xLocPrestacao")),
                (self.inf("cLocIncid"), self.inf("xLocIncid")),
            )
            if c and n
        }

    def inf(self, caminho: str) -> str | None:
        return _texto(self.inf_el, caminho)

    def dps(self, caminho: str) -> str | None:
        return _texto(self.dps_el, caminho)

    def busca(self, tag: str) -> str | None:
        """Primeira ocorrência da tag em qualquer ponto da NFS-e (grupos opcionais)."""
        return _texto(self.inf_el, f".//{tag}")

    def todas(self, tag: str) -> list[str]:
        return [
            " ".join(el.text.split())
            for el in self.inf_el.iterfind(f".//n:{tag}", _NS)
            if el.text and el.text.strip()
        ]

    def municipio(self, codigo: str | None) -> str:
        if not codigo:
            return "-"
        return _juntar(self.municipios.get(codigo, codigo), _uf(codigo), sep=" / ")


def _texto(base: etree._Element, caminho: str) -> str | None:
    prefixado = "/".join(
        p if p in (".", "") or p.startswith("n:") else f"n:{p}" for p in caminho.split("/")
    )
    valor = base.findtext(prefixado, namespaces=_NS)
    # Espaços repetidos no XML (ex.: "SALA  307") saem como um só, como no PDF oficial.
    return " ".join(valor.split()) if valor and valor.strip() else None


def _pessoa(x: _Leitor, el: etree._Element | None) -> Pessoa | None:
    if el is None:
        return None

    def t(caminho: str) -> str | None:
        return _texto(el, caminho)

    nac, ext = "end/endNac", "end/endExt"
    if t(f"{nac}/cMun"):
        municipio = x.municipio(t(f"{nac}/cMun"))
        ibge_cep = _juntar(_ibge(t(f"{nac}/cMun")), _cep(t(f"{nac}/CEP")), sep=" / ")
    else:
        municipio = _juntar(t(f"{ext}/xCidade"), t(f"{ext}/xEstProvReg"), sep=" / ")
        ibge_cep = t(f"{ext}/cEndPost") or "-"
    return Pessoa(
        documento=_documento(t("CNPJ"), t("CPF"), t("NIF")),
        inscricao=t("IM") or "-",
        telefone=_fone(t("fone")),
        nome=_limite(t("xNome") or "-", 77),
        municipio=_limite(municipio, 37),
        ibge_cep=ibge_cep,
        endereco=_limite(_juntar(t("end/xLgr"), t("end/nro"), t("end/xCpl"), t("end/xBairro")), 77),
        email=t("email") or "-",
    )


def _prestador(x: _Leitor, *, emitente_e_prestador: bool) -> Pessoa:
    pessoa = _pessoa(x, x.dps_el.find("n:prest", _NS)) or Pessoa()
    if not emitente_e_prestador:
        return pessoa
    end = "emit/enderNac"
    emit = Pessoa(
        documento=_documento(x.inf("emit/CNPJ"), x.inf("emit/CPF"), None),
        inscricao=x.inf("emit/IM") or "-",
        telefone=_fone(x.inf("emit/fone")),
        nome=_limite(x.inf("emit/xNome") or "-", 77),
        municipio=x.municipio(x.inf(f"{end}/cMun")),
        ibge_cep=_juntar(_ibge(x.inf(f"{end}/cMun")), _cep(x.inf(f"{end}/CEP")), sep=" / "),
        endereco=_limite(
            _juntar(
                x.inf(f"{end}/xLgr"),
                x.inf(f"{end}/nro"),
                x.inf(f"{end}/xCpl"),
                x.inf(f"{end}/xBairro"),
            ),
            77,
        ),
        email=x.inf("emit/email") or "-",
    )
    # O que a DPS informou vale; o que faltou vem do grupo emit da NFS-e.
    return Pessoa(
        **{
            f.name: v if (v := getattr(pessoa, f.name)) != "-" else getattr(emit, f.name)
            for f in dataclasses.fields(Pessoa)
        }
    )


def _issqn(x: _Leitor) -> dict[str, str] | None:
    trib = x.dps("valores/trib/tribMun/tribISSQN")
    if trib is None or trib == "4":
        return None
    tm = "valores/trib/tribMun"
    deducoes = x.busca("vDR") or _somar(x.busca("vCalcDR"), x.busca("vCalcReeRepRes"))
    return {
        "tipo": _desc(_TRIB_ISSQN, trib),
        "incidencia": _partes(
            x.inf("xLocIncid"), _uf(x.inf("cLocIncid")), x.dps(f"{tm}/cPaisResult")
        ),
        "regime_especial": _desc(_REG_ESP, x.dps("prest/regTrib/regEspTrib")),
        "imunidade": _limite(_desc(_IMUNIDADE, x.dps(f"{tm}/tpImunidade")), 37),
        "suspensao": _limite(_desc(_SUSPENSAO, x.dps(f"{tm}/exigSusp/tpSusp")), 37),
        "processo": x.dps(f"{tm}/exigSusp/nProcesso") or "-",
        "beneficio": _desc(_BENEFICIO, x.busca("tpBM")),
        "calculo_bm": _moeda(x.busca("vCalcBM") or x.busca("vRedBCBM")),
        "deducoes": _moeda(deducoes),
        "desconto_incondicionado": _moeda(x.dps("valores/vDescCondIncond/vDescIncond")),
        "bc": _moeda(x.inf("valores/vBC")),
        "aliquota": _pct(x.inf("valores/pAliqAplic")),
        "retencao": _desc(_RET_ISSQN, x.dps(f"{tm}/tpRetISSQN")),
        "issqn": _moeda(x.inf("valores/vISSQN")),
    }


def _federal(x: _Leitor) -> dict[str, str]:
    fed = "valores/trib/tribFed"
    tp_ret = x.dps(f"{fed}/piscofins/tpRetPisCofins")
    pis, cofins, csll = (
        x.dps(f"{fed}/piscofins/vPis"),
        x.dps(f"{fed}/piscofins/vCofins"),
        x.dps(f"{fed}/vRetCSLL"),
    )
    retido = tp_ret == "1"  # NT 008 v1.02: PIS/COFINS retidos somam nas contribuições retidas
    return {
        "irrf": _moeda(x.dps(f"{fed}/vRetIRRF")),
        "cp": _moeda(x.dps(f"{fed}/vRetCP")),
        "contribuicoes": _moeda(_somar(csll, pis, cofins) if retido else csll),
        "pis": _moeda("0" if retido else pis),
        "cofins": _moeda("0" if retido else cofins),
        # O PDF oficial mostra o código antes da descrição: "0 - PIS/COFINS/CSLL Não Retidos".
        "descricao": f"{tp_ret} - {_desc(_RET_PIS_COFINS, tp_ret)}" if tp_ret else "-",
    }


def _ibscbs(x: _Leitor) -> dict[str, str]:
    g = "IBSCBS/valores/trib/gIBSCBS"
    return {
        "cst": _partes(x.dps(f"{g}/CST"), x.dps(f"{g}/cClassTrib")),
        "indicador": _partes(
            x.busca("cIndOp"),
            x.busca("cLocalidadeIncid"),
            x.busca("xLocalidadeIncid"),
            _uf(x.busca("cLocalidadeIncid")),
        ),
        # Soma dos campos da tabela 2.4.5; o PDF oficial mostra R$ 0,00 mesmo sem IBS/CBS.
        "exclusoes": _moeda(
            _somar(
                "0",
                x.dps("valores/vDescCondIncond/vDescIncond"),
                x.busca("vCalcReeRepRes"),
                x.inf("valores/vISSQN"),
                x.dps("valores/trib/tribFed/piscofins/vPis"),
                x.dps("valores/trib/tribFed/piscofins/vCofins"),
            )
        ),
        "bc": _moeda(x.inf("IBSCBS/valores/vBC")),
        "red_aliquota": _partes(
            _pct_ou_nada(x.busca("pRedAliqUF")),
            _pct_ou_nada(x.busca("pRedAliqMun")),
            _pct_ou_nada(x.busca("pRedAliqCBS")),
        ),
        "aliquota_ibs": _partes(_pct_ou_nada(x.busca("pIBSUF")), _pct_ou_nada(x.busca("pIBSMun"))),
        "efetiva_mun": _pct(x.busca("pAliqEfetMun")),
        "valor_mun": _moeda(x.busca("vIBSMun")),
        "efetiva_uf": _pct(x.busca("pAliqEfetUF")),
        "valor_uf": _moeda(x.busca("vIBSUF")),
        "total_ibs": _moeda(x.busca("vIBSTot")),
        "aliquota_cbs": _pct(x.busca("pCBS")),
        "efetiva_cbs": _pct(x.busca("pAliqEfetCBS")),
        "total_cbs": _moeda(x.busca("vCBS")),
    }


def _totais(x: _Leitor) -> dict[str, str]:
    return {
        "servico": _moeda(x.dps("valores/vServPrest/vServ")),
        "desconto_incondicionado": _moeda(x.dps("valores/vDescCondIncond/vDescIncond")),
        "desconto_condicionado": _moeda(x.dps("valores/vDescCondIncond/vDescCond")),
        "retencoes": _moeda(x.inf("valores/vTotalRet")),
        "liquido": _moeda(x.inf("valores/vLiq")),
        # Como no PDF oficial: sem o grupo IBS/CBS, os dois saem R$ 0,00.
        "ibscbs": _moeda(_somar("0", x.busca("vIBSTot"), x.busca("vCBS"))),
        "liquido_ibscbs": _moeda(x.busca("vTotNF") or "0"),
    }


# Ordem e rótulos do item "Informações Complementares" da tabela 2.4.5.
_INFORMACOES = (
    ("Inf. Cont.", "xInfComp"),
    ("NFS-e Subst.", "chSubstda"),
    ("Doc. Ref.", "docRef"),
    ("Cod. Obra", "cObra"),
    ("Insc. Imob.", "inscImobFisc"),
    ("Cod. Evt.", "idAtvEvt"),
    ("Doc. Tec.", "idDocTec"),
    ("Núm. Ped.", "xPed"),
    ("Item Ped.", "xItemPed"),
    ("Inf. A. T. Mun.", "xOutInf"),
)


def _informacoes(x: _Leitor) -> str:
    partes = [
        f"{rotulo}: {', '.join(valores)}"
        for rotulo, tag in _INFORMACOES
        if (valores := x.todas(tag))
    ]
    return _limite(" | ".join(partes), 1997)


def _totais_aproximados(x: _Leitor) -> str:
    """Nota 10, no texto exato do PDF oficial. Nunca é cortado pelas reticências."""
    tt = "valores/trib/totTrib"
    federais = estaduais = municipais = "-"
    if x.dps(f"{tt}/vTotTrib/vTotTribFed") or x.dps(f"{tt}/vTotTrib/vTotTribMun"):
        federais = _moeda(x.dps(f"{tt}/vTotTrib/vTotTribFed"))
        estaduais = _moeda(x.dps(f"{tt}/vTotTrib/vTotTribEst"))
        municipais = _moeda(x.dps(f"{tt}/vTotTrib/vTotTribMun"))
    elif x.dps(f"{tt}/pTotTrib/pTotTribFed") or x.dps(f"{tt}/pTotTrib/pTotTribMun"):
        federais = _pct(x.dps(f"{tt}/pTotTrib/pTotTribFed"))
        estaduais = _pct(x.dps(f"{tt}/pTotTrib/pTotTribEst"))
        municipais = _pct(x.dps(f"{tt}/pTotTrib/pTotTribMun"))
    # pTotTribSN (Simples) fica de fora, como no PDF oficial.
    return (
        "Totais aproximados dos Tributos cfe. Lei n° 12.741/2012: "
        f"Federais: {federais}; Estaduais: {estaduais}; Municipais: {municipais};"
    )


# --- Formatação ----------------------------------------------------------------------------


def _desc(tabela: Mapping[str, str], codigo: str | None) -> str:
    if codigo is None:
        return "-"
    return tabela.get(codigo, codigo)


def _juntar(*partes: str | None, sep: str = ", ") -> str:
    """Junta só as partes preenchidas; tudo vazio vira "-"."""
    return sep.join(p for p in partes if p and p != "-") or "-"


def _partes(*partes: str | None) -> str:
    """Campo composto: cada parte vazia vira "-" (ex.: "Dois Vizinhos / PR / -")."""
    return " / ".join(p or "-" for p in partes)


def _limite(texto: str, maximo: int) -> str:
    """Limite de caracteres da tabela 2.4.5, com reticências como no PDF oficial."""
    return texto if len(texto) <= maximo else texto[:maximo] + "..."


def _uf(codigo_ibge: str | None) -> str | None:
    return _UF_IBGE.get(codigo_ibge[:2]) if codigo_ibge else None


def _ibge(codigo: str | None) -> str | None:
    """Código IBGE como no PDF oficial: 41.07207."""
    return f"{codigo[:2]}.{codigo[2:]}" if codigo and len(codigo) == 7 else codigo


def _fone(fone: str | None) -> str:
    if not fone:
        return "-"
    d = "".join(c for c in fone if c.isdigit())
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    return fone


def _documento(cnpj: str | None, cpf: str | None, nif: str | None) -> str:
    if cnpj and len(cnpj) == 14:
        return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
    if cpf and len(cpf) == 11:
        return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
    return cnpj or cpf or nif or "-"


def _cep(cep: str | None) -> str | None:
    if cep and len(cep) == 8:
        return f"{cep[:2]}.{cep[2:5]}-{cep[5:]}"
    return cep


def _cod_tributacao(nac: str, mun: str | None) -> str:
    if len(nac) != 6:
        return nac or "-"
    return _partes(f"{nac[:2]}.{nac[2:4]}.{nac[4:]}", mun)


def _nbs(nbs: str | None) -> str:
    if nbs and len(nbs) == 9:
        return f"{nbs[0]}.{nbs[1:5]}.{nbs[5:7]}.{nbs[7:]}"
    return nbs or "-"


def _data(valor: str | None) -> str:
    try:
        return datetime.strptime(valor or "", "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return valor or "-"


def _data_hora(valor: str | None) -> str:
    try:
        return datetime.fromisoformat(valor or "").strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return valor or "-"


def _decimal(valor: str | None) -> Decimal | None:
    try:
        return Decimal(valor) if valor else None
    except InvalidOperation:
        return None


def _somar(*valores: str | None) -> str | None:
    numeros = [d for v in valores if (d := _decimal(v)) is not None]
    return str(sum(numeros, Decimal(0))) if numeros else None


def _moeda(valor: str | None) -> str:
    d = _decimal(valor)
    if d is None:
        return "-"
    texto = f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def _pct(valor: str | None) -> str:
    return _pct_ou_nada(valor) or "-"


def _pct_ou_nada(valor: str | None) -> str | None:
    d = _decimal(valor)
    return None if d is None else f"{d:.2f}".replace(".", ",") + "%"


# --- Desenho -------------------------------------------------------------------------------

_CINZA_5 = (0.95, 0.95, 0.95)  # sombreamento 5%
_CINZA_K35 = (0.65, 0.65, 0.65)  # marca d'água
_VERMELHO = (1, 0, 0)  # M100/Y100
_X0, _LARGURA = 0.30, 20.40  # área útil, em cm
_CANHOTO = 28.10  # topo do canhoto (tabela 2.4.5)
_ALTURA_SUPRIMIDO = 0.32  # bloco "NÃO IDENTIFICADO" (notas 2, 3 e 4)
_ENTRELINHA = 0.30  # conteúdo de 7 pt
_PASSO = 0.645  # distância entre linhas de um bloco (média da tabela 2.4.5)

# Linha de um bloco: campos (rótulo, chave, esq, larg). A 1ª linha começa depois do título.
Linha = Sequence[tuple[str, str, float, float]]
_COLS = (0.30, 5.41, 10.51, 15.62)

_PESSOA_LINHAS: list[Linha] = [
    [
        ("CNPJ / CPF / NIF", "documento", 5.41, 5.09),
        ("Indicador Municipal (Inscrição)", "inscricao", 10.51, 5.09),
        ("Telefone", "telefone", 15.62, 5.09),
    ],
    [
        ("Nome / Nome Empresarial", "nome", 0.30, 10.19),
        ("Município / Sigla UF", "municipio", 10.51, 5.09),
        ("Código IBGE / CEP", "ibge_cep", 15.62, 5.09),
    ],
    [("Endereço", "endereco", 0.30, 10.19), ("E-mail", "email", 10.51, 10.19)],
]
_PRESTADOR_LINHAS: list[Linha] = [
    *_PESSOA_LINHAS,
    [
        ("Simples Nacional na Data de Competência", "simples_nacional", 0.30, 5.09),
        ("Regime de Apuração Tributária pelo SN", "regime_apuracao", 5.41, 15.30),
    ],
]
_DEST_LINHAS: list[Linha] = [
    [("CNPJ / CPF / NIF", "documento", 5.41, 5.09), ("Telefone", "telefone", 15.62, 5.09)],
    *_PESSOA_LINHAS[1:],
]
_SERVICO_LINHA: Linha = [
    ("Código de Tributação Nacional/Municipal", "codigo", 5.41, 5.09),
    ("Código da NBS", "nbs", 10.51, 5.09),
    ("Local da Prestação / Sigla UF / País", "local", 15.62, 5.09),
]
# (linha, pode ser suprimida quando vazia): as marcadas com ** no Anexo I (nota 5).
_ISSQN_LINHAS: list[tuple[Linha, bool]] = [
    (
        [
            ("Tipo de Tributação do ISSQN", "tipo", 5.41, 5.09),
            ("Município / Sigla UF / País de Incidência do ISSQN", "incidencia", 10.51, 10.19),
        ],
        False,
    ),
    (
        [
            ("Regime Especial de Tributação do ISSQN", "regime_especial", 0.30, 5.09),
            ("Tipo de Imunidade do ISSQN", "imunidade", 5.41, 5.09),
            ("Suspensão da Exigibilidade do ISSQN", "suspensao", 10.51, 5.09),
            ("Número Processo Suspensão", "processo", 15.62, 5.09),
        ],
        True,
    ),
    (
        [
            ("Benefício Municipal", "beneficio", 0.30, 5.09),
            ("Cálculo do BM", "calculo_bm", 5.41, 5.09),
            ("Total Deduções/Reduções", "deducoes", 10.51, 5.09),
            ("Desconto Incondicionado", "desconto_incondicionado", 15.62, 5.09),
        ],
        True,
    ),
    (
        [
            ("BC ISSQN", "bc", 0.30, 5.09),
            ("Alíquota Aplicada", "aliquota", 5.41, 5.09),
            ("Retenção do ISSQN", "retencao", 10.51, 5.09),
            ("ISSQN Apurado", "issqn", 15.62, 5.09),
        ],
        False,
    ),
]
_FEDERAL_LINHAS: list[Linha] = [
    [
        ("IRRF", "irrf", 5.41, 5.09),
        ("Contribuição Previdenciária - Retida", "cp", 10.51, 5.09),
        ("Contribuições Sociais - Retidas", "contribuicoes", 15.62, 5.09),
    ],
    [
        ("PIS - Débito Apuração Própria", "pis", 0.30, 5.09),
        ("COFINS - Débito Apuração Própria", "cofins", 5.41, 5.09),
        ("Descrição Contrib. Sociais - Retidas", "descricao", 10.51, 10.19),
    ],
]
_IBSCBS_LINHAS: list[Linha] = [
    [
        ("CST / cClassTrib", "cst", 5.41, 5.09),
        (
            "Indicador de Operação / Código IBGE Incidência / Município Incidência / Sigla UF",
            "indicador",
            10.51,
            10.19,
        ),
    ],
    [
        ("Exclusões e Reduções da Base de Cálculo", "exclusoes", 0.30, 5.09),
        ("Base de Cálculo Após Exclusões e Reduções", "bc", 5.41, 5.09),
        ("Red. Alíquota IBS / Red. Alíquota CBS", "red_aliquota", 10.51, 5.09),
        ("Alíquota - IBS UF / IBS Mun", "aliquota_ibs", 15.62, 5.09),
    ],
    [
        ("Alíq. Efetiva Municipal - IBS", "efetiva_mun", 0.30, 5.09),
        ("Valor Apurado Municipal - IBS", "valor_mun", 5.41, 5.09),
        ("Alíq. Efetiva Estadual - IBS", "efetiva_uf", 10.51, 5.09),
        ("Valor Apurado Estadual - IBS", "valor_uf", 15.62, 5.09),
    ],
    [
        ("Valor Total Apurado - IBS", "total_ibs", 0.30, 5.09),
        ("Alíquota - CBS", "aliquota_cbs", 5.41, 5.09),
        ("Alíquota Efetiva - CBS", "efetiva_cbs", 10.51, 5.09),
        ("Valor Total Apurado - CBS", "total_cbs", 15.62, 5.09),
    ],
]
_TOTAIS_LINHAS: list[Linha] = [
    [
        ("VALOR DA OPERAÇÃO / SERVIÇO", "servico", 5.41, 5.09),
        ("Desconto Incondicionado", "desconto_incondicionado", 10.51, 5.09),
        ("Desconto Condicionado", "desconto_condicionado", 15.62, 5.09),
    ],
    [
        ("Total das Retenções (ISSQN / Federais)", "retencoes", 0.30, 5.09),
        ("VALOR LÍQUIDO DA NFS-e", "liquido", 5.41, 5.09),
        ("Total do IBS/CBS", "ibscbs", 10.51, 5.09),
        ("VALOR LÍQUIDO DA NFS-e + IBS/CBS", "liquido_ibscbs", 15.62, 5.09),
    ],
]
_ROTULOS_GRANDES = {"servico", "liquido", "liquido_ibscbs"}  # caixa alta, como no Anexo I
_DESTAQUE = {"liquido_ibscbs"}  # sombreamento 5% (item 2.2.3)
_VAZIOS = {"-", "Nenhum"}  # o PDF oficial suprime o regime especial "Nenhum"


@dataclass(frozen=True)
class _Fontes:
    titulo: str
    titulo_negrito: str
    conteudo: str


_PASTAS_FONTES = (
    Path("/System/Library/Fonts/Supplemental"),
    Path("/Library/Fonts"),
    Path("C:/Windows/Fonts"),
    Path("/usr/share/fonts/truetype/msttcorefonts"),
)


@cache
def _fontes() -> _Fontes:
    """Arial e Microsoft Sans Serif (item 2.4), se instaladas; senão Helvetica."""

    def achar(*nomes: str) -> Path | None:
        return next((p / n for p in _PASTAS_FONTES for n in nomes if (p / n).is_file()), None)

    arial = achar("Arial.ttf", "arial.ttf")
    arial_bold = achar("Arial Bold.ttf", "arialbd.ttf", "Arial_Bold.ttf")
    ms_sans = achar("Microsoft Sans Serif.ttf", "micross.ttf")
    if not (arial and arial_bold):
        return _Fontes("Helvetica", "Helvetica-Bold", "Helvetica")
    pdfmetrics.registerFont(TTFont("NFS-Arial", str(arial)))
    pdfmetrics.registerFont(TTFont("NFS-Arial-Bold", str(arial_bold)))
    conteudo = "NFS-Arial"
    if ms_sans:
        pdfmetrics.registerFont(TTFont("NFS-MSSansSerif", str(ms_sans)))
        conteudo = "NFS-MSSansSerif"
    return _Fontes("NFS-Arial", "NFS-Arial-Bold", conteudo)


class _Pagina:
    """Primitivas de desenho com coordenadas em cm a partir do canto superior esquerdo."""

    def __init__(self, c: Canvas, fontes: _Fontes) -> None:
        self.c, self.f = c, fontes
        self._altura = A4[1]

    def y(self, sup: float) -> float:
        return float(self._altura - sup * cm)

    def cinza(self, esq: float, sup: float, larg: float, alt: float) -> None:
        self.c.setFillColorRGB(*_CINZA_5)
        self.c.rect(esq * cm, self.y(sup + alt), larg * cm, alt * cm, stroke=0, fill=1)
        self.c.setFillColorRGB(0, 0, 0)

    def linha(self, sup: float) -> None:
        self.c.setLineWidth(0.5)
        self.c.line(_X0 * cm, self.y(sup), (_X0 + _LARGURA) * cm, self.y(sup))

    def caixa(self, esq: float, sup: float, larg: float, alt: float) -> None:
        self.c.setLineWidth(0.5)
        self.c.rect(esq * cm, self.y(sup + alt), larg * cm, alt * cm, stroke=1, fill=0)

    def texto(
        self,
        esq: float,
        base: float,
        texto: str,
        fonte: str,
        tam: float,
        larg: float,
        *,
        centro: bool = False,
    ) -> None:
        cabe = _caber(texto, fonte, tam, larg * cm - 0.16 * cm)
        self.c.setFont(fonte, tam)
        if centro:
            self.c.drawCentredString((esq + larg / 2) * cm, self.y(base), cabe)
        else:
            self.c.drawString((esq + 0.08) * cm, self.y(base), cabe)

    def paragrafo(
        self, esq: float, base: float, texto: str, larg: float, max_linhas: int, tam: float = 7
    ) -> None:
        largura = larg * cm - 0.16 * cm
        for i, trecho in enumerate(_quebrar(texto, self.f.conteudo, tam, largura, max_linhas)):
            self.texto(esq, base + i * _ENTRELINHA * tam / 7, trecho, self.f.conteudo, tam, larg)

    def campo(
        self, rotulo: str, valor: str, esq: float, sup: float, larg: float, *, grande: bool = False
    ) -> None:
        self.texto(esq, sup + 0.22, rotulo, self.f.titulo_negrito, 7 if grande else 6, larg)
        self.texto(esq, sup + 0.50, valor, self.f.conteudo, 7, larg)

    def titulo_bloco(self, titulo: str, sup: float, alt: float = 0.63) -> None:
        self.cinza(_X0, sup, 5.09, alt)
        self.texto(_X0, sup + min(0.38, alt - 0.1), titulo, self.f.titulo_negrito, 7, 5.09)

    def bloco(
        self,
        titulo: str,
        sup: float,
        linhas: Sequence[Linha],
        valores: Mapping[str, str],
        *,
        passo: float = _PASSO,
        alt_linha: float = 0.63,
    ) -> float:
        """Desenha o bloco e devolve onde começa o próximo."""
        self.linha(sup)
        self.titulo_bloco(titulo, sup)
        for i, linha in enumerate(linhas):
            topo = sup + i * passo
            for rotulo, chave, esq, larg in linha:
                if chave in _DESTAQUE:
                    self.cinza(esq, topo, larg, alt_linha)
                self.campo(
                    rotulo,
                    valores.get(chave, "-"),
                    esq,
                    topo,
                    larg,
                    grande=chave in _ROTULOS_GRANDES,
                )
        return sup + len(linhas) * passo

    def suprimido(self, texto: str, sup: float) -> float:
        self.linha(sup)
        self.texto(_X0, sup + 0.23, texto, self.f.conteudo, 7, _LARGURA, centro=True)
        return sup + _ALTURA_SUPRIMIDO


def _caber(texto: str, fonte: str, tam: float, largura: float) -> str:
    if pdfmetrics.stringWidth(texto, fonte, tam) <= largura:
        return texto
    while texto and pdfmetrics.stringWidth(texto + "...", fonte, tam) > largura:
        texto = texto[:-1]
    return texto.rstrip() + "..."


def _quebrar(texto: str, fonte: str, tam: float, largura: float, max_linhas: int) -> list[str]:
    linhas: list[str] = []
    for paragrafo in texto.splitlines() or [""]:
        atual = ""
        for palavra in paragrafo.split():
            tentativa = f"{atual} {palavra}".strip()
            if pdfmetrics.stringWidth(tentativa, fonte, tam) <= largura or not atual:
                atual = tentativa
            else:
                linhas.append(atual)
                atual = palavra
        linhas.append(atual)
    if len(linhas) > max_linhas:
        ultima = linhas[max_linhas - 1]
        while ultima and pdfmetrics.stringWidth(ultima + "...", fonte, tam) > largura:
            ultima = ultima[:-1]
        linhas = [*linhas[: max_linhas - 1], ultima.rstrip() + "..."]
    return linhas


def linhas_issqn_impressas(issqn: Mapping[str, str]) -> list[Linha]:
    """Linhas do bloco ISSQN que vão para o PDF: as marcadas com ** no Anexo I saem quando
    todos os campos estão vazios (nota 5); regime especial "Nenhum" conta como vazio."""
    return [
        linha
        for linha, suprimivel in _ISSQN_LINHAS
        if not (suprimivel and all(issqn.get(k, "-") in _VAZIOS for _, k, _, _ in linha))
    ]


def gerar_danfse(xml_nfse: str | bytes, situacao: Situacao = "normal") -> bytes:
    """PDF do DANFSe a partir do XML autorizado da NFS-e."""
    return desenhar(montar(xml_nfse), situacao)


def desenhar(d: Danfse, situacao: Situacao = "normal") -> bytes:
    saida = io.BytesIO()
    c = Canvas(saida, pagesize=A4, pageCompression=1)
    c.setTitle(f"DANFSe {d.chave}")
    c.setAuthor("notinha")
    p = _Pagina(c, _fontes())
    c.setLineWidth(1)
    c.rect(0.2 * cm, 0.2 * cm, A4[0] - 0.4 * cm, A4[1] - 0.4 * cm, stroke=1, fill=0)
    if situacao != "normal":  # antes do conteúdo, para o texto continuar legível por cima
        _marca_dagua(p, "CANCELADA" if situacao == "cancelada" else "SUBSTITUÍDA")

    _cabecalho(p, d)
    _dados_nfse(p, d)

    sup = p.bloco(
        "PRESTADOR / FORNECEDOR",
        4.34,
        _PRESTADOR_LINHAS,
        {
            **dataclasses.asdict(d.prestador),
            "simples_nacional": d.simples_nacional,
            "regime_apuracao": d.regime_apuracao,
        },
    )
    for titulo, pessoa, linhas, faltando in (
        ("TOMADOR / ADQUIRENTE", d.tomador, _PESSOA_LINHAS, "TOMADOR/ADQUIRENTE"),
        ("DESTINATÁRIO DA OPERAÇÃO", d.destinatario, _DEST_LINHAS, "DESTINATÁRIO"),
        ("INTERMEDIÁRIO DA OPERAÇÃO", d.intermediario, _PESSOA_LINHAS, "INTERMEDIÁRIO"),
    ):
        if isinstance(pessoa, Pessoa):
            sup = p.bloco(titulo, sup, linhas, dataclasses.asdict(pessoa))
        elif pessoa == "proprio_tomador":
            sup = p.suprimido("O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE DA OPERAÇÃO", sup)
        else:
            sup = p.suprimido(f"{faltando} DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e", sup)

    linhas_issqn = linhas_issqn_impressas(d.issqn) if d.issqn is not None else []
    linhas_federal = _FEDERAL_LINHAS if d.federal_pis_cofins else _FEDERAL_LINHAS[:1]
    # Altura de tudo o que vem abaixo da descrição, para saber quanto ela pode crescer.
    abaixo = (
        (len(linhas_issqn) * _PASSO if linhas_issqn else _ALTURA_SUPRIMIDO)
        + len(linhas_federal) * _PASSO
        + len(_IBSCBS_LINHAS) * _PASSO
        + 2 * 0.69
    )
    largura_util = _LARGURA * cm - 0.16 * cm
    precisa = len(_quebrar(d.servico["descricao"], p.f.conteudo, 7, largura_util, 10_000))
    info_min = 0.41 + 3 * _ENTRELINHA + 0.2  # título + 3 linhas de Informações Complementares
    desc_max = _CANHOTO - info_min - abaixo - (sup + 1.05)
    desc_alt = max(0.63, min(0.58 + (precisa - 1) * _ENTRELINHA + 0.12, desc_max))

    # SERVIÇO PRESTADO: a descrição só cresce o que o texto precisa (como o PDF oficial).
    p.linha(sup)
    p.titulo_bloco("SERVIÇO PRESTADO", sup)
    for rotulo, chave, esq, larg in _SERVICO_LINHA:
        p.campo(rotulo, d.servico[chave], esq, sup, larg)
    p.texto(_X0, sup + 0.95, d.servico["descricao_tributacao"], p.f.conteudo, 7, _LARGURA)
    p.texto(_X0, sup + 1.05 + 0.22, "Descrição do Serviço", p.f.titulo_negrito, 6, _LARGURA)
    linhas_desc = max(1, int((desc_alt - 0.58) / _ENTRELINHA) + 1)
    p.paragrafo(_X0, sup + 1.05 + 0.50, d.servico["descricao"], _LARGURA, linhas_desc)
    sup += 1.05 + desc_alt

    if d.issqn is not None:
        sup = p.bloco("TRIBUTAÇÃO MUNICIPAL (ISSQN)", sup, linhas_issqn, d.issqn)
    else:
        sup = p.suprimido("TRIBUTAÇÃO MUNICIPAL (ISSQN) - OPERAÇÃO NÃO SUJEITA AO ISSQN", sup)
    sup = p.bloco("TRIBUTAÇÃO FEDERAL (EXCETO CBS)", sup, linhas_federal, d.federal)
    sup = p.bloco("TRIBUTAÇÃO IBS/CBS", sup, _IBSCBS_LINHAS, d.ibscbs)
    sup = p.bloco("VALOR TOTAL DA NFS-e", sup, _TOTAIS_LINHAS, d.totais, passo=0.69, alt_linha=0.67)

    _informacoes_complementares(p, d, sup)
    _canhoto(p, d)
    c.showPage()
    c.save()
    return saida.getvalue()


def _informacoes_complementares(p: _Pagina, d: Danfse, sup: float) -> None:
    """Do fim dos valores até o canhoto. Corta as informações, nunca a linha dos totais."""
    p.linha(sup)
    p.titulo_bloco("INFORMAÇÕES COMPLEMENTARES", sup, 0.39)
    largura = _LARGURA * cm - 0.16 * cm
    cabem = max(1, int((_CANHOTO - sup - 0.41 - 0.30) / _ENTRELINHA))
    totais = _quebrar(d.totais_aproximados, p.f.conteudo, 7, largura, 10_000)
    info = (
        _quebrar(d.informacoes, p.f.conteudo, 7, largura, max(1, cabem - len(totais) - 1))
        if d.informacoes
        else []
    )
    # Como no PDF oficial, uma linha em branco antes do texto.
    for i, trecho in enumerate([*info, *totais][:cabem]):
        base = sup + 0.41 + 0.25 + (i + 1) * _ENTRELINHA
        p.texto(_X0, base, trecho, p.f.conteudo, 7, _LARGURA)


def _canhoto(p: _Pagina, d: Danfse) -> None:
    alt = 0.67
    t, n = p.f.titulo_negrito, p.f.conteudo
    for rotulo, valor, esq, larg in (
        ("DATA CIENTIFICAÇÃO:", "", 0.30, 5.11),
        ("IDENTIFICAÇÃO E ASSINATURA", "", 5.41, 5.10),
        ("N° NFS-e / CHAVE NFS-e", f"{d.dados_nfse['numero']} / {d.chave}", 10.51, 10.19),
    ):
        p.caixa(esq, _CANHOTO, larg, alt)
        p.texto(esq, _CANHOTO + 0.25, rotulo, t, 7, larg)
        if valor:
            p.texto(esq, _CANHOTO + 0.55, valor, n, 7, larg)


def _cabecalho(p: _Pagina, d: Danfse) -> None:
    p.cinza(_X0, 0.30, _LARGURA, 1.16)
    _logo(p)
    centro = [("DANFSe v2.0", (0, 0, 0)), ("Documento Auxiliar da NFS-e", (0, 0, 0))]
    if d.homologacao:
        centro.append(("NFS-e SEM VALIDADE JURÍDICA", _VERMELHO))
    topo = 0.68 if d.homologacao else 0.86
    for i, (texto, cor) in enumerate(centro):
        p.c.setFillColorRGB(*cor)
        p.texto(5.41, topo + i * 0.36, texto, p.f.titulo_negrito, 9, 10.19, centro=True)
    p.c.setFillColorRGB(0, 0, 0)
    if d.municipio_cabecalho:
        p.texto(15.62, 0.68, d.municipio_cabecalho, p.f.conteudo, 8, 5.09)
    p.texto(15.62, 1.00, d.ambiente_gerador, p.f.conteudo, 6, 5.09)
    p.texto(15.62, 1.25, d.tipo_ambiente, p.f.conteudo, 6, 5.09)


def _logo(p: _Pagina) -> None:
    caminho = resources.files("notinha").joinpath("recursos/logo-nfse.png")
    if caminho.is_file():
        with resources.as_file(caminho) as arquivo:
            p.c.drawImage(
                ImageReader(str(arquivo)),
                0.49 * cm,
                p.y(0.44 + 0.85),
                4.00 * cm,
                0.85 * cm,
                preserveAspectRatio=True,
                anchor="w",
                mask="auto",
            )
        return
    # Sem o arquivo oficial: identificação em texto no lugar da logomarca.
    p.c.setFillColorRGB(0.28, 0.55, 0.33)
    p.c.setFont(p.f.titulo_negrito, 18)
    p.c.drawString(0.55 * cm, p.y(1.05), "NFS-e")
    p.c.setFillColorRGB(0, 0, 0)
    p.texto(2.45, 0.78, "Nota Fiscal de", p.f.titulo, 6, 2.0)
    p.texto(2.45, 1.02, "Serviço Eletrônica", p.f.titulo, 6, 2.0)


def _dados_nfse(p: _Pagina, d: Danfse) -> None:
    p.linha(1.48)
    t, n = p.f.titulo_negrito, p.f.conteudo
    p.texto(_X0, 1.48 + 0.25, "CHAVE DE ACESSO DA NFS-e", t, 7, 15.30)
    p.texto(_X0, 1.48 + 0.60, d.chave or "-", n, 7, 15.30)
    p.cinza(_X0, 3.65, 5.09, 0.67)  # "Emitente da NFS-e" (item 2.2.3)
    grade = (
        (2.27, (("NÚMERO DA NFS-e", "numero"), ("COMPETÊNCIA DA NFS-e", "competencia"),
                ("DATA E HORA DA EMISSÃO DA NFS-e", "emissao_nfse"))),
        (2.96, (("NÚMERO DA DPS", "numero_dps"), ("SÉRIE DA DPS", "serie_dps"),
                ("DATA E HORA DA EMISSÃO DA DPS", "emissao_dps"))),
        (3.65, (("EMITENTE DA NFS-e", "emitente"), ("SITUAÇÃO DA NFS-e", "situacao"),
                ("FINALIDADE", "finalidade"))),
    )  # fmt: skip
    for sup, campos in grade:
        for (rotulo, chave), esq in zip(campos, _COLS, strict=False):
            p.texto(esq, sup + 0.25, rotulo, t, 7, 5.09)
            p.texto(esq, sup + 0.55, d.dados_nfse[chave], n, 7, 5.09)
    _qr(p, d.chave)
    p.paragrafo(15.80, 3.36 + 0.18, TEXTO_QR, 4.72, 3, tam=6)


def _qr(p: _Pagina, chave: str) -> None:
    lado = 1.52 * cm  # mínimo da NT (item 2.4.3)
    widget = QrCodeWidget(URL_CONSULTA + chave, barLevel="M", barBorder=0)
    x0, y0, x1, y1 = widget.getBounds()
    desenho = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    desenho.add(widget)
    renderPDF.draw(desenho, p.c, 17.48 * cm, p.y(1.67 + 1.52))


def _marca_dagua(p: _Pagina, texto: str) -> None:
    c = p.c
    c.saveState()
    c.setFillColorRGB(*_CINZA_K35)
    c.setFont(p.f.titulo, 72)  # mínimo de 50 pt (item 2.5)
    c.translate(A4[0] / 2, A4[1] / 2)
    c.rotate(55)
    c.drawCentredString(0, -24, texto)
    c.restoreState()
