import pytest
from pydantic import ValidationError

from notinha.modelos import Tomador
from notinha.validacao import cnpj_valido, cpf_valido

# Exemplo publicado pela Receita para o CNPJ alfanumérico (IN RFB 2.229/2024).
CNPJ_ALFA = "12ABC34501DE35"


@pytest.mark.parametrize(
    "cnpj",
    ["11222333000181", "11.222.333/0001-81", CNPJ_ALFA, "12.ABC.345/01DE-35", "12abc34501de35"],
)
def test_cnpj_valido(cnpj: str) -> None:
    assert cnpj_valido(cnpj)


@pytest.mark.parametrize(
    "cnpj",
    [
        "11222333000182",  # DV errado
        "12ABC34501DE36",  # DV errado no alfanumérico
        "12ABC34501DE3A",  # DV nunca tem letra
        "00000000000000",
        "1122233300018",  # curto
        "",
    ],
)
def test_cnpj_invalido(cnpj: str) -> None:
    assert not cnpj_valido(cnpj)


def test_cpf() -> None:
    assert cpf_valido("111.444.777-35")
    assert not cpf_valido("111.444.777-36")


def test_tomador_cnpj_alfanumerico_normalizado() -> None:
    assert Tomador(documento="12.abc.345/01de-35", nome="X").documento == CNPJ_ALFA


def test_tomador_nao_tira_letra_para_achar_cpf() -> None:
    # Só os dígitos formam um CPF válido (11144477735), mas o documento tem letras.
    with pytest.raises(ValidationError):
        Tomador(documento="AB111444777351", nome="X")
