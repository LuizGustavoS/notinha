"""Validações locais de documentos e códigos, para pegar erro antes da Sefin."""

from __future__ import annotations

import re

_CNPJ = re.compile(r"[0-9A-Z]{12}[0-9]{2}")


def so_digitos(valor: str) -> str:
    return "".join(c for c in valor if c.isdigit())


def normalizar_documento(valor: str) -> str:
    """Tira pontuação e espaços e põe em maiúsculas, SEM descartar letras.

    O CNPJ alfanumérico (IN RFB 2.229/2024) é atribuído a inscrições novas desde julho de
    2026, e o leiaute 1.01 já o aceita (TSCNPJ = [0-9A-Z]{14}).
    """
    return re.sub(r"[^0-9A-Za-z]", "", valor).upper()


def cpf_valido(cpf: str) -> bool:
    d = so_digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for i in (9, 10):
        soma = sum(int(d[j]) * (i + 1 - j) for j in range(i))
        dv = (soma * 10) % 11 % 10
        if dv != int(d[i]):
            return False
    return True


def cnpj_valido(cnpj: str) -> bool:
    """CNPJ numérico ou alfanumérico.

    No alfanumérico as 12 primeiras posições aceitam 0-9 e A-Z e os 2 dígitos verificadores
    continuam numéricos. O módulo 11 é o mesmo, com cada caractere valendo (código ASCII - 48):
    para os dígitos dá o próprio número, então o CNPJ numérico segue igual.
    """
    d = normalizar_documento(cnpj)
    if not _CNPJ.fullmatch(d) or d == d[0] * 14:
        return False
    valores = [ord(c) - 48 for c in d]
    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    pesos2 = [6, *pesos1]
    for pesos, pos in ((pesos1, 12), (pesos2, 13)):
        soma = sum(v * p for v, p in zip(valores, pesos, strict=False))
        resto = soma % 11
        dv = 0 if resto < 2 else 11 - resto
        if dv != valores[pos]:
            return False
    return True
