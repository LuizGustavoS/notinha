import base64
import hashlib
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from notinha.assinatura import NS_DS, NS_NFSE, assinar
from notinha.certificado import Certificado
from notinha.dps import DadosPrestador, construir_dps, serializar
from notinha.modelos import Endereco, Nota, Servico, Tomador

DS = {"ds": NS_DS}


def test_assinatura_confere(
    nota: Nota, prestador: DadosPrestador, certificado: Certificado
) -> None:
    xml = serializar(construir_dps(nota, prestador, serie="1", numero=1, producao=False))
    raiz = etree.fromstring(assinar(xml, certificado))
    sig = raiz.find("ds:Signature", DS)
    assert sig is not None

    # Digest: canonicaliza o infDPS (sem a Signature, que é irmã dele)
    inf = raiz.find(f"{{{NS_NFSE}}}infDPS")
    canon = etree.canonicalize(etree.tostring(inf).decode()).encode()
    digest = base64.b64encode(hashlib.sha1(canon).digest()).decode()
    assert sig.findtext(".//ds:DigestValue", namespaces=DS) == digest
    assert sig.find(".//ds:Reference", DS).get("URI") == f"#{inf.get('Id')}"

    # Assinatura: confere SignedInfo com a chave pública
    si = sig.find("ds:SignedInfo", DS)
    si_canon = etree.canonicalize(etree.tostring(si).decode()).encode()
    valor = base64.b64decode(sig.findtext("ds:SignatureValue", namespaces=DS))
    certificado.certificado.public_key().verify(  # levanta se inválida
        valor, si_canon, padding.PKCS1v15(), hashes.SHA1()
    )


def _c14n_10(elemento: etree._Element) -> bytes:
    """C14N 1.0 inclusiva de referência, independente da etree.canonicalize (C14N 2.0).

    Canonicaliza o elemento como RAIZ de um documento novo: o libxml2 erra ao canonicalizar
    uma subárvore (põe xmlns="" nos filhos), mas acerta na raiz.
    """
    return etree.tostring(etree.fromstring(etree.tostring(elemento)), method="c14n")


def _notas(base: Nota) -> list[Nota]:
    completa = base.model_copy(
        update={
            "tomador": Tomador(
                documento="12.ABC.345/01DE-35",
                nome='Cliente & Filhos <Ltda> "Ação"',
                email="a@b.com.br",
                telefone="4699999999",
                endereco=Endereco(
                    municipio_ibge="4107207",
                    cep="85660-000",
                    logradouro="Rua Ç > Á",
                    bairro="Centro",
                    complemento="Sala 1",
                ),
            ),
            "servico": Servico(
                codigo_tributacao_nacional="170601",
                codigo_tributacao_municipal="001",
                codigo_nbs="114061900",
                municipio_prestacao="4106902",
                descricao="Linha 1\r\nLinha 2 & <fim>",
            ),
            "aliquota_iss": Decimal("2.5"),
            "iss_retido_pelo_tomador": True,
            "informacoes_complementares": "Pedido nº 10 – 'teste'",
        }
    )
    sem_tomador = base.model_copy(update={"tomador": None})
    return [base, completa, sem_tomador]


@pytest.mark.parametrize("variante", [0, 1, 2], ids=["basica", "completa", "sem_tomador"])
def test_canonicalizacao_bate_com_c14n_10(
    nota: Nota, certificado: Certificado, variante: int
) -> None:
    """O SignedInfo declara C14N 1.0; o assinar() usa C14N 2.0. Tem de dar os mesmos bytes."""
    prestador = DadosPrestador("11222333000181", "4107207", percentual_simples=Decimal("6"))
    xml = serializar(
        construir_dps(_notas(nota)[variante], prestador, serie="1", numero=7, producao=False)
    )
    raiz = etree.fromstring(assinar(xml, certificado))
    sig = raiz.find("ds:Signature", DS)
    assert sig is not None
    assert sig.find(".//ds:CanonicalizationMethod", DS).get("Algorithm") == (
        "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
    )

    inf = raiz.find(f"{{{NS_NFSE}}}infDPS")
    digest = base64.b64encode(hashlib.sha1(_c14n_10(inf)).digest()).decode()
    assert sig.findtext(".//ds:DigestValue", namespaces=DS) == digest

    valor = base64.b64decode(sig.findtext("ds:SignatureValue", namespaces=DS))
    certificado.certificado.public_key().verify(  # levanta se inválida
        valor, _c14n_10(sig.find("ds:SignedInfo", DS)), padding.PKCS1v15(), hashes.SHA1()
    )
