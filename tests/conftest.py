from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from notinha.certificado import Certificado
from notinha.dps import DadosPrestador
from notinha.modelos import Nota, Servico, Tomador

CNPJ_TESTE = "11222333000181"
SENHA = "senha-teste"


def gerar_cert(cn: str, dias: int = 365) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    agora = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(nome)
        .issuer_name(nome)
        .public_key(chave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(agora - timedelta(days=1))
        .not_valid_after(agora + timedelta(days=dias))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(chave, hashes.SHA256())
    )
    return chave, cert


@pytest.fixture(scope="session")
def pfx_bytes() -> bytes:
    chave, cert = gerar_cert(f"EMPRESA TESTE LTDA:{CNPJ_TESTE}")
    return pkcs12.serialize_key_and_certificates(
        b"teste", chave, cert, None, serialization.BestAvailableEncryption(SENHA.encode())
    )


@pytest.fixture(scope="session")
def certificado(pfx_bytes: bytes) -> Certificado:
    return Certificado.de_bytes(pfx_bytes, SENHA)


@pytest.fixture
def prestador() -> DadosPrestador:
    return DadosPrestador(cnpj=CNPJ_TESTE, municipio_ibge="4107207")


@pytest.fixture
def nota() -> Nota:
    return Nota(
        competencia=date(2026, 11, 23),
        valor=Decimal("1500.00"),
        servico=Servico(codigo_tributacao_nacional="010101", descricao="Serviço – teste “aspas”"),
        tomador=Tomador(documento="111.444.777-35", nome="FULANO DE TAL"),
    )
