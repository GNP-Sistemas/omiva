from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from gnp_lms.pagamentos.gateways import CobrancaFalhou
from gnp_lms.pagamentos.gateways import WebhookInvalido
from gnp_lms.pagamentos.gateways import obter_gateway
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoHistorico


class PagamentoIniciarView(LoginRequiredMixin, View):
    """Cria um Pagamento para o Pedido informado e inicia a cobrança no
    gateway configurado (settings.PAGAMENTOS_GATEWAY_PADRAO).

    Provedores que hospedam o próprio checkout (`CobrancaCriada.url_pagamento`)
    redirecionam o usuário para lá. Provedores que expõem um client_secret
    para um formulário embutido (ex.: Stripe) renderizam
    `pagamentos/pagamento_checkout_<provedor>.html` — o template varia por
    provedor porque cada um tem seu próprio SDK/JS de front-end; a view e o
    restante do app não sabem qual.
    """

    def post(self, request, *args, **kwargs):
        pedido = get_object_or_404(Pedido, pk=kwargs["pedido_pk"], usuario=request.user)
        gateway = obter_gateway()

        pagamento = Pagamento.objects.create(
            pedido=pedido,
            provedor=gateway.provedor,
            valor=pedido.preco,
        )
        return_url = request.build_absolute_uri(
            reverse("pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}),
        )
        try:
            cobranca = gateway.criar_cobranca(pagamento, return_url)
        except CobrancaFalhou:
            # A cobrança nunca chegou a existir no provedor: este Pagamento
            # não tem mais como avançar, então é marcado como cancelado em
            # vez de ficar "pendente" para sempre.
            pagamento.status = Pagamento.Status.CANCELADO
            pagamento.save(update_fields=["status", "data_atualizacao"])
            messages.error(
                request,
                "Não foi possível iniciar o pagamento agora. Tente novamente em instantes.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)
        pagamento.id_externo = cobranca.id_externo
        pagamento.save(update_fields=["id_externo"])

        if cobranca.url_pagamento:
            return redirect(cobranca.url_pagamento)

        return render(
            request,
            f"pagamentos/pagamento_checkout_{gateway.provedor}.html",
            {
                "pedido": pedido,
                "pagamento": pagamento,
                "client_secret": cobranca.client_secret,
                "stripe_public_key": settings.STRIPE_PUBLIC_KEY,
                "return_url": return_url,
            },
        )


class PagamentoRetornoView(LoginRequiredMixin, View):
    """Página de retorno após a confirmação do pagamento no front-end
    (client-side) ou após um redirecionamento do provedor (ex.: 3D Secure).

    Não é a fonte da verdade sobre o status do pagamento — isso é sempre o
    webhook (PagamentoWebhookView), que pode ainda não ter chegado quando o
    usuário retorna aqui. Esta página só mostra o status já conhecido no
    banco no momento da requisição.
    """

    def get(self, request, *args, **kwargs):
        pagamento = get_object_or_404(
            Pagamento,
            pk=kwargs["pagamento_pk"],
            pedido__usuario=request.user,
        )
        return render(request, "pagamentos/pagamento_retorno.html", {"pagamento": pagamento})


@method_decorator(csrf_exempt, name="dispatch")
class PagamentoWebhookView(View):
    """Endpoint chamado pelo provedor de pagamento (não pelo navegador do
    usuário), por isso é isento de CSRF: a autenticidade é validada pela
    assinatura do próprio provedor dentro de gateway.processar_webhook.
    """

    def post(self, request, *args, **kwargs):
        try:
            gateway = obter_gateway(kwargs["provedor"])
        except ValueError:
            return HttpResponseBadRequest("Provedor de pagamento desconhecido.")

        try:
            evento = gateway.processar_webhook(request)
        except WebhookInvalido:
            return HttpResponseBadRequest("Webhook inválido.")

        if evento.ignorar:
            return HttpResponse(status=200)

        # select_for_update + atomic: a Stripe reentrega webhooks (timeout,
        # 5xx, etc.), então duas entregas do mesmo evento podem chegar quase
        # simultaneamente. Sem travar a linha, ambas passariam pelo check de
        # "evento.status != pagamento.status" antes de qualquer uma gravar,
        # duplicando o PedidoHistorico e a chamada a conceder/revogar_acesso.
        with transaction.atomic():
            if evento.pagamento_id is not None:
                pagamento = get_object_or_404(
                    Pagamento.objects.select_for_update(),
                    provedor=gateway.provedor,
                    pk=evento.pagamento_id,
                )
            else:
                pagamento = get_object_or_404(
                    Pagamento.objects.select_for_update(),
                    provedor=gateway.provedor,
                    id_externo=evento.id_externo,
                )
            PagamentoEvento.objects.create(
                pagamento=pagamento,
                tipo_evento=evento.tipo_evento,
                payload=evento.payload,
            )

            if evento.status != pagamento.status:
                pagamento.status = evento.status
                pagamento.save(update_fields=["status", "data_atualizacao"])
                if evento.status == Pagamento.Status.APROVADO:
                    PedidoHistorico.objects.create(pedido=pagamento.pedido, status_novo="pago")
                    pagamento.pedido.conceder_acesso()
                elif evento.status == Pagamento.Status.ESTORNADO:
                    PedidoHistorico.objects.create(pedido=pagamento.pedido, status_novo="estornado")
                    pagamento.pedido.revogar_acesso()

        return HttpResponse(status=200)
