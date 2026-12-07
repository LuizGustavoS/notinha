import sqlite3
from pathlib import Path

from notinha.registro import Registro, Status


def test_numeracao_sequencial_e_unica_na_serie(tmp_path: Path) -> None:
    # O Id real da DPS não tem o ambiente: o mesmo gerador de Id nos dois ambientes.
    r = Registro(tmp_path)
    n1, id1 = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    n2, _ = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    n3, _ = r.reservar("producao", "1", lambda n: f"ID{n}")
    assert (n1, n2, n3) == (1, 2, 3)

    r.atualizar(id1, Status.REJEITADA, erro="x")
    n4, _ = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    assert n4 == 4  # número rejeitado não é reutilizado
    n5, _ = r.reservar("homologacao", "2", lambda n: f"S2-ID{n}")
    assert n5 == 1  # cada série tem a sua sequência


def test_producao_depois_de_homologacao_nao_repete_id(tmp_path: Path) -> None:
    # Caso real de 07/12/2026: a nº 1 de homologação (rejeitada) travava a nº 1 de produção
    # com "UNIQUE constraint failed: dps.id_dps".
    r = Registro(tmp_path)
    _, id_homolog = r.reservar("homologacao", "1", lambda n: f"DPS{n:015d}")
    r.atualizar(id_homolog, Status.REJEITADA, erro="E0039")
    n, id_prod = r.reservar("producao", "1", lambda n: f"DPS{n:015d}")
    assert n == 2
    assert id_prod != id_homolog


def test_pendentes(tmp_path: Path) -> None:
    r = Registro(tmp_path)
    _, i = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    r.atualizar(i, Status.INDETERMINADA)
    assert r.pendentes() == [(i, "homologacao")]
    r.atualizar(i, Status.AUTORIZADA, chave="C" * 50)
    assert r.pendentes() == []


def test_nao_enviada_e_descartada_nao_sao_pendentes(tmp_path: Path) -> None:
    r = Registro(tmp_path)
    _, a = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    _, b = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    r.atualizar(a, Status.NAO_ENVIADA, erro="x")
    r.atualizar(b, Status.DESCARTADA)
    assert r.pendentes() == []


def test_xml_salvo_fica_registrado(tmp_path: Path) -> None:
    r = Registro(tmp_path)
    _, i = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    r.atualizar(i, Status.AUTORIZADA, chave="C" * 50)
    assert r.autorizadas_sem_xml() == [(i, "C" * 50, "homologacao")]
    caminho = r.salvar_xml(i, "nfse", "<NFSe/>")
    assert caminho.read_text() == "<NFSe/>"
    assert r.autorizadas_sem_xml() == []


def test_migra_banco_sem_colunas_de_xml(tmp_path: Path) -> None:
    antigo = sqlite3.connect(tmp_path / "nfs.sqlite3")
    antigo.executescript(
        """
        CREATE TABLE dps (
            serie TEXT NOT NULL, numero INTEGER NOT NULL, id_dps TEXT NOT NULL UNIQUE,
            ambiente TEXT NOT NULL, status TEXT NOT NULL, chave_acesso TEXT, erro TEXT,
            criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL,
            PRIMARY KEY (ambiente, serie, numero)
        );
        INSERT INTO dps VALUES ('1', 1, 'ID1', 'homologacao', 'autorizada', 'CHAVE', NULL,
                                '2026-11-01T10:00:00-03:00', '2026-11-01T10:00:00-03:00');
        """
    )
    antigo.close()

    r = Registro(tmp_path)
    assert r.autorizadas_sem_xml() == [("ID1", "CHAVE", "homologacao")]
    n, _ = r.reservar("homologacao", "1", lambda n: f"ID{n}")
    assert n == 2
