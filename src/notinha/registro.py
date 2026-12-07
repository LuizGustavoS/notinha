"""Numeração da DPS e guarda dos XMLs.

- O número da DPS é sequencial por série e NUNCA é reutilizado, mesmo se rejeitado.
- Cada número é reservado ANTES do envio, para que um timeout não gere dois números
  para a mesma nota nem duas notas com o mesmo número.
- Os XMLs (DPS enviada e NFS-e autorizada) ficam em dados/xml/AAAA/MM/, e o caminho de cada
  um fica gravado na linha da DPS. Guardar pelo prazo legal (confirmar com o contador) e
  manter backup fora da máquina.
- A tabela `nfse` é o acervo de notas (emitidas por aqui, pelo Emissor Web ou recebidas),
  alimentado pela emissão, pela sincronização com o ADN e pela importação de XMLs. Ela não
  participa da numeração: quem numera é só a tabela `dps`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal


class Status(StrEnum):
    RESERVADA = "reservada"  # número reservado; se ficar assim, o processo caiu no meio
    NAO_ENVIADA = "nao_enviada"  # falhou ANTES do POST (montagem, assinatura, disco)
    AUTORIZADA = "autorizada"
    REJEITADA = "rejeitada"
    INDETERMINADA = "indeterminada"  # enviada sem resposta conclusiva: conferir na Sefin
    DESCARTADA = "descartada"  # indeterminada que a Sefin confirmou não ter gerado
    CANCELADA = "cancelada"  # autorizada e depois cancelada (evento e101101 registrado)


TipoXml = Literal["dps", "nfse", "pedido_cancelamento", "cancelamento", "substituicao"]
# Tipos com coluna no banco. O pedido de cancelamento só vai para o disco.
_COLUNA_XML: dict[TipoXml, str] = {
    "dps": "xml_dps",
    "nfse": "xml_nfse",
    "cancelamento": "xml_cancelamento",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dps (
    serie        TEXT NOT NULL,
    numero       INTEGER NOT NULL,
    id_dps       TEXT NOT NULL UNIQUE,
    ambiente     TEXT NOT NULL,
    status       TEXT NOT NULL,
    chave_acesso TEXT,
    erro         TEXT,
    criado_em    TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    xml_dps      TEXT,
    xml_nfse     TEXT,
    xml_cancelamento TEXT,
    PRIMARY KEY (ambiente, serie, numero)
);
CREATE TABLE IF NOT EXISTS nfse (
    chave_acesso  TEXT PRIMARY KEY,
    ambiente      TEXT NOT NULL,
    papel         TEXT NOT NULL,   -- emitida | recebida
    origem        TEXT NOT NULL,   -- sistema (emitida por aqui) | externa (Emissor Web etc.)
    situacao      TEXT NOT NULL,   -- autorizada | cancelada | substituida
    numero        TEXT,
    id_dps        TEXT,
    competencia   TEXT,            -- AAAA-MM-DD
    emitida_em    TEXT,            -- dhProc da NFS-e
    emitente_doc  TEXT,
    emitente_nome TEXT,
    tomador_doc   TEXT,
    tomador_nome  TEXT,
    valor_servico TEXT,            -- Decimal em texto
    valor_liquido TEXT,
    xml           TEXT,            -- caminho relativo a dados/
    nsu           INTEGER,         -- NSU da distribuição do ADN, quando veio de lá
    atualizado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS distribuicao (
    ambiente      TEXT NOT NULL,
    cnpj          TEXT NOT NULL,
    ultimo_nsu    INTEGER NOT NULL,
    atualizado_em TEXT NOT NULL,
    PRIMARY KEY (ambiente, cnpj)
);
"""

Papel = Literal["emitida", "recebida"]
SituacaoNfse = Literal["autorizada", "cancelada", "substituida"]


@dataclass(frozen=True)
class LinhaDps:
    id_dps: str
    ambiente: str
    status: Status
    chave_acesso: str | None
    erro: str | None
    atualizado_em: datetime


