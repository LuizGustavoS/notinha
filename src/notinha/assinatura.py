"""Assinatura XMLDSig (enveloped, C14N inclusiva, RSA-SHA1) no padrão da NFS-e Nacional.

Adaptado de brans-nfe (MIT) — ver THIRD_PARTY_NOTICES.md.
O algoritmo RSA-SHA1 é o padrão do manual oficial do Sistema Nacional NFS-e.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from .certificado import Certificado

NS_NFSE = "http://www.sped.fazenda.gov.br/nfse"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
_C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
_RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
_SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"
_ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"

# Elementos que levam o atributo Id assinado: DPS, pedido de evento
_ASSINAVEIS = ("infDPS", "infPedReg")


def assinar(xml: bytes, cert: Certificado) -> bytes:
    raiz = etree.fromstring(xml)
    alvo = next(
        (e for tag in _ASSINAVEIS if (e := raiz.find(f"{{{NS_NFSE}}}{tag}")) is not None),
        None,
    )
    if alvo is None or not alvo.get("Id"):
        raise ValueError("Elemento assinável (infDPS/infPedReg) com Id não encontrado.")

    # Canonicalização: o SignedInfo declara C14N 1.0 inclusiva, mas aqui (e no SignedInfo
    # abaixo) se usa etree.canonicalize, que é C14N 2.0, sobre o elemento serializado. Para as
    # DPS que montamos (só o namespace padrão, sem prefixo, comentário ou espaço entre tags) as
    # duas dão os mesmos bytes: tests/test_assinatura.py confere contra uma C14N 1.0 de
    # referência. NÃO trocar por etree.tostring(alvo, method="c14n"): o libxml2 canonicaliza
    # subárvore errado e põe xmlns="" nos filhos, o que invalida a assinatura (visto com
    # lxml 6.1 / libxml2 2.14 em 23/11/2026).
    canonico = etree.canonicalize(etree.tostring(alvo).decode()).encode()
    digest = base64.b64encode(hashlib.sha1(canonico).digest()).decode()

    signed_info = _signed_info(alvo.get("Id", ""), digest)
    si_canonico = etree.canonicalize(etree.tostring(signed_info).decode()).encode()
    valor = cert.chave.sign(si_canonico, padding.PKCS1v15(), hashes.SHA1())

    raiz.append(_signature(signed_info, base64.b64encode(valor).decode(), cert))
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8")


def _signed_info(ref_id: str, digest: str) -> etree._Element:
    si = etree.Element(f"{{{NS_DS}}}SignedInfo", nsmap={None: NS_DS})  # type: ignore[dict-item]
    etree.SubElement(si, f"{{{NS_DS}}}CanonicalizationMethod", Algorithm=_C14N)
    etree.SubElement(si, f"{{{NS_DS}}}SignatureMethod", Algorithm=_RSA_SHA1)
    ref = etree.SubElement(si, f"{{{NS_DS}}}Reference", URI=f"#{ref_id}")
    trs = etree.SubElement(ref, f"{{{NS_DS}}}Transforms")
    etree.SubElement(trs, f"{{{NS_DS}}}Transform", Algorithm=_ENVELOPED)
    etree.SubElement(trs, f"{{{NS_DS}}}Transform", Algorithm=_C14N)
    etree.SubElement(ref, f"{{{NS_DS}}}DigestMethod", Algorithm=_SHA1)
    etree.SubElement(ref, f"{{{NS_DS}}}DigestValue").text = digest
    return si


def _signature(signed_info: etree._Element, valor: str, cert: Certificado) -> etree._Element:
    sig = etree.Element(f"{{{NS_DS}}}Signature", nsmap={None: NS_DS})  # type: ignore[dict-item]
    sig.append(signed_info)
    etree.SubElement(sig, f"{{{NS_DS}}}SignatureValue").text = valor
    x509data = etree.SubElement(
        etree.SubElement(sig, f"{{{NS_DS}}}KeyInfo"), f"{{{NS_DS}}}X509Data"
    )
    der = cert.certificado.public_bytes(serialization.Encoding.DER)
    etree.SubElement(x509data, f"{{{NS_DS}}}X509Certificate").text = base64.b64encode(der).decode()
    return sig
