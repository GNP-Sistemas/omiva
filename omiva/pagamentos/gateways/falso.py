"""GatewayFalso: um provedor simulado, sem rede, para os testes e o
ambiente local (registrado com PAGAMENTOS_GATEWAY_FALSO; pagamentos.E003
recusa o boot com ele e DEBUG=False).

Não guarda estado em memória: o web e o worker do Celery rodam em processos
separados no ambiente local. O resultado de uma cobrança fica no próprio
`id_externo` (cartão aprovado ou recusado na criação, Pix pendente até a
simulação), e recebedor e saldo são lidos do banco da Omiva. As páginas de
simulação (views_falso.py) aprovam ou recusam um Pix e a verificação de
identidade gerando o mesmo evento que um webhook geraria.

Também serve de base para os gateways de teste que precisam de um
comportamento específico: herdam daqui e sobrescrevem só o que mudam.
"""

import hashlib
import hmac
import json
from datetime import timedelta

from django.conf import settings
from django.urls import NoReverseMatch
from django.urls import reverse

from omiva.pagamentos.gateways.base import Assunto
from omiva.pagamentos.gateways.base import Capacidades
from omiva.pagamentos.gateways.base import CobrancaConcluida
from omiva.pagamentos.gateways.base import CobrancaCriada
from omiva.pagamentos.gateways.base import CobrancaFalhou
from omiva.pagamentos.gateways.base import Comprador
from omiva.pagamentos.gateways.base import ConfigCheckout
from omiva.pagamentos.gateways.base import EstornoFalhou
from omiva.pagamentos.gateways.base import EstornoInformado
from omiva.pagamentos.gateways.base import EventoWebhook
from omiva.pagamentos.gateways.base import Meio
from omiva.pagamentos.gateways.base import PagamentoGateway
from omiva.pagamentos.gateways.base import ParteRateio
from omiva.pagamentos.gateways.base import Recebedor
from omiva.pagamentos.gateways.base import RepasseCriado
from omiva.pagamentos.gateways.base import Saldo
from omiva.pagamentos.gateways.base import SituacaoCobranca
from omiva.pagamentos.gateways.base import SituacaoRecebedor
from omiva.pagamentos.gateways.base import StatusRepasse
from omiva.pagamentos.gateways.base import TipoCheckout
from omiva.pagamentos.gateways.base import ValorCobrado
from omiva.pagamentos.gateways.base import WebhookInvalido

# Token que o JS de tokenização falso gera para um cartão terminado em 0002:
# a cobrança é recusada. Qualquer outro token aprova.
TOKEN_RECUSADO = "tok_falso_recusar"
CABECALHO_ASSINATURA = "HTTP_X_GATEWAY_FALSO_ASSINATURA"

_APROVADO = "aprovado"
_RECUSADO = "recusado"
_PENDENTE = "pendente"


def assinar(corpo: bytes) -> str:
    """Assinatura HMAC-SHA256 de um webhook falso (com a SECRET_KEY)."""
    return hmac.new(settings.SECRET_KEY.encode(), corpo, hashlib.sha256).hexdigest()


