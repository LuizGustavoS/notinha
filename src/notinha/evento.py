"""Pedido de registro de evento (leiaute 1.01). Por enquanto, só o cancelamento (e101101).

Regras do XSD tiposEventos_v1.01 (Anexo II):
- Id = "PRE" + chave de acesso (50) + código do evento (6) = 59 caracteres.
- e101101: xDesc fixo "Cancelamento de NFS-e"; cMotivo 1 (erro na emissão), 2 (serviço não
  prestado) ou 9 (outros); xMotivo com 15 a 255 caracteres.
- O autor do cancelamento é o próprio prestador (CNPJAutor).

Prazo para cancelar, nota já confirmada pelo tomador etc. são regras da Sefin: viram rejeição.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum

from nfelib.nfse.bindings.v1_0 import ped_reg_evento_v1_01 as pre
from nfelib.nfse.bindings.v1_0 import tipos_eventos_v1_01 as te
from nfelib.nfse.bindings.v1_0 import tipos_simples_v1_01 as ts

from . import __version__
from .dps import VERSAO_LEIAUTE, dh_brasilia, texto_seguro
from .erros import ValidacaoError

COD_CANCELAMENTO = "101101"

# Chave de acesso: cMun(7) + ambGer(1) + tpInsc(1: 1=CPF, 2=CNPJ) + inscrição(14) + nNFSe(13)
# + AAMM(4) + código(9) + DV(1). Regex tirada do padrão do Id do pedido (TSIdPedRegEvt), que é
# o que o XSD confere de fato; o TSChaveNFSe do XSD é mais frouxo.
_CHAVE = re.compile(r"[0-9]{8}(1[0-9]{14}|2[0-9A-Z]{14})[0-9]{27}")


class MotivoCancelamento(Enum):
    ERRO_EMISSAO = "1"
    SERVICO_NAO_PRESTADO = "2"
    OUTROS = "9"


def validar_chave(chave: str) -> str:
    c = chave.strip().upper()
    if not _CHAVE.fullmatch(c):
        raise ValidacaoError(f"Chave de acesso inválida: {chave!r} (são 50 caracteres).")
    return c


def inscricao_da_chave(chave: str) -> str:
    """CPF/CNPJ do emitente embutido na chave (sem os zeros à esquerda do CPF)."""
    c = validar_chave(chave)
    return c[9:23] if c[8] == "2" else c[12:23]


def id_pedido(chave: str, codigo_evento: str) -> str:
    return f"PRE{chave}{codigo_evento}"


def construir_cancelamento(
    chave: str,
    cnpj_autor: str,
    motivo: MotivoCancelamento,
    justificativa: str,
    *,
    producao: bool,
    agora: datetime | None = None,
) -> pre.PedRegEvento:
    chave = validar_chave(chave)
    texto = texto_seguro(justificativa)
    if not 15 <= len(texto) <= 255:
        raise ValidacaoError("A justificativa do cancelamento deve ter de 15 a 255 caracteres.")
    inf = te.TcinfPedReg(
        Id=id_pedido(chave, COD_CANCELAMENTO),
        tpAmb=ts.TstipoAmbiente.VALUE_1 if producao else ts.TstipoAmbiente.VALUE_2,
        verAplic=f"notinha-{__version__}",
        # Com a folga de relógio, cancelar no mesmo minuto da emissão pode dar dhEvento antes
        # do processamento da nota; se a Sefin recusar por isso, é só tentar de novo depois.
        dhEvento=dh_brasilia(agora),
        CNPJAutor=cnpj_autor,
        chNFSe=chave,
        e101101=te.Te101101(
            xDesc=te.Te101101XDesc.CANCELAMENTO_DE_NFS_E,
            cMotivo=ts.TscodJustCanc(motivo.value),
            xMotivo=texto,
        ),
    )
    return pre.PedRegEvento(infPedReg=inf, versao=VERSAO_LEIAUTE)


def e_cancelamento_da_chave(xml_evento: str, chave: str) -> bool:
    """Confere, sem depender do leiaute exato da resposta, se o XML é o cancelamento da chave."""
    return "e101101" in xml_evento and chave in xml_evento