@dataclass(frozen=True)
class NotaRegistrada:
    """Uma linha do acervo de notas (tabela `nfse`)."""

    chave_acesso: str
    ambiente: str
    papel: Papel
    origem: str
    situacao: SituacaoNfse
    numero: str | None
    competencia: str | None
    emitida_em: str | None
    emitente_doc: str | None
    emitente_nome: str | None
    tomador_doc: str | None
    tomador_nome: str | None
    valor_servico: Decimal | None
    xml: str | None


_COLUNAS_NOTA = (
    "chave_acesso, ambiente, papel, origem, situacao, numero, competencia, emitida_em, "
    "emitente_doc, emitente_nome, tomador_doc, tomador_nome, valor_servico, xml"
)


class Registro:
    def __init__(self, dados_dir: Path) -> None:
        self._dir = dados_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self._dir / "nfs.sqlite3", isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._migrar()

    @property
    def dados_dir(self) -> Path:
        return self._dir

    def _migrar(self) -> None:
        """Bancos criados antes das colunas de XML: acrescenta o que falta."""
        colunas = {linha[1] for linha in self._db.execute("PRAGMA table_info(dps)")}
        for coluna in _COLUNA_XML.values():
            if coluna not in colunas:
                self._db.execute(f"ALTER TABLE dps ADD COLUMN {coluna} TEXT")

    def proximo_numero(self, serie: str) -> int:
        """Próximo número da série, contando os DOIS ambientes.

        O Id da DPS (cMun + CNPJ + série + nDPS) não tem o ambiente: com numeração por
        ambiente, a nº 1 da produção teria o mesmo Id da nº 1 da homologação e a reserva
        falharia (id_dps é UNIQUE). Contar a série inteira deixa um buraco na sequência de
        cada ambiente, o que a Sefin aceita; o que ela recusa é número repetido.
        """
        (atual,) = self._db.execute(
            "SELECT COALESCE(MAX(numero), 0) FROM dps WHERE serie=?", (serie,)
        ).fetchone()
        return int(atual) + 1

    def reservar(
        self, ambiente: str, serie: str, id_por_numero: Callable[[int], str]
    ) -> tuple[int, str]:
        """Reserva atomicamente o próximo número. `id_por_numero(n)` devolve o Id da DPS."""
        agora = _agora()
        self._db.execute("BEGIN IMMEDIATE")
        try:
            numero = self.proximo_numero(serie)
            id_dps = id_por_numero(numero)
            self._db.execute(
                "INSERT INTO dps (serie, numero, id_dps, ambiente, status, criado_em, "
                "atualizado_em) VALUES (?,?,?,?,?,?,?)",
                (serie, numero, id_dps, ambiente, Status.RESERVADA, agora, agora),
            )
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return numero, id_dps

    def atualizar(
        self, id_dps: str, status: Status, chave: str | None = None, erro: str | None = None
    ) -> None:
        self._db.execute(
            "UPDATE dps SET status=?, chave_acesso=COALESCE(?, chave_acesso), erro=?, "
            "atualizado_em=? WHERE id_dps=?",
            (status, chave, erro, _agora(), id_dps),
        )

    def obter(self, id_dps: str) -> LinhaDps | None:
        return self._linha("id_dps", id_dps)

    def por_chave(self, chave_acesso: str) -> LinhaDps | None:
        """A DPS que gerou esta NFS-e; None se a nota não saiu deste sistema."""
        return self._linha("chave_acesso", chave_acesso)

    def _linha(self, coluna: Literal["id_dps", "chave_acesso"], valor: str) -> LinhaDps | None:
        linha = self._db.execute(
            "SELECT id_dps, ambiente, status, chave_acesso, erro, atualizado_em "
            f"FROM dps WHERE {coluna}=?",
            (valor,),
        ).fetchone()
        if linha is None:
            return None
        return LinhaDps(
            id_dps=str(linha[0]),
            ambiente=str(linha[1]),
            status=Status(linha[2]),
            chave_acesso=linha[3],
            erro=linha[4],
            atualizado_em=datetime.fromisoformat(linha[5]),
        )

    def pendentes(self) -> list[tuple[str, str]]:
        """DPS que podem ter virado NFS-e sem a gente saber, para conferir na Sefin.

        NAO_ENVIADA fica de fora: nunca saiu daqui.
        """
        linhas = self._db.execute(
            "SELECT id_dps, ambiente FROM dps WHERE status IN (?, ?) "
            "ORDER BY ambiente, serie, numero",
            (Status.INDETERMINADA, Status.RESERVADA),
        ).fetchall()
        return [(str(a), str(b)) for a, b in linhas]

    def autorizadas_sem_xml(self) -> list[tuple[str, str, str]]:
        """Autorizadas cujo XML da NFS-e ainda não foi guardado (regra 7).

        Cada item: (id_dps, chave, ambiente).
        """
        linhas = self._db.execute(
            "SELECT id_dps, chave_acesso, ambiente FROM dps "
            "WHERE status=? AND chave_acesso IS NOT NULL AND xml_nfse IS NULL "
            "ORDER BY ambiente, serie, numero",
            (Status.AUTORIZADA,),
        ).fetchall()
        return [(str(a), str(b), str(c)) for a, b, c in linhas]

    def salvar_xml(
        self, identificador: str, tipo: TipoXml, conteudo: bytes | str, *, mes: str | None = None
    ) -> Path:
        """Grava `<identificador>-<tipo>.xml`. O identificador é o Id da DPS ou, para nota que
        não saiu deste sistema (ex.: nota do Emissor Web), a chave de acesso.

        `mes` ("AAAA-MM") escolhe a pasta; sem ele, vale o mês atual. Notas antigas que chegam
        pela sincronização vão para a pasta do mês em que foram emitidas.
        """
        hoje = datetime.now()
        ano, mm = mes.split("-")[:2] if mes and len(mes) >= 7 else (f"{hoje:%Y}", f"{hoje:%m}")
        pasta = self._dir / "xml" / ano / mm
        pasta.mkdir(parents=True, exist_ok=True)
        caminho = pasta / f"{identificador}-{tipo}.xml"
        dados = conteudo.encode("utf-8") if isinstance(conteudo, str) else conteudo
        caminho.write_bytes(dados)
        coluna = _COLUNA_XML.get(tipo)
        if coluna:
            self._db.execute(
                f"UPDATE dps SET {coluna}=? WHERE id_dps=?",
                (str(caminho.relative_to(self._dir)), identificador),
            )
        return caminho

    # --- Acervo de notas (tabela nfse) ------------------------------------------------------

    def guardar_nfse(
        self,
        *,
        chave: str,
        ambiente: str,
        papel: Papel,
        id_dps: str | None,
        dados: dict[str, str | None],
        xml: str | None,
        nsu: int | None,
    ) -> bool:
        """Insere ou atualiza a nota no acervo. Devolve True se ela já estava lá.

        Não desfaz cancelamento/substituição já registrados, e uma nota emitida por este
        sistema continua com origem "sistema" mesmo quando volta pela sincronização.
        """
        existia = (
            self._db.execute("SELECT 1 FROM nfse WHERE chave_acesso=?", (chave,)).fetchone()
            is not None
        )
        origem = "sistema" if id_dps and self.obter(id_dps) else "externa"
        campos = (
            "numero", "competencia", "emitida_em", "emitente_doc", "emitente_nome",
            "tomador_doc", "tomador_nome", "valor_servico", "valor_liquido",
        )  # fmt: skip
        self._db.execute(
            f"INSERT INTO nfse (chave_acesso, ambiente, papel, origem, situacao, id_dps, xml, "
            f"nsu, atualizado_em, {', '.join(campos)}) "
            f"VALUES (?,?,?,?,'autorizada',?,?,?,?,{','.join('?' * len(campos))}) "
            "ON CONFLICT(chave_acesso) DO UPDATE SET "
            "papel=excluded.papel, "
            "origem=CASE WHEN nfse.origem='sistema' THEN 'sistema' ELSE excluded.origem END, "
            "id_dps=COALESCE(excluded.id_dps, nfse.id_dps), "
            "xml=COALESCE(excluded.xml, nfse.xml), nsu=COALESCE(excluded.nsu, nfse.nsu), "
            "atualizado_em=excluded.atualizado_em, "
            + ", ".join(f"{c}=excluded.{c}" for c in campos),
            (
                chave,
                ambiente,
                papel,
                origem,
                id_dps,
                xml,
                nsu,
                _agora(),
                *(dados.get(c) for c in campos),
            ),
        )
        return existia

    def marcar_situacao(self, chave: str, situacao: SituacaoNfse) -> bool:
        """Cancelamento/substituição de uma nota do acervo. False se a nota não está lá."""
        cur = self._db.execute(
            "UPDATE nfse SET situacao=?, atualizado_em=? WHERE chave_acesso=?",
            (situacao, _agora(), chave),
        )
        if situacao == "cancelada":  # mantém a tabela de DPS de acordo, se a nota é daqui
            self._db.execute(
                "UPDATE dps SET status=?, atualizado_em=? WHERE chave_acesso=? AND status=?",
                (Status.CANCELADA, _agora(), chave, Status.AUTORIZADA),
            )
        return cur.rowcount > 0

    def notas(
        self,
        ambiente: str,
        *,
        papel: Papel | None = "emitida",
        mes: str | None = None,
        situacao: SituacaoNfse | None = None,
    ) -> list[NotaRegistrada]:
        """Notas do acervo, da mais antiga para a mais nova. `mes` é "AAAA-MM" (competência)."""
        filtros, valores = ["ambiente=?"], [ambiente]
        if papel:
            filtros.append("papel=?")
            valores.append(papel)
        if mes:
            filtros.append("substr(competencia, 1, 7)=?")
            valores.append(mes)
        if situacao:
            filtros.append("situacao=?")
            valores.append(situacao)
        linhas = self._db.execute(
            f"SELECT {_COLUNAS_NOTA} FROM nfse WHERE {' AND '.join(filtros)} "
            "ORDER BY COALESCE(emitida_em, competencia), CAST(numero AS INTEGER)",
            valores,
        ).fetchall()
        return [_nota(linha) for linha in linhas]

    def contagem_por_ambiente(self) -> dict[str, int]:
        return dict(self._db.execute("SELECT ambiente, COUNT(*) FROM nfse GROUP BY ambiente"))

    def xml_da_nota(self, chave: str) -> Path | None:
        linha = self._db.execute("SELECT xml FROM nfse WHERE chave_acesso=?", (chave,)).fetchone()
        return self._dir / linha[0] if linha and linha[0] else None

    # --- Distribuição do ADN ---------------------------------------------------------------

    def ultimo_nsu(self, ambiente: str, cnpj: str) -> int:
        linha = self._db.execute(
            "SELECT ultimo_nsu FROM distribuicao WHERE ambiente=? AND cnpj=?", (ambiente, cnpj)
        ).fetchone()
        return int(linha[0]) if linha else 0

    def gravar_nsu(self, ambiente: str, cnpj: str, nsu: int) -> None:
        self._db.execute(
            "INSERT INTO distribuicao (ambiente, cnpj, ultimo_nsu, atualizado_em) "
            "VALUES (?,?,?,?) ON CONFLICT(ambiente, cnpj) DO UPDATE SET "
            "ultimo_nsu=MAX(distribuicao.ultimo_nsu, excluded.ultimo_nsu), "
            "atualizado_em=excluded.atualizado_em",
            (ambiente, cnpj, nsu, _agora()),
        )


def _nota(linha: tuple[Any, ...]) -> NotaRegistrada:
    (chave, ambiente, papel, origem, situacao, numero, competencia, emitida_em,
     emitente_doc, emitente_nome, tomador_doc, tomador_nome, valor, xml) = linha  # fmt: skip
    return NotaRegistrada(
        chave_acesso=chave,
        ambiente=ambiente,
        papel=papel,
        origem=origem,
        situacao=situacao,
        numero=numero,
        competencia=competencia,
        emitida_em=emitida_em,
        emitente_doc=emitente_doc,
        emitente_nome=emitente_nome,
        tomador_doc=tomador_doc,
        tomador_nome=tomador_nome,
        valor_servico=Decimal(valor) if valor else None,
        xml=xml,
    )


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