class GatewayFalso(PagamentoGateway):
    provedor = "falso"
    nome = "Gateway falso (só desenvolvimento)"
    capacidades = Capacidades(
        split_n_recebedores=True,
        repasse_controlado=True,
        meios=frozenset(Meio.values),
        parcelas_max=12,
        estorno_parcial=True,
        valor_minimo_centavos=100,
    )

    def __init__(self):
        # Chamadas recebidas, para os testes conferirem: (método, argumentos).
        self.chamadas: list[tuple[str, dict]] = []

    def _registrar(self, metodo: str, **argumentos) -> None:
        self.chamadas.append((metodo, argumentos))

    # Cobrança
    # --------------------------------------------------------------------------

    def config_checkout(self, meio):
        if meio == Meio.PIX:
            return ConfigCheckout(tipo=TipoCheckout.PIX)
        if meio == Meio.CARTAO:
            return ConfigCheckout(
                tipo=TipoCheckout.CARTAO,
                scripts=("pagamentos/js/tokenizacao_falsa.js",),
                chave_publica="pk_falso",
            )
        return ConfigCheckout(tipo=TipoCheckout.REDIRECIONAMENTO)

    def criar_cobranca(
        self, pagamento, return_url, *, expira_em, rateio, comprador, token_cartao=""
    ):
        self._registrar(
            "criar_cobranca",
            pagamento=pagamento,
            expira_em=expira_em,
            rateio=rateio,
            comprador=comprador,
            token_cartao=token_cartao,
        )
        _conferir_rateio(rateio, _centavos(pagamento.valor), CobrancaFalhou)
        _conferir_comprador(comprador)
        if pagamento.meio == Meio.CARTAO:
            if not token_cartao:
                msg = "Cobrança no cartão sem token."
                raise CobrancaFalhou(msg)
            resultado = _RECUSADO if token_cartao == TOKEN_RECUSADO else _APROVADO
        else:
            resultado = _PENDENTE
        return self._cobranca(pagamento, f"cob_falso_{pagamento.pk}_{resultado}")

    def _cobranca(self, pagamento, id_externo):
        if pagamento.meio == Meio.PIX:
            return CobrancaCriada(
                id_externo=id_externo,
                pix_copia_e_cola=f"00020126580014br.gov.bcb.pix.falso.{pagamento.pk}",
                url_simulacao=_url_ou_none(
                    "pagamentos:gateway_falso_cobranca", pagamento_pk=pagamento.pk
                ),
            )
        if pagamento.meio == Meio.BOLETO:
            return CobrancaCriada(
                id_externo=id_externo,
                url_pagamento=_url_ou_none(
                    "pagamentos:gateway_falso_cobranca", pagamento_pk=pagamento.pk
                ),
            )
        return CobrancaCriada(id_externo=id_externo)

    def recuperar_cobranca(self, pagamento):
        self._registrar("recuperar_cobranca", pagamento=pagamento)
        resultado = _resultado(pagamento)
        if resultado == _APROVADO or pagamento.status != "pendente":
            raise CobrancaConcluida
        if resultado == _RECUSADO:
            return None
        return self._cobranca(pagamento, pagamento.id_externo)

    def consultar_status(self, pagamento):
        self._registrar("consultar_status", pagamento=pagamento)
        status = pagamento.status
        if status == "pendente":
            status = _resultado(pagamento)
        return SituacaoCobranca(
            status=status,
            cobrado=_cobrado(pagamento),
            concluida=status != "pendente",
        )

    def consultar_id_transacao(self, pagamento):
        self._registrar("consultar_id_transacao", pagamento=pagamento)
        if pagamento.status == "aprovado" or _resultado(pagamento) == _APROVADO:
            return f"tr_falso_{pagamento.pk}"
        return ""

    def prazos_liquidacao(self, meio, parcelas, aprovado_em):
        if meio == Meio.CARTAO:
            return [
                aprovado_em + timedelta(days=30 * i) for i in range(1, parcelas + 1)
            ]
        if meio == Meio.BOLETO:
            return [aprovado_em + timedelta(days=1)]
        return [aprovado_em]

    def estornar(self, pagamento, *, centavos, rateio, chave):
        self._registrar(
            "estornar",
            pagamento=pagamento,
            centavos=centavos,
            rateio=rateio,
            chave=chave,
        )
        if not pagamento.id_transacao_externo:
            msg = "Pagamento sem transação."
            raise EstornoFalhou(msg)
        _conferir_rateio(rateio, centavos, EstornoFalhou)
        return f"est_falso_{hashlib.sha256(chave.encode()).hexdigest()[:16]}"

    def consultar_estorno_disputa(self, pagamento):
        self._registrar("consultar_estorno_disputa", pagamento=pagamento)
        return pagamento.status

    # Recebedores, saldo e repasse
    # --------------------------------------------------------------------------

    def criar_recebedor(self, usuario, *, chave):
        self._registrar("criar_recebedor", usuario=usuario, chave=chave)
        return Recebedor(
            id_externo=f"rec_falso_{usuario.pk}", situacao=SituacaoRecebedor.PENDENTE
        )

    def link_verificacao(self, id_recebedor):
        self._registrar("link_verificacao", id_recebedor=id_recebedor)
        return reverse(
            "pagamentos:gateway_falso_recebedor", kwargs={"id_recebedor": id_recebedor}
        )

    def consultar_recebedor(self, id_recebedor):
        from omiva.financeiro.models import ContaRecebimento

        self._registrar("consultar_recebedor", id_recebedor=id_recebedor)
        conta = ContaRecebimento.objects.filter(
            provedor=self.provedor, id_externo=id_recebedor
        ).first()
        situacao = conta.situacao if conta else SituacaoRecebedor.PENDENTE
        return Recebedor(id_externo=id_recebedor, situacao=situacao)

    def consultar_saldo(self, id_recebedor):
        from omiva.financeiro.models import ContaRecebimento
        from omiva.financeiro.services import saldo

        self._registrar("consultar_saldo", id_recebedor=id_recebedor)
        conta = ContaRecebimento.objects.filter(
            provedor=self.provedor, id_externo=id_recebedor
        ).first()
        if conta is None:
            return Saldo(0, 0)
        no_livro = saldo(conta.usuario, self.provedor)
        return Saldo(no_livro.disponivel_centavos, no_livro.a_liberar_centavos)

    def criar_repasse(self, id_recebedor, centavos, *, chave):
        self._registrar(
            "criar_repasse", id_recebedor=id_recebedor, centavos=centavos, chave=chave
        )
        return RepasseCriado(
            id_externo=f"rep_falso_{hashlib.sha256(chave.encode()).hexdigest()[:16]}",
            status=StatusRepasse.PENDENTE,
        )

    # Webhook
    # --------------------------------------------------------------------------

    def processar_webhook(self, request):
        corpo = request.body
        assinatura = request.META.get(CABECALHO_ASSINATURA, "")
        if not hmac.compare_digest(assinatura, assinar(corpo)):
            msg = "Assinatura do webhook falso inválida."
            raise WebhookInvalido(msg)
        try:
            dados = json.loads(corpo)
            return evento_de_payload(dados)
        except (ValueError, KeyError, TypeError) as erro:
            msg = "Payload do webhook falso inválido."
            raise WebhookInvalido(msg) from erro


