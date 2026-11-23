"""Hook PreToolUse do Claude Code para as ferramentas fiscais do notinha (MCP).

Roda ANTES de emitir_nota, cancelar_nota e descartar_dps:
1. Registra a tentativa em dados/auditoria-mcp.jsonl (hora, ferramenta, parâmetros).
2. Bloqueia (saída 2) pedido com confirmo_producao=true quando a produção pelo MCP não está
   liberada (NFS_MCP_PRODUCAO no .env). É a mesma liberação que o servidor confere: duas travas
   independentes para a mesma regra. Na dúvida (config que não carrega), bloqueia.

A mensagem do bloqueio vai para a saída de erro, que o Claude Code repassa ao agente.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def _producao_liberada() -> tuple[bool, Path]:
    """(liberada, pasta de dados). Lê o .env pelo próprio notinha, sem expor nada."""
    try:
        from notinha.config import Config

        cfg = Config()  # type: ignore[call-arg]
        return cfg.mcp_producao, cfg.dados_dir
    except Exception:
        return False, Path("dados")


def _auditar(pasta: Path, evento: dict[str, Any], decisao: str) -> None:
    registro = {
        "quando": datetime.now().astimezone().isoformat(timespec="seconds"),
        "ferramenta": evento.get("tool_name"),
        "parametros": evento.get("tool_input"),
        "decisao": decisao,
    }
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        with (pasta / "auditoria-mcp.jsonl").open("a", encoding="utf-8") as arq:
            arq.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except OSError:
        pass  # auditoria não pode derrubar o fluxo; a trava abaixo continua valendo


def main() -> int:
    try:
        evento = json.load(sys.stdin)
    except ValueError:
        print("notinha: hook recebeu entrada inválida; bloqueando por segurança.", file=sys.stderr)
        return 2
    raiz = os.environ.get("CLAUDE_PROJECT_DIR")
    if raiz:
        os.chdir(raiz)  # o .env e dados/ ficam na raiz do projeto
    liberada, dados = _producao_liberada()
    entrada = evento.get("tool_input") or {}
    if entrada.get("confirmo_producao") is True and not liberada:
        _auditar(dados, evento, "bloqueado: produção não liberada")
        print(
            "notinha: produção pelo MCP não está liberada (NFS_MCP_PRODUCAO=true no .env). "
            "Só o usuário libera; não tente contornar.",
            file=sys.stderr,
        )
        return 2
    _auditar(dados, evento, "seguiu para aprovação")
    return 0


if __name__ == "__main__":
    sys.exit(main())
