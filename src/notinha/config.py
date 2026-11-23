from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .validacao import cnpj_valido, normalizar_documento

# URLs base. Página oficial com os swaggers de cada ambiente:
# https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/apis-prod-restrita-e-producao
# Sefin: a de homologação respondeu ao POST /nfse em 23/11/2026; a de produção bate com a
# página oficial, mas ainda não teve chamada real.
SEFIN_URLS = {
    "homologacao": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
    "producao": "https://sefin.nfse.gov.br/SefinNacional",
}
# ADN: onde fica a API de Parâmetros Municipais (/parametrizacao). Ela saiu da Sefin; a rota
# antiga e os caminhos /parametros_municipais do manual em PDF não existem mais.
ADN_URLS = {
    "homologacao": "https://adn.producaorestrita.nfse.gov.br",
    "producao": "https://adn.nfse.gov.br",
}


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NFS_", env_file=".env", extra="ignore")

    ambiente: Literal["homologacao", "producao"] = "homologacao"
    cert_path: Path
    cert_senha: SecretStr
    cnpj: str
    municipio_ibge: str = Field(min_length=7, max_length=7)
    serie_dps: str = Field(default="1", pattern=r"^\d{1,5}$")
    # int com faixa, não Literal[1, 2, 3]: do .env o valor chega como texto ("1"), e Literal não
    # converte texto em número.
    regime_apuracao_sn: int = Field(default=1, ge=1, le=3)
    percentual_simples: Decimal | None = None
    ca_bundle: Path | None = None
    dados_dir: Path = Path("dados")
    sefin_url: str | None = None  # sobrescreve a URL padrão do ambiente
    adn_url: str | None = None  # idem, para o ADN
    timeout: int = 60
    # Produção pelas ferramentas do MCP (agente). Desligada por padrão; quem liga é você, no
    # .env. O CLI não depende disto: lá a trava é o --confirmo-producao.
    mcp_producao: bool = False

    @field_validator("cnpj")
    @classmethod
    def _cnpj(cls, v: str) -> str:
        d = normalizar_documento(v)
        if not cnpj_valido(d):
            raise ValueError("CNPJ inválido")
        return d

    @field_validator("percentual_simples", mode="before")
    @classmethod
    def _vazio_vira_none(cls, v: object) -> object:
        return None if v == "" else v

    @property
    def url_sefin(self) -> str:
        return self.sefin_url or SEFIN_URLS[self.ambiente]

    @property
    def url_adn(self) -> str:
        return self.adn_url or ADN_URLS[self.ambiente]
