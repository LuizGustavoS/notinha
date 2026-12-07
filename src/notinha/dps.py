"""Montagem da DPS (Declaração de Prestação de Serviço) no leiaute 1.01 via nfelib.

Regras para ME/EPP do Simples (Anexo I - regras de negócio):
- opSimpNac = 3 (ME/EPP)
- regApTribSN obrigatório quando opSimpNac = 3 (1 = federais e ISS pelo SN)
- regEspTrib = 0 quando opSimpNac = 3 e regApTribSN = 1
- com opSimpNac=3 e regApTribSN=1: proibido informar dedução/redução e benefício municipal
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from nfelib.nfse.bindings.v1_0 import dps_v1_01
from nfelib.nfse.bindings.v1_0 import tipos_complexos_v1_01 as tc
from nfelib.nfse.bindings.v1_0 import tipos_simples_v1_01 as ts
from xsdata.formats.dataclass.serializers import XmlSerializer
from xsdata.formats.dataclass.serializers.config import SerializerConfig

from . import __version__
from .assinatura import NS_NFSE
from .modelos import Nota, Tomador

VERSAO_LEIAUTE = "1.01"
_FUSO_BRASILIA = timezone(timedelta(hours=-3))
# dhEmi não pode ser posterior ao horário de processamento da Sefin. Uma pequena folga evita
# rejeição por relógio adiantado. TODO: ajustar se a Sefin reclamar de defasagem.
_FOLGA_RELOGIO = timedelta(minutes=2)


@dataclass(frozen=True)
class DadosPrestador:
    cnpj: str
    municipio_ibge: str
    regime_apuracao_sn: int = 1
    percentual_simples: Decimal | None = None


def gerar_id_dps(municipio_ibge: str, cnpj: str, serie: str, numero: int) -> str:
    """Id da DPS: 'DPS' + cMun(7) + tpInsc(1, 2=CNPJ) + CNPJ(14) + série(5) + nDPS(15)."""
    return f"DPS{municipio_ibge:0>7}2{cnpj:0>14}{serie:0>5}{numero:015d}"


def dh_brasilia(agora: datetime | None = None) -> str:
    """Data/hora no fuso de Brasília com a folga de relógio (dhEmi da DPS, dhEvento)."""
    agora = agora or datetime.now(_FUSO_BRASILIA)
    return (agora.astimezone(_FUSO_BRASILIA) - _FOLGA_RELOGIO).strftime("%Y-%m-%dT%H:%M:%S-03:00")


def construir_dps(
    nota: Nota,
    prestador: DadosPrestador,
    *,
    serie: str,
    numero: int,
    producao: bool,
    agora: datetime | None = None,
) -> dps_v1_01.Dps:
    dh_emi = dh_brasilia(agora)
    mun_prest = nota.servico.municipio_prestacao or prestador.municipio_ibge

    inf = tc.TcinfDps(
        Id=gerar_id_dps(prestador.municipio_ibge, prestador.cnpj, serie, numero),
        tpAmb=ts.TstipoAmbiente.VALUE_1 if producao else ts.TstipoAmbiente.VALUE_2,
        dhEmi=dh_emi,
        verAplic=f"notinha-{__version__}",
        serie=serie,
        nDPS=str(numero),
        dCompet=nota.competencia.isoformat(),
        tpEmit=ts.TsemitenteDps.VALUE_1,  # emitente = prestador
        # Sem finNFSe na raiz: no pacote de produção (20260209) ele só existe dentro do grupo
        # IBSCBS, que o Simples ainda não preenche. A NT 009 o leva para a raiz da infDPS;
        # voltar com ele quando a NT 009 entrar em produção.
        cLocEmi=prestador.municipio_ibge,
        prest=tc.TcinfoPrestador(
            CNPJ=prestador.cnpj,
            regTrib=tc.TcregTrib(
                opSimpNac=ts.TsopSimpNac.VALUE_3,
                regApTribSN=ts.TsregimeApuracaoSimpNac(str(prestador.regime_apuracao_sn)),
                regEspTrib=ts.TsregEspTrib.VALUE_0,
            ),
        ),
        toma=_tomador(nota.tomador) if nota.tomador else None,
        serv=tc.Tcserv(
            locPrest=tc.TclocPrest(cLocPrestacao=mun_prest),
            cServ=tc.Tccserv(
                cTribNac=nota.servico.codigo_tributacao_nacional,
                cTribMun=nota.servico.codigo_tributacao_municipal,
                cNBS=nota.servico.codigo_nbs,
                xDescServ=texto_seguro(nota.servico.descricao),
            ),
            infoCompl=(
                tc.TcinfoCompl(xInfComp=texto_seguro(nota.informacoes_complementares))
                if nota.informacoes_complementares
                else None
            ),
        ),
        valores=tc.TcinfoValores(
            vServPrest=tc.TcvservPrest(vServ=_dec(nota.valor)),
            trib=tc.TcinfoTributacao(
                tribMun=tc.TctribMunicipal(
                    tribISSQN=ts.TstribIssqn.VALUE_1,  # operação tributável
                    tpRetISSQN=(
                        ts.TstipoRetIssqn.VALUE_2
                        if nota.iss_retido_pelo_tomador
                        else ts.TstipoRetIssqn.VALUE_1
                    ),
                    pAliq=_dec(nota.aliquota_iss) if nota.aliquota_iss is not None else None,
                ),
                # Mesmo grupo que o Emissor Web gera para a empresa (NFS-e de 09/11/2026):
                # CST 00 (nenhum) e tpRetPisCofins 0 ("PIS/COFINS/CSLL Não Retidos"). Sem ele o
                # DANFSe sai com a descrição das contribuições sociais em branco. Retenção de
                # PIS/COFINS/CSLL pelo tomador não é tratada: se aparecer, falar com o contador.
                tribFed=tc.TctribFederal(
                    piscofins=tc.TctribOutrosPisCofins(
                        CST=ts.TstipoCst.VALUE_00,
                        tpRetPisCofins=ts.TstipoRetPiscofins.VALUE_0,
                    )
                ),
                totTrib=(
                    tc.TctribTotal(pTotTribSN=_dec(prestador.percentual_simples))
                    if prestador.percentual_simples is not None
                    else tc.TctribTotal(indTotTrib=ts.TstipoIndTotTrib.VALUE_0)
                ),
            ),
        ),
    )
    # TODO(IBS/CBS): grupo IBSCBS opcional por enquanto para o Simples; acompanhar as NTs.
    return dps_v1_01.Dps(infDPS=inf, versao=VERSAO_LEIAUTE)


def serializar(documento: object) -> bytes:
    """XML de um binding da nfelib (DPS, pedido de evento) no namespace da NFS-e."""
    cfg = SerializerConfig(pretty_print=False, xml_declaration=True, encoding="UTF-8")
    return XmlSerializer(config=cfg).render(documento, ns_map={None: NS_NFSE}).encode("utf-8")


def _tomador(t: Tomador) -> tc.TcinfoPessoa:
    end = None
    if t.endereco:
        e = t.endereco
        end = tc.Tcendereco(
            endNac=tc.TcenderNac(cMun=e.municipio_ibge, CEP=e.cep),
            xLgr=e.logradouro,
            nro=e.numero,
            xCpl=e.complemento,
            xBairro=e.bairro,
        )
    return tc.TcinfoPessoa(
        CNPJ=t.documento if len(t.documento) == 14 else None,
        CPF=t.documento if len(t.documento) == 11 else None,
        xNome=texto_seguro(t.nome),
        end=end,
        fone=t.telefone,
        email=t.email,
    )


def _dec(v: Decimal | None) -> str:
    return f"{(v or Decimal(0)):.2f}"


_TROCAS = {"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "\xa0": " "}


def texto_seguro(texto: str | None) -> str:
    """Remove caracteres que a Sefin costuma rejeitar (fora do Latin-1, controle, quebras)."""
    t = texto or ""
    for de, para in _TROCAS.items():
        t = t.replace(de, para)
    t = re.sub(r"[\r\n\t]+", " | ", t)
    t = re.sub(r"[\x00-\x1f\x7f]", "", t)
    return "".join(c for c in t if ord(c) <= 0xFF).strip()
