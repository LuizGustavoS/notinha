from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import ValidationError


class NfsError(Exception):
    """Base de todos os erros do projeto."""


class CertificadoError(NfsError):
    pass


class ConfiguracaoError(NfsError):
    pass


class ValidacaoError(NfsError):
    """Dado de entrada inválido, detectado antes de enviar à Sefin."""


class OperacaoRecusada(NfsError):
    """Pedido que a situação atual da DPS não permite (ex.: descartar uma nota autorizada)."""


@dataclass
class MensagemSefin:
    codigo: str | None
    descricao: str | None
    complemento: str | None = None

    def __str__(self) -> str:
        texto = f"{self.codigo or '?'}: {self.descricao or ''}"
        return f"{texto} ({self.complemento})" if self.complemento else texto


@dataclass
class RejeicaoSefin(NfsError):
    """A Sefin respondeu e recusou o documento (HTTP 4xx com mensagens de erro)."""

    status_code: int
    mensagens: list[MensagemSefin] = field(default_factory=list)
    corpo: str = ""

    def __str__(self) -> str:
        if self.mensagens:
            return f"Rejeitado (HTTP {self.status_code}): " + "; ".join(map(str, self.mensagens))
        return f"Rejeitado (HTTP {self.status_code}): {self.corpo[:500]}"


@dataclass
class EmissaoIndeterminada(NfsError):
    """O envio saiu, mas não sabemos se a nota foi gerada (timeout, conexão caiu, 5xx).

    NUNCA reenviar direto: conferir com `notinha reconciliar`; se a Sefin confirmar que não
    gerou a nota, `notinha descartar` e emitir de novo com número novo.
    """

    id_dps: str
    motivo: str

    def __str__(self) -> str:
        return f"Emissão indeterminada para {self.id_dps}: {self.motivo}"


@dataclass
class EventoIndeterminado(NfsError):
    """O pedido de evento (ex.: cancelamento) saiu, mas não sabemos se foi registrado.

    Rodar o mesmo comando de novo é seguro: o cancelamento confere na Sefin antes de reenviar,
    e a Sefin não registra dois cancelamentos para a mesma nota.
    """

    chave: str
    motivo: str

    def __str__(self) -> str:
        return f"Evento sem resposta conclusiva para a NFS-e {self.chave}: {self.motivo}"


@dataclass
class ErroComunicacao(NfsError):
    """Falha em consulta (GET/HEAD). Seguro repetir."""

    motivo: str
    status_code: int | None = None

    def __str__(self) -> str:
        return f"Erro de comunicação (HTTP {self.status_code}): {self.motivo}"


def descrever_validacao(exc: ValidationError) -> str:
    """Erros de validação SEM o valor recebido.

    O `str()` padrão do pydantic mostra o input, e o input do Config inclui a senha do
    certificado (regra 2 do CLAUDE.md).
    """
    linhas = []
    for erro in exc.errors(include_url=False, include_input=False):
        campo = ".".join(str(parte) for parte in erro["loc"])
        if exc.title == "Config" and campo:
            campo = f"NFS_{campo.upper()}"
        linhas.append(f"  {campo or exc.title}: {erro['msg']}")
    return f"{exc.title} inválido:\n" + "\n".join(linhas)
