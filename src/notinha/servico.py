"""Orquestra a emissão: reserva número → monta → assina → envia → registra.

É aqui que mora a regra de idempotência. Ninguém deve chamar ClienteSefin.emitir direto.

Fronteira que importa: tudo o que falha ANTES do POST é NAO_ENVIADA (seguro, nada saiu);
tudo o que fica sem resposta DEPOIS do POST é INDETERMINADA (pode ter virado NFS-e).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .acervo import Acervo, AcervoError
from .assinatura import assinar
from .certificado import Certificado
from .cliente import ClienteSefin
from .config import Config
from .dps import DadosPrestador, construir_dps, gerar_id_dps, serializar
from .erros import (
    ConfiguracaoError,
    EmissaoIndeterminada,
    ErroComunicacao,
    EventoIndeterminado,
    OperacaoRecusada,
    RejeicaoSefin,
)
from .evento import (
    COD_CANCELAMENTO,
    MotivoCancelamento,
    construir_cancelamento,
    e_cancelamento_da_chave,
    inscricao_da_chave,
    validar_chave,
)
from .modelos import Nota, RespostaEmissao
from .registro import Registro, Status
from .transporte import criar_sessao

# Tempo mínimo entre a última atualização de uma DPS sem resposta e o descarte dela. Evita
# descartar uma DPS que a Sefin ainda estava processando quando a conexão caiu (e aí a nota
# reemitida com número novo sairia em duplicidade). Margem de engenharia, não regra fiscal.
_ESPERA_PARA_DESCARTAR = timedelta(minutes=30)


@dataclass(frozen=True)
class Reconciliacao:
    id_dps: str
    chave_acesso: str | None = None  # None: a Sefin não gerou NFS-e para esta DPS
    xml_nfse_salvo: bool = False
    erro: str | None = None  # a Sefin não respondeu: não dá para saber, tentar de novo


@dataclass(frozen=True)
class RespostaCancelamento:
    chave_acesso: str
    identificador: str  # Id da DPS, ou a chave se a nota não saiu deste sistema
    xml_evento: str | None  # None: a Sefin aceitou mas não devolveu o XML do evento
    ja_estava_cancelada: bool = False


@dataclass
class Emissor:
    config: Config
    certificado: Certificado
    cliente: ClienteSefin
    registro: Registro

    @classmethod
    def a_partir_de(cls, config: Config) -> Emissor:
        cert = Certificado.carregar(config.cert_path, config.cert_senha.get_secret_value())
        cert.garantir_valido()
        if cert.cnpj != config.cnpj:
            raise ConfiguracaoError(
                f"CNPJ do certificado ({cert.cnpj}) difere do configurado ({config.cnpj})."
            )
        sessao = criar_sessao(cert, config.ca_bundle)
        return cls(
            config=config,
            certificado=cert,
            cliente=ClienteSefin(sessao, config.url_sefin, config.timeout),
            registro=Registro(config.dados_dir),
        )

    @property
    def prestador(self) -> DadosPrestador:
        return DadosPrestador(
            cnpj=self.config.cnpj,
            municipio_ibge=self.config.municipio_ibge,
            regime_apuracao_sn=self.config.regime_apuracao_sn,
            percentual_simples=self.config.percentual_simples,
        )

    def previa(self, nota: Nota) -> bytes:
        """DPS assinada com o próximo número, SEM reservar nem enviar."""
        numero = self.registro.proximo_numero(self.config.ambiente, self.config.serie_dps)
        return self._montar(nota, numero)

    def emitir(self, nota: Nota) -> RespostaEmissao:
        """Emite a nota. `xml_nfse` None na resposta = autorizada, mas o XML não veio nem deu
        para baixar; `reconciliar` busca depois."""
        cfg = self.config
        numero, id_dps = self.registro.reservar(
            cfg.ambiente,
            cfg.serie_dps,
            lambda n: gerar_id_dps(cfg.municipio_ibge, cfg.cnpj, cfg.serie_dps, n),
        )
        try:
            dps = self._montar(nota, numero)
            self.registro.salvar_xml(id_dps, "dps", dps)
        except Exception as exc:
            # Nada saiu daqui. O número fica perdido (regra 5), mas não há o que conferir.
            self.registro.atualizar(id_dps, Status.NAO_ENVIADA, erro=f"{type(exc).__name__}: {exc}")
            raise

        try:
            ret = self.cliente.emitir(id_dps, dps)
        except RejeicaoSefin as exc:
            self.registro.atualizar(id_dps, Status.REJEITADA, erro=str(exc))
            raise
        except EmissaoIndeterminada as exc:
            self.registro.atualizar(id_dps, Status.INDETERMINADA, erro=str(exc))
            try:
                achado = self._recuperar(id_dps)
            except ErroComunicacao:
                achado = None
            if achado is None:
                raise
            chave, xml = achado
            return RespostaEmissao(
                id_dps=id_dps, numero_dps=numero, chave_acesso=chave, xml_nfse=xml
            )

        self.registro.atualizar(id_dps, Status.AUTORIZADA, chave=ret.chave_acesso)
        if ret.xml_nfse:
            self._guardar_nfse(id_dps, ret.xml_nfse)
            xml_nfse: str | None = ret.xml_nfse
        else:
            xml_nfse = self._baixar_xml_nfse(id_dps, ret.chave_acesso)
        return RespostaEmissao(
            id_dps=id_dps,
            numero_dps=numero,
            chave_acesso=ret.chave_acesso,
            xml_nfse=xml_nfse,
            alertas=tuple(ret.alertas),
        )

    def reconciliar(self) -> list[Reconciliacao]:
        """Confere na Sefin as DPS sem resposta conclusiva e baixa XMLs de NFS-e que faltam.

        Uma falha de comunicação vira um item com `erro` e não interrompe os demais.
        """
        ambiente = self.config.ambiente
        # Lido antes do laço: o que for recuperado agora já tenta baixar o XML lá dentro.
        sem_xml = [(i, c) for i, c, amb in self.registro.autorizadas_sem_xml() if amb == ambiente]
        resultado = []
        for id_dps, amb in self.registro.pendentes():
            if amb != ambiente:
                continue
            try:
                achado = self._recuperar(id_dps)
            except ErroComunicacao as exc:
                resultado.append(Reconciliacao(id_dps, erro=str(exc)))
                continue
            if achado is None:
                resultado.append(Reconciliacao(id_dps))
            else:
                chave, xml = achado
                resultado.append(Reconciliacao(id_dps, chave, xml_nfse_salvo=xml is not None))
        for id_dps, chave in sem_xml:
            xml = self._baixar_xml_nfse(id_dps, chave)
            resultado.append(Reconciliacao(id_dps, chave, xml_nfse_salvo=xml is not None))
        return resultado

    def descartar(self, id_dps: str) -> str | None:
        """Dá como perdida uma DPS sem resposta que a Sefin confirma não ter virado NFS-e.

        Nada é reenviado aqui (regra 4): o número não volta (regra 5) e a nota tem de ser
        emitida de novo, com número novo, por `emitir`.

        Devolve a chave de acesso se, na conferência, a Sefin tinha gerado a NFS-e: nesse
        caso a DPS vira AUTORIZADA e nada é descartado. Sem resposta da Sefin, levanta
        ErroComunicacao e não mexe em nada.
        """
        linha = self.registro.obter(id_dps)
        if linha is None:
            raise OperacaoRecusada(f"DPS {id_dps} não existe no registro.")
        if linha.ambiente != self.config.ambiente:
            raise OperacaoRecusada(
                f"DPS {id_dps} é de {linha.ambiente}; o ambiente atual é {self.config.ambiente}."
            )
        if linha.status not in (Status.INDETERMINADA, Status.RESERVADA):
            raise OperacaoRecusada(
                f"DPS {id_dps} está {linha.status}: só se descarta DPS sem resposta da Sefin."
            )
        falta = linha.atualizado_em + _ESPERA_PARA_DESCARTAR - datetime.now().astimezone()
        if falta > timedelta(0):
            minutos = int(falta.total_seconds() // 60) + 1
            raise OperacaoRecusada(
                f"DPS {id_dps} ficou sem resposta há pouco tempo. Aguarde {minutos} min e "
                "rode `notinha reconciliar` antes de descartar."
            )

        achado = self._recuperar(id_dps)
        if achado is not None:
            return achado[0]
        self.registro.atualizar(
            id_dps,
            Status.DESCARTADA,
            erro=f"Sefin confirmou que não gerou NFS-e. Antes: {linha.erro or linha.status}",
        )
        return None

    def cancelar(
        self, chave: str, motivo: MotivoCancelamento, justificativa: str
    ) -> RespostaCancelamento:
        """Registra o cancelamento (evento e101101) de uma NFS-e do CNPJ configurado.

        Antes de enviar, pergunta à Sefin se o cancelamento já existe: por isso rodar de novo
        depois de uma falha é seguro, e o POST do evento nunca é repetido sozinho. Vale também
        para nota que não saiu deste sistema (ex.: Emissor Web), desde que seja do mesmo CNPJ.
        """
        chave = validar_chave(chave)
        if inscricao_da_chave(chave) != self.config.cnpj:
            raise OperacaoRecusada(
                "A chave é de NFS-e de outro emitente; só se cancela nota própria."
            )
        linha = self.registro.por_chave(chave)
        if linha is not None:
            if linha.ambiente != self.config.ambiente:
                raise OperacaoRecusada(
                    f"A NFS-e {chave} é de {linha.ambiente}; o ambiente atual é "
                    f"{self.config.ambiente}."
                )
            if linha.status not in (Status.AUTORIZADA, Status.CANCELADA):
                raise OperacaoRecusada(f"A DPS {linha.id_dps} está {linha.status}.")
        identificador = linha.id_dps if linha else chave
        producao = self.config.ambiente == "producao"
        # Valida e monta antes de qualquer chamada: justificativa curta não chega à Sefin.
        pedido = construir_cancelamento(
            chave, self.config.cnpj, motivo, justificativa, producao=producao
        )

        existente = self._cancelamento_na_sefin(chave)
        if existente is not None:
            self._marcar_cancelada(chave, identificador, linha is not None, existente)
            return RespostaCancelamento(chave, identificador, existente, ja_estava_cancelada=True)

        assinado = assinar(serializar(pedido), self.certificado)
        self.registro.salvar_xml(identificador, "pedido_cancelamento", assinado)
        try:
            xml_evento = self.cliente.registrar_evento(chave, assinado).xml_evento
        except EventoIndeterminado:
            try:
                xml_evento = self._cancelamento_na_sefin(chave)
            except ErroComunicacao:
                xml_evento = None
            if xml_evento is None:
                raise
        self._marcar_cancelada(chave, identificador, linha is not None, xml_evento)
        return RespostaCancelamento(chave, identificador, xml_evento)

    def _cancelamento_na_sefin(self, chave: str) -> str | None:
        """XML do cancelamento já registrado na Sefin, ou None se não há."""
        ret = self.cliente.consultar_evento(chave, COD_CANCELAMENTO)
        if ret is None or ret.xml_evento is None:
            return None
        if not e_cancelamento_da_chave(ret.xml_evento, chave):
            raise ErroComunicacao("A Sefin devolveu um evento que não é o cancelamento desta nota.")
        return ret.xml_evento

    def _marcar_cancelada(
        self, chave: str, identificador: str, tem_dps: bool, xml_evento: str | None
    ) -> None:
        if tem_dps:
            self.registro.atualizar(identificador, Status.CANCELADA)
        self.registro.marcar_situacao(chave, "cancelada")
        if xml_evento:
            self.registro.salvar_xml(identificador, "cancelamento", xml_evento)

    def _recuperar(self, id_dps: str) -> tuple[str, str | None] | None:
        """Pergunta à Sefin se esta DPS virou NFS-e: (chave, xml) ou None se não virou.

        Levanta ErroComunicacao quando não dá para saber.
        """
        chave = self.cliente.chave_por_dps(id_dps)
        if not chave:
            return None
        self.registro.atualizar(id_dps, Status.AUTORIZADA, chave=chave)
        return chave, self._baixar_xml_nfse(id_dps, chave)

    def _baixar_xml_nfse(self, id_dps: str, chave: str) -> str | None:
        """Busca e guarda o XML da NFS-e. Falha aqui não é falha da emissão: a nota já
        existe, fica AUTORIZADA sem XML e `reconciliar` tenta de novo."""
        try:
            xml = self.cliente.consultar_nfse(chave).get("xml_nfse")
        except (ErroComunicacao, ValueError):  # ValueError: base64/gzip/utf-8 malformado
            return None
        if not xml:
            return None
        self._guardar_nfse(id_dps, str(xml))
        return str(xml)

    def _guardar_nfse(self, id_dps: str, xml: str) -> None:
        """Guarda o XML autorizado e põe a nota no acervo (`notinha listar`).

        Se o XML não der para resumir, ele é guardado mesmo assim: guardar o XML (regra 7)
        vale mais do que a linha no acervo, que a sincronização completa depois.
        """
        try:
            Acervo(self.registro, self.config.cnpj).guardar(xml)
        except AcervoError:
            self.registro.salvar_xml(id_dps, "nfse", xml)

    def _montar(self, nota: Nota, numero: int) -> bytes:
        dps = construir_dps(
            nota,
            self.prestador,
            serie=self.config.serie_dps,
            numero=numero,
            producao=self.config.ambiente == "producao",
        )
        return assinar(serializar(dps), self.certificado)
