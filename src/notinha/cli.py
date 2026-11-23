"""Linha de comando: `uv run notinha <comando>`."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from .acervo import Acervo, AcervoError, sincronizar
from .certificado import Certificado
from .cliente import (
    ClienteDistribuicao,
    ClienteParametrizacao,
    Convenio,
    codigo_servico_completo,
)
from .config import Config
from .danfse import Situacao, desenhar, montar
from .erros import EmissaoIndeterminada, EventoIndeterminado, NfsError
from .evento import MotivoCancelamento
from .modelos import Nota
from .registro import NotaRegistrada, Papel, Registro, Status
from .servico import Emissor
from .transporte import criar_sessao

_MOTIVOS = {
    "erro-emissao": MotivoCancelamento.ERRO_EMISSAO,
    "nao-prestado": MotivoCancelamento.SERVICO_NAO_PRESTADO,
    "outros": MotivoCancelamento.OUTROS,
}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="notinha", description="NFS-e Nacional (Sefin Nacional)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("certificado", help="mostra CNPJ, razão social e validade do certificado")

    pv = sub.add_parser("previa", help="monta e assina a DPS sem enviar")
    pv.add_argument("arquivo", type=Path, help="JSON da nota (ver exemplos/)")

    em = sub.add_parser("emitir", help="envia a DPS e gera a NFS-e")
    em.add_argument("arquivo", type=Path)
    em.add_argument(
        "--confirmo-producao",
        action="store_true",
        help="obrigatório quando NFS_AMBIENTE=producao (nota com valor fiscal)",
    )

    co = sub.add_parser("consultar", help="consulta NFS-e pela chave de acesso")
    co.add_argument("chave")

    sub.add_parser(
        "reconciliar",
        help="confere na Sefin as DPS sem resposta conclusiva e baixa XMLs de NFS-e que faltam",
    )

    de = sub.add_parser(
        "descartar",
        help="dá como perdida uma DPS sem resposta que a Sefin confirma não ter recebido",
    )
    de.add_argument("id_dps")

    ca = sub.add_parser("cancelar", help="cancela uma NFS-e (evento e101101)")
    ca.add_argument("chave", help="chave de acesso da NFS-e (50 caracteres)")
    ca.add_argument("--motivo", required=True, choices=list(_MOTIVOS), help="código do motivo")
    ca.add_argument("--justificativa", required=True, help="texto de 15 a 255 caracteres")
    ca.add_argument(
        "--confirmo-producao",
        action="store_true",
        help="obrigatório quando NFS_AMBIENTE=producao (cancelamento tem efeito fiscal)",
    )

    mu = sub.add_parser(
        "municipio",
        help="consulta convênio (e alíquota) do município na API de Parâmetros Municipais",
    )
    mu.add_argument("codigo_ibge", nargs="?", type=_ibge, help="padrão: NFS_MUNICIPIO_IBGE")
    mu.add_argument(
        "--ambiente",
        choices=["homologacao", "producao"],
        help="consulta outro ambiente sem mexer no .env (só leitura, nada é emitido)",
    )
    mu.add_argument("--servico", help="cTribNac (ex.: 170601) para consultar a alíquota do ISS")
    mu.add_argument(
        "--competencia", type=date.fromisoformat, help="AAAA-MM-DD da alíquota (padrão: hoje)"
    )

    si = sub.add_parser(
        "sincronizar",
        help="traz do ADN as notas do CNPJ (emitidas, inclusive no Emissor Web, e recebidas)",
    )
    si.add_argument(
        "--ambiente",
        choices=["homologacao", "producao"],
        help="lê outro ambiente sem mexer no .env (só leitura, nada é emitido)",
    )

    im = sub.add_parser("importar", help="põe no acervo XMLs de NFS-e ou eventos baixados à mão")
    im.add_argument("arquivos", type=Path, nargs="+", help="XMLs de NFS-e ou de eventos")

    li = sub.add_parser("listar", help="lista as notas do acervo local")
    papel = li.add_mutually_exclusive_group()
    papel.add_argument("--recebidas", action="store_true", help="notas em que a empresa é tomadora")
    papel.add_argument("--todas", action="store_true", help="emitidas e recebidas")
    li.add_argument("--mes", type=_mes, help="competência AAAA-MM")
    li.add_argument("--canceladas", action="store_true", help="só as canceladas")
    li.add_argument("--ambiente", choices=["homologacao", "producao"], help="padrão: o do .env")

    da = sub.add_parser("danfse", help="gera o PDF (DANFSe) a partir do XML autorizado da NFS-e")
    da.add_argument("arquivo", type=Path, help="XML da NFS-e autorizada")
    da.add_argument("-o", "--saida", type=Path, help="PDF de saída (padrão: ao lado do XML)")
    marca = da.add_mutually_exclusive_group()
    marca.add_argument("--cancelada", action="store_true", help="marca d'água CANCELADA")
    marca.add_argument("--substituida", action="store_true", help="marca d'água SUBSTITUÍDA")

    args = p.parse_args(argv)
    try:
        if args.cmd == "danfse":  # não precisa de certificado nem de .env
            return _danfse(args)
        return _executar(args)
    except EmissaoIndeterminada as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        print(
            "A nota PODE ter sido gerada. Não emita de novo: rode `notinha reconciliar`.",
            file=sys.stderr,
        )
        return 3
    except EventoIndeterminado as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        print(
            "O cancelamento PODE ter sido registrado. Rode o mesmo comando de novo: ele "
            "confere na Sefin antes de reenviar.",
            file=sys.stderr,
        )
        return 3
    except ValidationError as exc:
        print(f"ERRO: {_descrever(exc)}", file=sys.stderr)
        return 1
    except NfsError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1


def _descrever(exc: ValidationError) -> str:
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


def _executar(args: argparse.Namespace) -> int:
    cfg = Config()  # type: ignore[call-arg]  # lido do ambiente/.env

    if args.cmd == "certificado":
        c = Certificado.carregar(cfg.cert_path, cfg.cert_senha.get_secret_value())
        print(f"CNPJ:     {c.cnpj}\nTitular:  {c.razao_social}")
        print(f"Validade: {c.validade:%d/%m/%Y} ({c.dias_para_vencer} dias)")
        return 0

    if args.cmd == "listar":
        return _listar(cfg, args)
    if args.cmd == "importar":
        return _importar(cfg, args)
    if args.cmd == "sincronizar":
        return _sincronizar(cfg, args)
    if args.cmd == "municipio":
        return _municipio(cfg, args)

    emissor = Emissor.a_partir_de(cfg)
    print(f"Ambiente: {cfg.ambiente.upper()}", file=sys.stderr)

    if args.cmd == "previa":
        print(emissor.previa(_ler_nota(args.arquivo)).decode("utf-8"))
        return 0

    if args.cmd == "emitir":
        if cfg.ambiente == "producao" and not args.confirmo_producao:
            print("Produção exige --confirmo-producao.", file=sys.stderr)
            return 2
        r = emissor.emitir(_ler_nota(args.arquivo))
        print(f"NFS-e gerada. DPS nº {r.numero_dps}\nChave: {r.chave_acesso}")
        for a in r.alertas:
            print(f"Alerta: {a}")
        if r.xml_nfse is None:
            print(
                "Aviso: o XML da NFS-e não foi guardado. Rode `notinha reconciliar` para baixar.",
                file=sys.stderr,
            )
        return 0

    if args.cmd == "consultar":
        dados = emissor.cliente.consultar_nfse(args.chave)
        dados.pop("nfseXmlGZipB64", None)
        print(json.dumps(dados, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "reconciliar":
        resultados = emissor.reconciliar()
        if not resultados:
            print("Nada pendente.")
        for item in resultados:
            if item.erro:
                print(f"{item.id_dps}: sem resposta da Sefin, tente de novo ({item.erro})")
            elif item.chave_acesso is None:
                print(
                    f"{item.id_dps}: a Sefin NÃO gerou NFS-e. Para emitir de novo: "
                    f"`notinha descartar {item.id_dps}` e depois `notinha emitir`."
                )
            else:
                falta = "" if item.xml_nfse_salvo else " (XML ainda não baixado)"
                print(f"{item.id_dps}: autorizada, chave {item.chave_acesso}{falta}")
        return 0

    if args.cmd == "cancelar":
        if cfg.ambiente == "producao" and not args.confirmo_producao:
            print("Produção exige --confirmo-producao.", file=sys.stderr)
            return 2
        rc = emissor.cancelar(args.chave, _MOTIVOS[args.motivo], args.justificativa)
        if rc.ja_estava_cancelada:
            print(f"A NFS-e {rc.chave_acesso} já estava cancelada na Sefin. Registro atualizado.")
        else:
            print(f"NFS-e {rc.chave_acesso} cancelada.")
        if rc.xml_evento is None:
            print(
                "Aviso: a Sefin não devolveu o XML do evento; nada foi guardado.", file=sys.stderr
            )
        return 0

    if args.cmd == "descartar":
        chave = emissor.descartar(args.id_dps)
        if chave:
            print(f"A Sefin GEROU a NFS-e desta DPS (chave {chave}). Nada foi descartado.")
        else:
            print(
                f"DPS {args.id_dps} descartada. O número não volta; "
                "emita a nota de novo com `notinha emitir`."
            )
        return 0

    return 2


def _sincronizar(cfg: Config, args: argparse.Namespace) -> int:
    """Só leitura no ADN. `--ambiente` troca o ambiente apenas desta consulta."""
    if args.ambiente:
        cfg = cfg.model_copy(update={"ambiente": args.ambiente})
    cert = Certificado.carregar(cfg.cert_path, cfg.cert_senha.get_secret_value())
    cliente = ClienteDistribuicao(criar_sessao(cert, cfg.ca_bundle), cfg.url_adn, cfg.timeout)
    acervo = Acervo(Registro(cfg.dados_dir), cfg.cnpj)
    print(f"Ambiente: {cfg.ambiente.upper()} ({cfg.url_adn})", file=sys.stderr)
    r = sincronizar(cliente, acervo, cfg.ambiente)
    print(
        f"Notas novas: {r.novas} | atualizadas: {r.atualizadas} | "
        f"cancelamentos/substituições: {r.eventos} | outros documentos: {r.ignorados}"
    )
    print(f"Lotes lidos: {r.lotes} | último NSU: {r.ultimo_nsu}")
    for aviso in r.avisos:
        print(f"Aviso: {aviso}", file=sys.stderr)
    return 0


def _importar(cfg: Config, args: argparse.Namespace) -> int:
    acervo = Acervo(Registro(cfg.dados_dir), cfg.cnpj)
    falhas = 0
    descricao = {
        "nova": "nota nova",
        "atualizada": "nota já estava no acervo (atualizada)",
        "evento": "evento aplicado",
        "evento_sem_nota": "evento de nota que não está no acervo (importe a nota antes)",
        "ignorado": "ignorado (não é NFS-e nem cancelamento/substituição)",
    }
    for arquivo in args.arquivos:
        try:
            resultado = acervo.guardar(arquivo.read_bytes())
        except OSError as exc:
            print(f"{arquivo}: não deu para ler ({exc.strerror})", file=sys.stderr)
            falhas += 1
            continue
        except AcervoError as exc:
            print(f"{arquivo}: {exc}", file=sys.stderr)
            falhas += 1
            continue
        print(f"{arquivo.name}: {descricao[resultado]}")
    return 1 if falhas else 0


def _listar(cfg: Config, args: argparse.Namespace) -> int:
    ambiente = args.ambiente or cfg.ambiente
    registro = Registro(cfg.dados_dir)
    papel: Papel | None = None if args.todas else "recebida" if args.recebidas else "emitida"
    notas = registro.notas(
        ambiente, papel=papel, mes=args.mes, situacao="cancelada" if args.canceladas else None
    )
    if not notas:
        print(f"Nenhuma nota em {ambiente} com esses filtros.")
        outros = {a: n for a, n in registro.contagem_por_ambiente().items() if a != ambiente}
        for outro, n in outros.items():
            print(f"Há {n} nota(s) em {outro}: use --ambiente {outro}.")
        if not registro.contagem_por_ambiente():
            print("O acervo está vazio: rode `notinha sincronizar` ou `notinha importar`.")
        return 0
    for linha in formatar_notas(notas):
        print(linha)
    return 0


def formatar_notas(notas: Sequence[NotaRegistrada]) -> list[str]:
    """Tabela de texto com uma nota por linha e o total das autorizadas no fim."""
    linhas = [
        f"{'Nº':>6}  {'Emissão':<10}  {'Compet.':<7}  {'Tomador / Prestador':<30}  "
        f"{'Valor':>14}  {'Situação':<11}  {'Origem':<8}  Chave"
    ]
    total = Decimal(0)
    for n in notas:
        outra_parte = n.tomador_nome if n.papel == "emitida" else n.emitente_nome
        emissao = (n.emitida_em or "")[:10]
        emissao = f"{emissao[8:10]}/{emissao[5:7]}/{emissao[:4]}" if len(emissao) == 10 else "-"
        compet = f"{n.competencia[5:7]}/{n.competencia[:4]}" if n.competencia else "-"
        origem = "recebida" if n.papel == "recebida" else n.origem
        linhas.append(
            f"{n.numero or '-':>6}  {emissao:<10}  {compet:<7}  "
            f"{_cortar(outra_parte or '-', 30):<30}  {_reais(n.valor_servico):>14}  "
            f"{n.situacao:<11}  {origem:<8}  {n.chave_acesso}"
        )
        if n.situacao == "autorizada" and n.valor_servico is not None:
            total += n.valor_servico
    autorizadas = sum(1 for n in notas if n.situacao == "autorizada")
    linhas.append(
        f"{len(notas)} nota(s), {autorizadas} autorizada(s). Total das autorizadas: {_reais(total)}"
    )
    return linhas


def _reais(valor: Decimal | None) -> str:
    if valor is None:
        return "-"
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _cortar(texto: str, tamanho: int) -> str:
    return texto if len(texto) <= tamanho else texto[: tamanho - 3] + "..."


def _mes(valor: str) -> str:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", valor):
        raise argparse.ArgumentTypeError("use AAAA-MM, ex.: 2026-11")
    return valor


def _danfse(args: argparse.Namespace) -> int:
    try:
        xml = args.arquivo.read_bytes()
    except OSError as exc:
        print(f"ERRO: não deu para ler {args.arquivo}: {exc.strerror}", file=sys.stderr)
        return 1
    dados = montar(xml)
    situacao: Situacao = (
        "cancelada"
        if args.cancelada
        else "substituida"
        if args.substituida
        else _situacao_registrada(dados.chave)
    )
    saida = args.saida or args.arquivo.with_suffix(".pdf")
    saida.write_bytes(desenhar(dados, situacao))
    marca = f" (marca d'água: {situacao})" if situacao != "normal" else ""
    print(f"DANFSe gerado: {saida}{marca}")
    return 0


def _situacao_registrada(chave: str) -> Situacao:
    """CANCELADA se a nota foi cancelada por este sistema. Sem .env ou sem banco: normal."""
    try:
        cfg = Config()  # type: ignore[call-arg]
    except ValidationError:
        return "normal"
    if not (cfg.dados_dir / "nfs.sqlite3").is_file():  # não cria banco só para consultar
        return "normal"
    linha = Registro(cfg.dados_dir).por_chave(chave)
    return "cancelada" if linha is not None and linha.status == Status.CANCELADA else "normal"


def _municipio(cfg: Config, args: argparse.Namespace) -> int:
    """Só consulta (GET). `--ambiente` troca o ambiente apenas desta consulta."""
    if args.ambiente:
        cfg = cfg.model_copy(update={"ambiente": args.ambiente})
    cert = Certificado.carregar(cfg.cert_path, cfg.cert_senha.get_secret_value())
    api = ClienteParametrizacao(criar_sessao(cert, cfg.ca_bundle), cfg.url_adn, cfg.timeout)
    codigo = args.codigo_ibge or cfg.municipio_ibge
    print(f"Ambiente: {cfg.ambiente.upper()} ({cfg.url_adn})", file=sys.stderr)

    for linha in formatar_convenio(codigo, api.convenio(codigo)):
        print(linha)

    if args.servico:
        servico = codigo_servico_completo(args.servico)
        competencia = args.competencia or date.today()
        aliquotas, mensagem = api.aliquotas(codigo, servico, competencia)
        print(f"\nAlíquota do ISS para {servico} em {competencia:%d/%m/%Y}:")
        if not aliquotas:
            print(f"  nenhuma ({mensagem or 'sem dados'})")
        for a in aliquotas:
            fim = a.fim[:10] if a.fim else "aberta"
            inicio = a.inicio[:10] if a.inicio else "?"
            print(f"  {a.percentual}% (incidência: {a.incidencia}, vigência {inicio} a {fim})")
    return 0


_ROTULOS_CONVENIO = {
    "aderenteAmbienteNacional": "Aderente ao Ambiente de Dados Nacional",
    "aderenteEmissorNacional": "Aderente aos emissores públicos nacionais",
    "situacaoEmissaoPadraoContribuintesRFB": "Situação da emissão padrão (contribuintes RFB)",
    "aderenteMAN": "Aderente ao Módulo de Apuração Nacional",
    "permiteAproveitametoDeCreditos": "Permite aproveitamento de créditos",  # grafia da API
}
_SIM_NAO = {"aderenteAmbienteNacional", "aderenteEmissorNacional", "aderenteMAN"}


def formatar_convenio(codigo: str, conv: Convenio) -> list[str]:
    if not conv.ativo:
        return [
            f"Município {codigo}: convênio NÃO ativo neste ambiente.",
            f"  {conv.mensagem or 'sem mensagem da API'}",
            "  A Sefin não gera NFS-e deste município aqui.",
        ]
    linhas = [f"Município {codigo}: convênio ativo."]
    for chave, valor in conv.parametros.items():
        rotulo = _ROTULOS_CONVENIO.get(chave, chave)
        if chave in _SIM_NAO and valor in (0, 1):
            texto = "sim" if valor == 1 else "NÃO"
        elif isinstance(valor, bool):
            texto = "sim" if valor else "não"
        else:
            texto = str(valor)
        linhas.append(f"  {rotulo}: {texto}")
    adere = conv.aderente_emissor_nacional
    if adere is False:
        linhas.append(
            "→ Sem adesão aos emissores públicos nacionais neste ambiente: a Sefin recusa a "
            "DPS com E0039 (exceto MEI). Quem libera é a prefeitura, no Painel Municipal."
        )
    elif adere is True:
        linhas.append("→ Emissão pela API da Sefin liberada para este município neste ambiente.")
    else:
        linhas.append("→ O campo aderenteEmissorNacional não veio claro; não dá para concluir.")
    return linhas


def _ibge(valor: str) -> str:
    if not re.fullmatch(r"\d{7}", valor):
        raise argparse.ArgumentTypeError("código IBGE tem 7 dígitos")
    return valor


def _ler_nota(caminho: Path) -> Nota:
    return Nota.model_validate_json(caminho.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
