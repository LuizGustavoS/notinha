"""HTTPS com autenticação mútua (mTLS) usando o certificado A1.

O `ssl` do Python só carrega certificado de cliente a partir de arquivo. Para não deixar a
chave exposta em disco: ela é gravada CIFRADA com uma senha aleatória descartável, carregada
no SSLContext e o arquivo é apagado imediatamente (mesma técnica da requests-pkcs12).
Depois disso a chave só existe em memória.
"""

from __future__ import annotations

import base64
import gzip
import os
import secrets
import ssl
import tempfile
from pathlib import Path
from typing import Any

import requests
from cryptography.hazmat.primitives import serialization
from requests.adapters import HTTPAdapter

from .certificado import Certificado


def criar_ssl_context(cert: Certificado, ca_bundle: Path | None = None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(ca_bundle) if ca_bundle else None)
    senha_temp = secrets.token_bytes(32)
    pem = cert.chave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(senha_temp),
    )
    pem += cert.certificado.public_bytes(serialization.Encoding.PEM)
    for extra in cert.cadeia:
        pem += extra.public_bytes(serialization.Encoding.PEM)

    fd, caminho = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
        ctx.load_cert_chain(caminho, password=senha_temp)
    finally:
        os.remove(caminho)
    return ctx


class _AdaptadorMtls(HTTPAdapter):
    def __init__(self, ctx: ssl.SSLContext, **kwargs: Any) -> None:
        self._ctx = ctx
        super().__init__(**kwargs)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
        kwargs["ssl_context"] = self._ctx
        super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, *args: Any, **kwargs: Any) -> Any:
        kwargs["ssl_context"] = self._ctx
        return super().proxy_manager_for(*args, **kwargs)


def criar_sessao(cert: Certificado, ca_bundle: Path | None = None) -> requests.Session:
    """Sessão HTTP com mTLS. Sem retry automático: POST de emissão nunca pode repetir sozinho."""
    sessao = requests.Session()
    sessao.mount("https://", _AdaptadorMtls(criar_ssl_context(cert, ca_bundle), max_retries=0))
    sessao.headers.update({"Accept": "application/json"})
    if ca_bundle:
        sessao.verify = str(ca_bundle)
    return sessao


def gzip_b64(dados: bytes) -> str:
    return base64.b64encode(gzip.compress(dados)).decode("ascii")


def ungzip_b64(valor: str) -> bytes:
    bruto = base64.b64decode(valor)
    try:
        return gzip.decompress(bruto)
    except OSError:
        return bruto  # alguns campos de retorno vêm só em base64
