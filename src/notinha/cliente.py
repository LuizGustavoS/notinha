"""Clientes HTTP da Sefin Nacional e da API de Parâmetros Municipais (ADN).

Só falam HTTP: não decidem numeração nem guardam nada.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from .erros import (
    EmissaoIndeterminada,
    ErroComunicacao,
    EventoIndeterminado,
    MensagemSefin,
    RejeicaoSefin,
    ValidacaoError,
)
from .transporte import gzip_b64, ungzip_b64


@dataclass(frozen=True)
class RetornoEmissao:
    chave_acesso: str
    xml_nfse: str | None
    alertas: list[MensagemSefin]
    bruto: dict[str, Any]


@dataclass(frozen=True)
class RetornoEvento:
    xml_evento: str | None
    bruto: dict[str, Any]


class ClienteSefin:
    def __init__(self, sessao: requests.Session, url_base: str, timeout: int = 60) -> None:
        self._s = sessao
        self._url = url_base.rstrip("/")
        self._timeout = timeout

    def emitir(self, id_dps: str, dps_assinada: bytes) -> RetornoEmissao:
        """POST /nfse. Em qualquer dúvida sobre o resultado, levanta EmissaoIndeterminada."""
        try:
            r = self._s.post(
                f"{self._url}/nfse",
                json={"dpsXmlGZipB64": gzip_b64(dps_assinada)},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise EmissaoIndeterminada(id_dps, f"{type(exc).__name__}: {exc}") from exc

        if r.status_code >= 500:
            raise EmissaoIndeterminada(id_dps, f"HTTP {r.status_code}: {r.text[:300]}")
        corpo = _json(r)
        if r.status_code >= 400:
            raise RejeicaoSefin(r.status_code, _mensagens(corpo, "erros"), r.text)

        chave = corpo.get("chaveAcesso")
        if not chave:
            raise EmissaoIndeterminada(id_dps, f"Resposta sem chaveAcesso: {r.text[:300]}")
        xml = corpo.get("nfseXmlGZipB64")
        return RetornoEmissao(
            chave_acesso=chave,
            xml_nfse=ungzip_b64(xml).decode("utf-8") if xml else None,
            alertas=_mensagens(corpo, "alertas"),
            bruto=corpo,
        )

    def existe_dps(self, id_dps: str) -> bool:
        """HEAD /dps/{id}: a DPS já virou NFS-e?"""
        r = self._req("HEAD", f"/dps/{id_dps}")
        if r.status_code == 200:
            return True
        if r.status_code == 404:
            return False
        raise ErroComunicacao(r.text[:300], r.status_code)

    def chave_por_dps(self, id_dps: str) -> str | None:
        """GET /dps/{id}: chave de acesso da NFS-e gerada a partir desta DPS."""
        r = self._req("GET", f"/dps/{id_dps}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise ErroComunicacao(r.text[:300], r.status_code)
        chave = _json(r).get("chaveAcesso")
        return str(chave) if chave else None

    def consultar_nfse(self, chave_acesso: str) -> dict[str, Any]:
        r = self._req("GET", f"/nfse/{chave_acesso}")
        if r.status_code >= 400:
            raise ErroComunicacao(r.text[:300], r.status_code)
        corpo = _json(r)
        xml = corpo.get("nfseXmlGZipB64")
        if xml:
            corpo["xml_nfse"] = ungzip_b64(xml).decode("utf-8")
        return corpo

    def registrar_evento(self, chave: str, pedido_assinado: bytes) -> RetornoEvento:
        """POST /nfse/{chave}/eventos. Sem resposta conclusiva, levanta EventoIndeterminado.

        Como o POST de emissão, nunca é repetido automaticamente (sessão com max_retries=0).
        """
        try:
            r = self._s.post(
                f"{self._url}/nfse/{chave}/eventos",
                json={"pedidoRegistroEventoXmlGZipB64": gzip_b64(pedido_assinado)},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise EventoIndeterminado(chave, f"{type(exc).__name__}: {exc}") from exc
        if r.status_code >= 500:
            raise EventoIndeterminado(chave, f"HTTP {r.status_code}: {r.text[:300]}")
        corpo = _json(r)
        if r.status_code >= 400:
            raise RejeicaoSefin(r.status_code, _mensagens(corpo, "erros"), r.text)
        return RetornoEvento(xml_evento=_xml_do_corpo(corpo), bruto=corpo)

    def consultar_evento(
        self, chave: str, codigo_evento: str, n_seq: int = 1
    ) -> RetornoEvento | None:
        """GET /nfse/{chave}/eventos/{tipo}/{nSeq}. None: o evento não existe (404).

        Resposta 200 sem o XML do evento vira ErroComunicacao: quem chama decide coisas como
        "já está cancelada" a partir disto, e não pode concluir isso de uma resposta vazia.
        """
        r = self._req("GET", f"/nfse/{chave}/eventos/{codigo_evento}/{n_seq}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise ErroComunicacao(r.text[:300], r.status_code)
        corpo = _json(r)
        xml = _xml_do_corpo(corpo)
        if not xml:
            raise ErroComunicacao(f"Resposta sem XML do evento: {r.text[:300]}", r.status_code)
        return RetornoEvento(xml_evento=xml, bruto=corpo)

    # TODO: substituição (DPS com grupo subst + evento e105102)

    def _req(self, metodo: str, caminho: str) -> requests.Response:
        try:
            return self._s.request(metodo, f"{self._url}{caminho}", timeout=self._timeout)
        except requests.RequestException as exc:
            raise ErroComunicacao(f"{type(exc).__name__}: {exc}") from exc


@dataclass(frozen=True)
class Convenio:
    """Convênio do município num ambiente: GET /parametrizacao/{cMun}/convenio."""

    ativo: bool  # False: 404, o município não tem convênio ativo NESTE ambiente
    parametros: dict[str, Any]  # parametrosConvenio como veio (1 = sim, 0 = não)
    mensagem: str | None

    @property
    def aderente_emissor_nacional(self) -> bool | None:
        """O que a regra E0039 confere para aceitar DPS pela API da Sefin (exceto MEI).

        None: o campo não veio ou trouxe um valor fora de 0/1 (o -1 aparece no swagger sem
        significado documentado).
        """
        valor = self.parametros.get("aderenteEmissorNacional")
        if valor is True or valor == 1:
            return True
        if valor is False or valor == 0:
            return False
        return None


@dataclass(frozen=True)
class Aliquota:
    """Uma vigência de alíquota do ISSQN, como a API devolve (percentual, ex.: 2.00)."""

    percentual: Decimal | None
    incidencia: str | None
    inicio: str | None  # vem com horário e sem fuso
    fim: str | None  # None: vigência aberta


_SERVICO_COMPLETO = re.compile(r"\d{2}\.\d{2}\.\d{2}\.\d{3}")


def codigo_servico_completo(codigo: str) -> str:
    """Código no formato da API: II.SS.DD.CCC (cTribNac + complemento municipal).

    Aceita o cTribNac de 6 dígitos (complemento 000), os 9 dígitos ou o formato pronto. A API
    recusa com 400 qualquer grafia sem os pontos.
    """
    c = codigo.strip()
    if _SERVICO_COMPLETO.fullmatch(c):
        return c
    if re.fullmatch(r"\d{6}", c):
        c += "000"
    if not re.fullmatch(r"\d{9}", c):
        raise ValidacaoError(f"Código de serviço inválido: {codigo!r} (use o cTribNac, 6 dígitos).")
    return f"{c[0:2]}.{c[2:4]}.{c[4:6]}.{c[6:9]}"


class ClienteParametrizacao:
    """API de Parâmetros Municipais do ADN. Só consulta (GET), com o mesmo certificado em mTLS.

    Formato das respostas: o swagger declara os tipos, não os formatos. O tratamento aqui segue
    o que foi conferido no serviço real (projeto nfse-emissor-go, docs/convenio-municipal.md,
    30/09/2026). O convênio foi conferido também aqui, com o certificado real, nos dois
    ambientes em 23/11/2026: mesmos campos. A alíquota ainda não.
    TODO: guardar respostas reais em tests/fixtures/.
    """

    def __init__(self, sessao: requests.Session, url_adn: str, timeout: int = 60) -> None:
        self._s = sessao
        self._url = f"{url_adn.rstrip('/')}/parametrizacao"
        self._timeout = timeout

    def convenio(self, municipio_ibge: str) -> Convenio:
        r = self._get(f"/{municipio_ibge}/convenio")
        corpo = _json(r)
        mensagem = _texto(corpo.get("mensagem"))
        if r.status_code == 404:
            return Convenio(ativo=False, parametros={}, mensagem=mensagem)
        if r.status_code >= 400:
            raise ErroComunicacao(_motivo(r, corpo), r.status_code)
        parametros = corpo.get("parametrosConvenio")
        return Convenio(
            ativo=isinstance(parametros, dict),
            parametros=parametros if isinstance(parametros, dict) else {},
            mensagem=mensagem,
        )

    def aliquotas(
        self, municipio_ibge: str, codigo_servico: str, competencia: date
    ) -> tuple[list[Aliquota], str | None]:
        """Alíquota vigente na competência. Lista vazia: o município não tem dado (404)."""
        servico = codigo_servico_completo(codigo_servico)
        r = self._get(f"/{municipio_ibge}/{servico}/{competencia.isoformat()}/aliquota")
        corpo = _json(r)
        mensagem = _texto(corpo.get("mensagem"))
        if r.status_code == 404:
            return [], mensagem
        if r.status_code >= 400:
            raise ErroComunicacao(_motivo(r, corpo), r.status_code)
        mapa = corpo.get("aliquotas")
        if not isinstance(mapa, dict):
            return [], mensagem
        itens = mapa.get(servico)
        if not isinstance(itens, list):  # chave diferente do pedido: junta o que vier
            itens = [i for v in mapa.values() if isinstance(v, list) for i in v]
        return [_aliquota(i) for i in itens if isinstance(i, dict)], mensagem

    def _get(self, caminho: str) -> requests.Response:
        return _get_adn(self._s, f"{self._url}{caminho}", self._timeout)


def _get_adn(
    sessao: requests.Session,
    url: str,
    timeout: int,
    params: dict[str, str] | None = None,
) -> requests.Response:
    """GET no ADN, com uma segunda tentativa se o handshake falhar.

    O ADN recusa com frequência o PRIMEIRO handshake TLS mesmo com certificado válido. É GET,
    então repetir uma vez é seguro (a regra 4 vale só para o POST de emissão).
    """
    try:
        return sessao.get(url, params=params, timeout=timeout)
    except requests.ConnectionError:
        pass
    except requests.RequestException as exc:
        raise ErroComunicacao(f"{type(exc).__name__}: {exc}") from exc
    try:
        return sessao.get(url, params=params, timeout=timeout)
    except requests.RequestException as exc:
        raise ErroComunicacao(f"{type(exc).__name__}: {exc}") from exc


@dataclass(frozen=True)
class DocumentoDistribuido:
    nsu: int
    chave: str | None
    tipo: str | None  # TipoDocumento do ADN (ex.: NFSE, EVENTO), só informativo
    xml: bytes | None  # já descompactado


@dataclass(frozen=True)
class LoteDistribuicao:
    status: str | None
    documentos: list[DocumentoDistribuido]


class ClienteDistribuicao:
    """Distribuição de documentos do ADN: GET /contribuintes/DFe/{NSU}?lote=true&cnpjConsulta=.

    Devolve, em lotes, tudo o que envolve o CNPJ: notas emitidas (inclusive pelo Emissor Web),
    notas recebidas e eventos. Só leitura, com o mesmo certificado em mTLS.

    Formato da resposta (StatusProcessamento, LoteDFe com NSU, ChaveAcesso, TipoDocumento e
    ArquivoXml em gzip+base64) segundo projetos que já usam a API; o swagger oficial só abre
    com certificado. Os nomes são lidos sem diferenciar maiúsculas. Desde 03/11/2026 o
    cnpjConsulta é obrigatório (sem ele: 400, REJEICAO).
    TODO: guardar uma resposta real (sem dados sensíveis) em tests/fixtures/.
    """

    def __init__(self, sessao: requests.Session, url_adn: str, timeout: int = 60) -> None:
        self._s = sessao
        self._url = url_adn.rstrip("/")
        self._timeout = timeout

    def lote(self, nsu: int, cnpj: str) -> LoteDistribuicao:
        r = _get_adn(
            self._s,
            f"{self._url}/contribuintes/DFe/{nsu}",
            self._timeout,
            params={"lote": "true", "cnpjConsulta": cnpj},
        )
        corpo = _json(r)
        status = _campo(corpo, "StatusProcessamento")
        if r.status_code == 404:  # nenhum documento a partir deste NSU
            return LoteDistribuicao(status=_texto(status), documentos=[])
        if r.status_code >= 400:
            erros = _campo(corpo, "Erros")
            detalhe = "; ".join(map(str, _mensagens({"erros": erros}, "erros"))) if erros else ""
            raise ErroComunicacao(
                f"ADN recusou a consulta ({status or 'sem status'}): {detalhe or r.text[:300]}",
                r.status_code,
            )
        itens = _campo(corpo, "LoteDFe") or []
        documentos = [
            _documento(item) for item in itens if isinstance(item, dict) and _campo(item, "NSU")
        ]
        return LoteDistribuicao(status=_texto(status), documentos=documentos)


def _documento(item: dict[str, Any]) -> DocumentoDistribuido:
    arquivo = _campo(item, "ArquivoXml")
    xml: bytes | None = None
    if isinstance(arquivo, str) and arquivo:
        try:
            xml = ungzip_b64(arquivo)
        except ValueError:  # base64 malformado: o documento vira aviso na sincronização
            xml = None
    return DocumentoDistribuido(
        nsu=int(_campo(item, "NSU")),
        chave=_texto(_campo(item, "ChaveAcesso")),
        tipo=_texto(_campo(item, "TipoDocumento")),
        xml=xml,
    )


def _campo(dados: dict[str, Any], nome: str) -> Any:
    """Valor do campo sem diferenciar maiúsculas (a API mistura PascalCase e camelCase)."""
    alvo = nome.lower()
    return next((v for k, v in dados.items() if str(k).lower() == alvo), None)


def _aliquota(item: dict[str, Any]) -> Aliquota:
    # Só os campos de cada alíquota vêm em PascalCase; aceitar camelCase também.
    bruto = item.get("Aliq", item.get("aliq"))
    try:
        percentual = Decimal(str(bruto)) if bruto is not None else None
    except InvalidOperation:
        percentual = None
    return Aliquota(
        percentual=percentual,
        incidencia=_texto(item.get("Incidencia", item.get("incidencia"))),
        inicio=_texto(item.get("DtIni", item.get("dtIni"))),
        fim=_texto(item.get("DtFim", item.get("dtFim"))),
    )


def _xml_do_corpo(corpo: dict[str, Any]) -> str | None:
    """XML compactado de uma resposta de evento.

    O nome do campo não está confirmado (provavelmente eventoXmlGZipB64): pega o primeiro campo
    terminado em XmlGZipB64. TODO: fixar o nome com uma resposta real em tests/fixtures/.
    """
    for chave, valor in corpo.items():
        if str(chave).endswith("XmlGZipB64") and isinstance(valor, str) and valor:
            try:
                return ungzip_b64(valor).decode("utf-8")
            except ValueError:  # base64 ou utf-8 malformado
                return None
    return None


def _texto(valor: Any) -> str | None:
    return None if valor is None else str(valor)


def _motivo(r: requests.Response, corpo: dict[str, Any]) -> str:
    return str(corpo.get("mensagem") or corpo.get("title") or r.text[:300])


def _json(r: requests.Response) -> dict[str, Any]:
    try:
        dados = r.json()
    except ValueError:
        return {}
    return dados if isinstance(dados, dict) else {}


def _mensagens(corpo: dict[str, Any], chave: str) -> list[MensagemSefin]:
    # A API varia a capitalização entre endpoints; aceitar as duas.
    # TODO: confirmar o formato real em homologação e salvar exemplos em tests/fixtures.
    itens = corpo.get(chave) or corpo.get(chave.capitalize()) or []
    if isinstance(itens, dict):
        itens = [itens]
    return [
        MensagemSefin(
            codigo=i.get("codigo") or i.get("Codigo"),
            descricao=i.get("descricao") or i.get("Descricao"),
            complemento=i.get("complemento") or i.get("Complemento"),
        )
        for i in itens
        if isinstance(i, dict)
    ]
