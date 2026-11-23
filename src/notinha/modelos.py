"""Modelos de entrada (o que a empresa informa) e de saída (o que a Sefin devolve).

Estes modelos são do PROJETO, não do leiaute. A tradução para a DPS fica em `dps.py`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .erros import MensagemSefin
from .validacao import cnpj_valido, cpf_valido, normalizar_documento, so_digitos


class _Base(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, frozen=True)


class Endereco(_Base):
    municipio_ibge: str = Field(min_length=7, max_length=7)
    cep: str
    logradouro: str = Field(min_length=1, max_length=255)
    numero: str = Field(default="S/N", max_length=60)
    bairro: str = Field(min_length=1, max_length=60)
    complemento: str | None = Field(default=None, max_length=156)

    @field_validator("cep")
    @classmethod
    def _cep(cls, v: str) -> str:
        d = so_digitos(v)
        if len(d) != 8:
            raise ValueError("CEP deve ter 8 dígitos")
        return d


class Tomador(_Base):
    documento: str  # CPF ou CNPJ
    nome: str = Field(min_length=1, max_length=300)
    email: str | None = Field(default=None, max_length=80)
    telefone: str | None = None
    endereco: Endereco | None = None

    @field_validator("documento")
    @classmethod
    def _doc(cls, v: str) -> str:
        d = normalizar_documento(v)  # mantém letras: CNPJ alfanumérico
        if len(d) == 11 and d.isdigit() and cpf_valido(d):
            return d
        if len(d) == 14 and cnpj_valido(d):
            return d
        raise ValueError("CPF/CNPJ do tomador inválido")


class Servico(_Base):
    # cTribNac: item LC 116 (2) + subitem (2) + desdobro (2)
    codigo_tributacao_nacional: str = Field(pattern=r"^\d{6}$")
    descricao: str = Field(min_length=1, max_length=2000)
    codigo_tributacao_municipal: str | None = Field(default=None, pattern=r"^\d{3}$")
    codigo_nbs: str | None = Field(default=None, pattern=r"^\d{9}$")
    # Município onde o serviço foi prestado. Vazio = município do prestador.
    municipio_prestacao: str | None = Field(default=None, min_length=7, max_length=7)


class Nota(_Base):
    competencia: date
    valor: Decimal = Field(gt=0, decimal_places=2)
    servico: Servico
    tomador: Tomador | None = None
    iss_retido_pelo_tomador: bool = False
    # Só preencher se o município de incidência NÃO estiver no Sistema Nacional NFS-e.
    # Quando está, a alíquota vem da parametrização municipal (ver XSD, campo pAliq).
    aliquota_iss: Decimal | None = Field(default=None, ge=0, le=100)
    informacoes_complementares: str | None = Field(default=None, max_length=2000)


class RespostaEmissao(_Base):
    id_dps: str
    numero_dps: int
    chave_acesso: str
    xml_nfse: str | None
    alertas: tuple[MensagemSefin, ...] = ()
