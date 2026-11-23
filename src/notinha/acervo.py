"""Acervo de notas: guarda no banco local as NFS-e e os eventos, venham de onde vierem.

Três portas de entrada, todas passando por `Acervo.guardar`:
- emissão por este sistema (`servico.Emissor`);
- sincronização com a distribuição do ADN (`sincronizar`), que traz também as notas do
  Emissor Web e as recebidas (em que a empresa é tomadora);
- importação de XMLs baixados à mão (`notinha importar`).

Nada aqui apaga nota: o acervo só cresce e muda de situação (cancelada/substituída).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Literal

from lxml import etree

from .assinatura import NS_NFSE
from .cliente import ClienteDistribuicao
from .erros import NfsError
from .registro import Papel, Registro, SituacaoNfse, TipoXml

_NS = {"n": NS_NFSE}

# Eventos que mudam a situação da nota no acervo. Os demais (confirmações, manifestações)
# são ignorados.
_SITUACAO_POR_EVENTO: dict[str, SituacaoNfse] = {
    "e101101": "cancelada",  # cancelamento
    "e105104": "cancelada",  # cancelamento deferido por análise fiscal
    "e105102": "substituida",  # cancelamento por substituição
}

Resultado = Literal["nova", "atualizada", "evento", "evento_sem_nota", "ignorado"]


class AcervoError(NfsError):
    """XML que não dá para ler como NFS-e ou evento."""


@dataclass(frozen=True)
class ResumoNFSe:
    chave: str
    ambiente: str  # producao | homologacao
    id_dps: str | None
    dados: dict[str, str | None]  # colunas da tabela nfse

    @property
    def emitente_doc(self) -> str | None:
        return self.dados.get("emitente_doc")


@dataclass(frozen=True)
class EventoNFSe:
    chave: str
    codigo: str  # ex.: e101101
    situacao: SituacaoNfse


def _raiz(xml: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    try:
        return etree.fromstring(xml, parser)
    except etree.XMLSyntaxError as exc:
        raise AcervoError(f"XML inválido: {exc}") from exc


def _t(base: etree._Element, caminho: str) -> str | None:
    valor = base.findtext(caminho, namespaces=_NS)
    return " ".join(valor.split()) if valor and valor.strip() else None


def tipo_documento(xml: bytes) -> Literal["nfse", "evento", "outro"]:
    nome = etree.QName(_raiz(xml)).localname
    return "nfse" if nome == "NFSe" else "evento" if nome == "evento" else "outro"


def resumo_nfse(xml: bytes) -> ResumoNFSe:
    raiz = _raiz(xml)
    inf = raiz.find("n:infNFSe", _NS)
    dps = inf.find("n:DPS/n:infDPS", _NS) if inf is not None else None
    if inf is None or dps is None:
        raise AcervoError("O XML não é de uma NFS-e autorizada (faltam infNFSe ou a DPS).")
    chave = (inf.get("Id") or "").removeprefix("NFS")
    if not chave:
        raise AcervoError("NFS-e sem chave de acesso (atributo Id).")
    toma = "n:toma"
    return ResumoNFSe(
        chave=chave,
        ambiente="homologacao" if _t(dps, "n:tpAmb") == "2" else "producao",
        id_dps=dps.get("Id"),
        dados={
            "numero": _t(inf, "n:nNFSe"),
            "competencia": _t(dps, "n:dCompet"),
            "emitida_em": _t(inf, "n:dhProc"),
            "emitente_doc": _t(inf, "n:emit/n:CNPJ") or _t(inf, "n:emit/n:CPF"),
            "emitente_nome": _t(inf, "n:emit/n:xNome"),
            "tomador_doc": (
                _t(dps, f"{toma}/n:CNPJ") or _t(dps, f"{toma}/n:CPF") or _t(dps, f"{toma}/n:NIF")
            ),
            "tomador_nome": _t(dps, f"{toma}/n:xNome"),
            "valor_servico": _t(dps, "n:valores/n:vServPrest/n:vServ"),
            "valor_liquido": _t(inf, "n:valores/n:vLiq"),
        },
    )


def ler_evento(xml: bytes) -> EventoNFSe | None:
    """O evento de cancelamento/substituição que o XML traz, ou None se for outro evento."""
    raiz = _raiz(xml)
    chave = _t(raiz, ".//n:chNFSe")
    if not chave:
        return None
    for codigo, situacao in _SITUACAO_POR_EVENTO.items():
        if raiz.find(f".//n:{codigo}", _NS) is not None:
            return EventoNFSe(chave=chave, codigo=codigo, situacao=situacao)
    return None


class Acervo:
    def __init__(self, registro: Registro, cnpj: str) -> None:
        self.registro = registro
        self.cnpj = cnpj

    def guardar(self, xml: bytes | str, nsu: int | None = None) -> Resultado:
        """Grava o XML em dados/xml/ e a nota (ou a mudança de situação) no banco."""
        dados = xml.encode("utf-8") if isinstance(xml, str) else xml
        tipo = tipo_documento(dados)
        if tipo == "nfse":
            r = resumo_nfse(dados)
            papel: Papel = "emitida" if r.emitente_doc == self.cnpj else "recebida"
            # Nota emitida por este sistema: o XML fica com o nome da DPS e entra na linha dela.
            nossa = r.id_dps is not None and self.registro.obter(r.id_dps) is not None
            identificador = r.id_dps if nossa and r.id_dps else r.chave
            mes = (r.dados.get("emitida_em") or r.dados.get("competencia") or "")[:7] or None
            caminho = self.registro.salvar_xml(identificador, "nfse", dados, mes=mes)
            existia = self.registro.guardar_nfse(
                chave=r.chave,
                ambiente=r.ambiente,
                papel=papel,
                id_dps=r.id_dps,
                dados=r.dados,
                xml=str(caminho.relative_to(self.registro.dados_dir)),
                nsu=nsu,
            )
            return "atualizada" if existia else "nova"
        if tipo == "evento":
            ev = ler_evento(dados)
            if ev is None:
                return "ignorado"
            linha = self.registro.por_chave(ev.chave)
            identificador = linha.id_dps if linha else ev.chave
            tipo_xml: TipoXml = "cancelamento" if ev.situacao == "cancelada" else "substituicao"
            self.registro.salvar_xml(identificador, tipo_xml, dados)
            return (
                "evento"
                if self.registro.marcar_situacao(ev.chave, ev.situacao)
                else ("evento_sem_nota")
            )
        return "ignorado"


@dataclass
class ResultadoSincronizacao:
    lotes: int = 0
    novas: int = 0
    atualizadas: int = 0
    eventos: int = 0
    ignorados: int = 0
    ultimo_nsu: int = 0
    avisos: list[str] = field(default_factory=list)


def sincronizar(
    cliente: ClienteDistribuicao,
    acervo: Acervo,
    ambiente: str,
    *,
    pausa: float = 1.0,
    max_lotes: int = 500,
) -> ResultadoSincronizacao:
    """Lê a distribuição do ADN a partir do último NSU guardado, lote a lote, até o fim.

    O NSU é gravado a cada documento: dá para interromper e continuar depois sem perder nem
    repetir nada. A pausa entre lotes evita bater no limite de requisições do ADN.
    """
    registro, cnpj = acervo.registro, acervo.cnpj
    nsu = registro.ultimo_nsu(ambiente, cnpj)
    res = ResultadoSincronizacao(ultimo_nsu=nsu)
    for i in range(max_lotes):
        if i:
            time.sleep(pausa)
        lote = cliente.lote(nsu, cnpj)
        # Documentos já vistos são pulados: a API pode devolver o próprio NSU pedido.
        novos = sorted((d for d in lote.documentos if d.nsu > nsu), key=lambda d: d.nsu)
        if not novos:
            break
        res.lotes += 1
        for doc in novos:
            if doc.xml is None:
                res.avisos.append(f"NSU {doc.nsu}: documento sem XML ({doc.tipo or '?'}).")
            else:
                try:
                    resultado = acervo.guardar(doc.xml, doc.nsu)
                except AcervoError as exc:
                    res.avisos.append(f"NSU {doc.nsu}: {exc}")
                    resultado = "ignorado"
                if resultado == "nova":
                    res.novas += 1
                elif resultado == "atualizada":
                    res.atualizadas += 1
                elif resultado == "evento":
                    res.eventos += 1
                elif resultado == "evento_sem_nota":
                    res.avisos.append(f"NSU {doc.nsu}: evento de nota que não está no acervo.")
                else:
                    res.ignorados += 1
            nsu = doc.nsu
            registro.gravar_nsu(ambiente, cnpj, nsu)
    else:
        res.avisos.append(f"Parou em {max_lotes} lotes; rode de novo para continuar.")
    res.ultimo_nsu = nsu
    return res
