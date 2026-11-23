from decimal import Decimal
from pathlib import Path

import nfelib
from lxml import etree

from notinha.assinatura import NS_NFSE, assinar
from notinha.certificado import Certificado
from notinha.dps import DadosPrestador, construir_dps, gerar_id_dps, serializar
from notinha.modelos import Nota, Tomador

XSD = Path(nfelib.__file__).parent / "nfse" / "schemas" / "v1_0" / "DPS_v1.01.xsd"
NS = {"n": NS_NFSE}


def _dps(nota: Nota, prestador: DadosPrestador, cert: Certificado) -> etree._Element:
    xml = serializar(construir_dps(nota, prestador, serie="1", numero=42, producao=False))
    return etree.fromstring(assinar(xml, cert))


def test_id_dps() -> None:
    i = gerar_id_dps("4107207", "11222333000181", "1", 42)
    assert len(i) == 45
    assert i == "DPS4107207211222333000181" + "00001" + "000000000000042"


def test_valida_no_xsd_101(nota: Nota, prestador: DadosPrestador, certificado: Certificado) -> None:
    schema = etree.XMLSchema(etree.parse(str(XSD)))
    doc = _dps(nota, prestador, certificado)
    assert schema.validate(doc), schema.error_log


def test_campos_do_simples(nota: Nota, prestador: DadosPrestador, certificado: Certificado) -> None:
    doc = _dps(nota, prestador, certificado)
    assert doc.get("versao") == "1.01"
    assert doc.findtext(".//n:opSimpNac", namespaces=NS) == "3"
    assert doc.findtext(".//n:regApTribSN", namespaces=NS) == "1"
    assert doc.findtext(".//n:regEspTrib", namespaces=NS) == "0"
    assert doc.findtext(".//n:tpAmb", namespaces=NS) == "2"
    assert doc.find(".//n:pAliq", namespaces=NS) is None  # município no sistema nacional
    assert doc.findtext(".//n:indTotTrib", namespaces=NS) == "0"


def test_tomador_cnpj_alfanumerico_valida_no_xsd(
    nota: Nota, prestador: DadosPrestador, certificado: Certificado
) -> None:
    alfa = nota.model_copy(update={"tomador": Tomador(documento="12.ABC.345/01DE-35", nome="X")})
    schema = etree.XMLSchema(etree.parse(str(XSD)))
    doc = _dps(alfa, prestador, certificado)
    assert schema.validate(doc), schema.error_log
    assert doc.findtext(".//n:toma/n:CNPJ", namespaces=NS) == "12ABC34501DE35"


def test_percentual_simples(nota: Nota, certificado: Certificado) -> None:
    p = DadosPrestador("11222333000181", "4107207", percentual_simples=Decimal("6"))
    assert _dps(nota, p, certificado).findtext(".//n:pTotTribSN", namespaces=NS) == "6.00"


def test_texto_sanitizado(nota: Nota, prestador: DadosPrestador, certificado: Certificado) -> None:
    desc = _dps(nota, prestador, certificado).findtext(".//n:xDescServ", namespaces=NS)
    assert desc == 'Serviço - teste "aspas"'
