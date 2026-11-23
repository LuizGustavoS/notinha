import pytest

from notinha.certificado import Certificado
from notinha.erros import CertificadoError

from .conftest import CNPJ_TESTE


def test_extrai_identidade(certificado: Certificado) -> None:
    assert certificado.cnpj == CNPJ_TESTE
    assert certificado.razao_social == "EMPRESA TESTE LTDA"
    assert certificado.dias_para_vencer > 300


def test_senha_errada(pfx_bytes: bytes) -> None:
    with pytest.raises(CertificadoError):
        Certificado.de_bytes(pfx_bytes, "errada")


def test_repr_nao_expoe_chave(certificado: Certificado) -> None:
    assert "chave" not in repr(certificado)
