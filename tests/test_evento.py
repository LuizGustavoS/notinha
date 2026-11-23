"""Pedido de cancelamento (e101101): XSD, Id, assinatura e validações."""

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import nfelib
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from notinha.assinatura import NS_DS, NS_NFSE, assinar
from notinha.certificado import Certificado
from notinha.dps import serializar
from notinha.erros import ValidacaoError
from notinha.evento import (
    MotivoCancelamento,
    construir_cancelamento,
    e_cancelamento_da_chave,
    inscricao_da_chave,
    validar_chave,
)

from .conftest import CNPJ_TESTE
from .test_assinatura import _c14n_10

XSD = Path(nfelib.__file__).parent / "nfse" / "schemas" / "v1_0" / "pedRegEvento_v1.01.xsd"
NS = {"n": NS_NFSE, "ds": NS_DS}
# cMun + ambGer + tpInsc(2=CNPJ) + CNPJ + nNFSe(13) + AAMM + código(9) + DV
CHAVE = f"410720722{CNPJ_TESTE}000000000000126110531793423"
JUSTIFICATIVA = "Valor do serviço informado errado"


def _pedido(cert: Certificado, **kw: object) -> etree._Element:
    args: dict[str, object] = {
        "chave": CHAVE,
        "cnpj_autor": CNPJ_TESTE,
        "motivo": MotivoCancelamento.ERRO_EMISSAO,
        "justificativa": JUSTIFICATIVA,
        "producao": False,
        "agora": datetime(2026, 11, 23, 15, 0, tzinfo=UTC),
    } | kw
    ped = construir_cancelamento(**args)  # type: ignore[arg-type]
    return etree.fromstring(assinar(serializar(ped), cert))


def test_valida_no_xsd(certificado: Certificado) -> None:
    schema = etree.XMLSchema(etree.parse(str(XSD)))
    doc = _pedido(certificado)
    assert schema.validate(doc), schema.error_log


def test_campos(certificado: Certificado) -> None:
    doc = _pedido(certificado)
    inf = doc.find("n:infPedReg", NS)
    assert inf is not None
    assert inf.get("Id") == f"PRE{CHAVE}101101" and len(inf.get("Id", "")) == 59
    assert doc.get("versao") == "1.01"
    assert inf.findtext("n:tpAmb", namespaces=NS) == "2"
    assert inf.findtext("n:dhEvento", namespaces=NS) == "2026-11-23T11:58:00-03:00"
    assert inf.findtext("n:CNPJAutor", namespaces=NS) == CNPJ_TESTE
    assert inf.findtext("n:chNFSe", namespaces=NS) == CHAVE
    assert inf.findtext("n:e101101/n:xDesc", namespaces=NS) == "Cancelamento de NFS-e"
    assert inf.findtext("n:e101101/n:cMotivo", namespaces=NS) == "1"
    assert inf.findtext("n:e101101/n:xMotivo", namespaces=NS) == JUSTIFICATIVA


def test_producao_e_motivo(certificado: Certificado) -> None:
    doc = _pedido(certificado, producao=True, motivo=MotivoCancelamento.OUTROS)
    assert doc.findtext(".//n:tpAmb", namespaces=NS) == "1"
    assert doc.findtext(".//n:cMotivo", namespaces=NS) == "9"


def test_assinatura_bate_com_c14n_10(certificado: Certificado) -> None:
    doc = _pedido(certificado)
    sig = doc.find("ds:Signature", NS)
    assert sig is not None
    inf = doc.find("n:infPedReg", NS)
    assert sig.find(".//ds:Reference", NS).get("URI") == f"#{inf.get('Id')}"
    digest = base64.b64encode(hashlib.sha1(_c14n_10(inf)).digest()).decode()
    assert sig.findtext(".//ds:DigestValue", namespaces=NS) == digest
    certificado.certificado.public_key().verify(
        base64.b64decode(sig.findtext("ds:SignatureValue", namespaces=NS)),
        _c14n_10(sig.find("ds:SignedInfo", NS)),
        padding.PKCS1v15(),
        hashes.SHA1(),
    )


@pytest.mark.parametrize("texto", ["curta demais", " " * 20, "x" * 256])
def test_justificativa_fora_do_tamanho(certificado: Certificado, texto: str) -> None:
    with pytest.raises(ValidacaoError, match="15 a 255"):
        _pedido(certificado, justificativa=texto)


@pytest.mark.parametrize("chave", ["123", CHAVE[:-1], CHAVE[:8] + "3" + CHAVE[9:]])
def test_chave_invalida(chave: str) -> None:
    with pytest.raises(ValidacaoError):
        validar_chave(chave)


def test_inscricao_da_chave() -> None:
    assert inscricao_da_chave(CHAVE) == CNPJ_TESTE
    real = "41072072257317171000166000000000000126110531793423"  # nota do Emissor Web
    assert inscricao_da_chave(real) == "57317171000166"


def test_confere_xml_do_evento() -> None:
    assert e_cancelamento_da_chave(f"<x><chNFSe>{CHAVE}</chNFSe><e101101/></x>", CHAVE)
    assert not e_cancelamento_da_chave(f"<x><chNFSe>{CHAVE}</chNFSe><e105102/></x>", CHAVE)
    assert not e_cancelamento_da_chave("<x><e101101/></x>", CHAVE)
