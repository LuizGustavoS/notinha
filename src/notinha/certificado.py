"""Certificado A1 (e-CNPJ ICP-Brasil) carregado em memória.

A senha do .pfx é usada só no carregamento e não fica guardada no objeto.
Extração de CNPJ adaptada de brans-nfe (MIT) — ver THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import pkcs12

from .erros import CertificadoError

_OID_CN = "2.5.4.3"
_OID_SERIAL = "2.5.4.5"
_OID_SAN = "2.5.29.17"
_OID_ICPBRASIL_CNPJ = "2.16.76.1.3.3"


@dataclass(frozen=True)
class Certificado:
    cnpj: str
    razao_social: str
    validade: date
    chave: RSAPrivateKey = field(repr=False)
    certificado: x509.Certificate = field(repr=False)
    cadeia: tuple[x509.Certificate, ...] = field(default=(), repr=False)

    @classmethod
    def carregar(cls, caminho: str | Path, senha: str) -> Certificado:
        return cls.de_bytes(Path(caminho).read_bytes(), senha)

    @classmethod
    def de_bytes(cls, pfx: bytes, senha: str) -> Certificado:
        try:
            chave, cert, extras = pkcs12.load_key_and_certificates(pfx, senha.encode())
        except ValueError as exc:
            raise CertificadoError("Senha do certificado inválida ou arquivo corrompido.") from exc
        if cert is None or chave is None:
            raise CertificadoError("O .pfx não contém certificado e chave privada.")
        if not isinstance(chave, RSAPrivateKey):
            raise CertificadoError("Chave não é RSA (ICP-Brasil exige RSA).")
        cnpj, razao = _extrair_identidade(cert)
        if len(cnpj) != 14:
            raise CertificadoError("Não foi possível extrair o CNPJ do certificado.")
        return cls(
            cnpj=cnpj,
            razao_social=razao,
            validade=cert.not_valid_after_utc.date(),
            chave=chave,
            certificado=cert,
            cadeia=tuple(extras or ()),
        )

    @property
    def dias_para_vencer(self) -> int:
        return (self.validade - datetime.now(UTC).date()).days

    def garantir_valido(self) -> None:
        if self.dias_para_vencer < 0:
            raise CertificadoError(f"Certificado vencido em {self.validade.isoformat()}.")


def _extrair_identidade(cert: x509.Certificate) -> tuple[str, str]:
    cnpj = ""
    razao = ""
    for attr in cert.subject:
        valor = str(attr.value)
        if attr.oid.dotted_string == _OID_CN:
            razao, _, resto = valor.partition(":")
            if resto and not cnpj:
                cnpj = resto
        elif attr.oid.dotted_string == _OID_SERIAL:
            cnpj = valor.split(":")[-1]
    digitos = "".join(filter(str.isdigit, cnpj))
    if len(digitos) != 14:
        digitos = _cnpj_do_san(cert) or digitos
    return digitos, razao


def _cnpj_do_san(cert: x509.Certificate) -> str:
    for ext in cert.extensions:
        if ext.oid.dotted_string != _OID_SAN:
            continue
        for nome in ext.value:
            type_id = getattr(nome, "type_id", None)
            if type_id is None or type_id.dotted_string != _OID_ICPBRASIL_CNPJ:
                continue
            bruto = nome.value
            texto = bruto.decode("latin-1", "ignore") if isinstance(bruto, bytes) else str(bruto)
            digitos = "".join(filter(str.isdigit, texto))
            if len(digitos) >= 14:
                return digitos[-14:]
    return ""