def evento_de_payload(dados: dict) -> EventoWebhook:
    """Normaliza o payload JSON de um webhook falso (o formato que
    `payload_de_cobranca` e as páginas de simulação geram)."""
    assunto = dados["assunto"]
    if assunto == Assunto.RECEBEDOR:
        return EventoWebhook(
            id_externo="",
            status="",
            tipo_evento="recebedor.atualizado",
            payload=dados,
            id_evento_externo=dados.get("id_evento", ""),
            assunto=assunto,
            id_recebedor=dados["id_recebedor"],
            situacao_recebedor=dados["situacao"],
        )
    if assunto == Assunto.REPASSE:
        return EventoWebhook(
            id_externo="",
            status="",
            tipo_evento="repasse.atualizado",
            payload=dados,
            id_evento_externo=dados.get("id_evento", ""),
            assunto=assunto,
            id_repasse=dados["id_repasse"],
            status_repasse=dados["status"],
        )
    cobrado = dados.get("cobrado")
    estorno = dados.get("estorno")
    return EventoWebhook(
        id_externo=dados.get("id_cobranca", ""),
        pagamento_id=dados.get("pagamento_id"),
        status=dados["status"],
        tipo_evento=f"cobranca.{dados['status']}",
        payload=dados,
        id_evento_externo=dados.get("id_evento", ""),
        id_transacao_externo=dados.get("id_transacao", ""),
        cobrado=ValorCobrado(cobrado["centavos"], cobrado["moeda"], cobrado["metadata"])
        if cobrado
        else None,
        estorno=EstornoInformado(estorno["id"], estorno["centavos"])
        if estorno
        else None,
    )


def payload_de_cobranca(
    pagamento, status: str, *, estorno: tuple[str, int] | None = None
) -> dict:
    """Payload do webhook falso que leva `pagamento` a `status` (opcionalmente
    confirmando um estorno `(id, centavos)`), como o simulador e os testes o
    enviam."""
    cobrado = _cobrado(pagamento)
    return {
        "assunto": Assunto.COBRANCA,
        "id_evento": f"evt_falso_{pagamento.pk}_{status}_{estorno[0] if estorno else ''}",
        "id_cobranca": pagamento.id_externo,
        "status": status,
        "id_transacao": f"tr_falso_{pagamento.pk}",
        "cobrado": {
            "centavos": cobrado.centavos,
            "moeda": cobrado.moeda,
            "metadata": cobrado.metadata,
        },
        "estorno": {"id": estorno[0], "centavos": estorno[1]} if estorno else None,
    }


def _resultado(pagamento) -> str:
    return (
        pagamento.id_externo.rsplit("_", 1)[-1] if pagamento.id_externo else _PENDENTE
    )


def _centavos(valor) -> int:
    from omiva.financeiro.rateio import para_centavos

    return para_centavos(valor)


def _cobrado(pagamento) -> ValorCobrado:
    from omiva.pagamentos.services import MOEDA
    from omiva.pagamentos.services import metadata_da_cobranca

    return ValorCobrado(
        centavos=_centavos(pagamento.valor),
        moeda=MOEDA,
        metadata=metadata_da_cobranca(pagamento),
    )


def _conferir_rateio(
    rateio: list[ParteRateio], centavos: int, erro: type[Exception]
) -> None:
    """Um provedor de verdade recusa um split que não soma o valor: o falso
    também, para os testes pegarem um rateio errado."""
    if sum(parte.centavos for parte in rateio) != centavos:
        msg = f"Rateio soma {sum(p.centavos for p in rateio)}, esperado {centavos}."
        raise erro(msg)
    if sum(1 for parte in rateio if parte.paga_taxas) != 1:
        msg = "Exatamente uma parte do rateio paga as taxas."
        raise erro(msg)


def _conferir_comprador(comprador: Comprador) -> None:
    """Um provedor de verdade recusa a cobrança sem os dados do cliente (o
    Pix e o antifraude exigem): o falso também."""
    faltando = [
        campo
        for campo in ("nome", "email", "documento", "telefone")
        if not getattr(comprador, campo)
    ]
    if faltando:
        msg = f"Comprador sem {', '.join(faltando)}."
        raise CobrancaFalhou(msg)


def _url_ou_none(nome: str, **kwargs) -> str | None:
    try:
        return reverse(nome, kwargs=kwargs)
    except NoReverseMatch:
        return None


__all__ = [
    "CABECALHO_ASSINATURA",
    "TOKEN_RECUSADO",
    "GatewayFalso",
    "assinar",
    "evento_de_payload",
    "payload_de_cobranca",
]
