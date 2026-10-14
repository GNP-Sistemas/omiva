import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import Http404
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.formats import number_format
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django_ratelimit.decorators import ratelimit

from gnp_lms.core.models import ConfiguracaoVendas
from gnp_lms.pagamentos.gateways import CobrancaConcluida
from gnp_lms.pagamentos.gateways import CobrancaFalhou
from gnp_lms.pagamentos.gateways import ConsultaFalhou
from gnp_lms.pagamentos.gateways import WebhookInvalido
from gnp_lms.pagamentos.gateways import obter_gateway
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.pagamentos.services import aplicar_status
from gnp_lms.pagamentos.services import conferir_aprovacao
from gnp_lms.pagamentos.services import conferir_transacao
from gnp_lms.pagamentos.services import registrar_id_transacao
from gnp_lms.pagamentos.services import sincronizar_cobranca
from gnp_lms.pagamentos.services import sincronizar_cobrancas_do_pedido
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido

logger = logging.getLogger(__name__)


@method_decorator(
    ratelimit(key="user", rate="10/m", method="POST", block=True), name="post"
)
class PagamentoIniciarView(LoginRequiredMixin, View):
    """Cria um Pagamento para o Pedido informado e inicia a cobrança no
    gateway configurado (settings.PAGAMENTOS_GATEWAY_PADRAO).

    Provedores que hospedam o próprio checkout (`CobrancaCriada.url_pagamento`)
    redirecionam o usuário para lá. Provedores que expõem um client_secret
    para um formulário embutido (ex.: Stripe) renderizam
    `pagamentos/pagamento_checkout_<provedor>.html` — o template varia por
    provedor porque cada um tem seu próprio SDK/JS de front-end; a view e o
    restante do app não sabem qual.

    Nunca há mais de uma cobrança pagável por pedido: o Pedido é travado
    (select_for_update) durante a requisição — ATOMIC_REQUESTS=True já
    fornece a transação — então POSTs simultâneos (duplo clique, refresh,
    duas abas) são serializados; um pedido já pago ou fora do prazo de
    pagamento é recusado; um Pagamento PENDENTE com cobrança ainda aberta
    no provedor é retomado em vez de gerar uma segunda cobrança; e uma
    cobrança já concluída pelo cliente (paga, ou boleto/pix aguardando
    compensação) nunca é cancelada nem substituída (issue #197). Um pedido
    com item que deixou de estar à venda não retoma nem abre cobrança
    (issue #198).
    """

    def post(self, request, *args, **kwargs):
        pedido = get_object_or_404(
            Pedido.objects.select_for_update(),
            pk=kwargs["pedido_pk"],
            usuario=request.user,
        )
        if pedido.pagamentos.filter(status=Pagamento.Status.APROVADO).exists():
            messages.info(request, "Este pedido já está pago.")
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        # Antes de retomar ou criar cobrança: o pedido guarda os preços do
        # checkout e só vale até o fim do prazo, mesmo que a task que cancela
        # os vencidos ainda não tenha passado por ele.
        if pedido.prazo_pagamento_vencido:
            messages.error(
                request,
                "O prazo para pagar este pedido terminou. Adicione os itens ao "
                "carrinho e finalize a compra de novo, com os preços atuais.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        valor_minimo = ConfiguracaoVendas.carregar().valor_minimo_pedido
        if pedido.preco < valor_minimo:
            messages.error(
                request,
                "O valor mínimo para pagamento é "
                f"R$ {number_format(valor_minimo, decimal_pos=2)}.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        fora_de_venda = self._itens_fora_de_venda(pedido)
        gateway = obter_gateway()

        # Travado: um webhook pode estar aprovando este mesmo Pagamento
        # enquanto decidimos cancelá-lo.
        pendente = (
            pedido.pagamentos.select_for_update()
            .filter(provedor=gateway.provedor, status=Pagamento.Status.PENDENTE)
            .exclude(id_externo="")
            .order_by("-pk")
            .first()
        )
        if pendente is not None:
            try:
                cobranca = gateway.recuperar_cobranca(pendente)
            except CobrancaFalhou:
                logger.error(
                    "Falha ao recuperar a cobrança do pagamento #%s.",
                    pendente.pk,
                    exc_info=True,
                )
                return self._falha(request, pedido)
            except CobrancaConcluida:
                return self._cobranca_concluida(request, gateway, pedido, pendente)
            if cobranca is not None:
                if fora_de_venda:
                    return self._fora_de_venda(request, pedido, fora_de_venda)
                return self._responder(request, gateway, pedido, pendente, cobranca)
            # A cobrança antiga não pode mais ser paga (expirou/foi encerrada
            # pelo gateway): fecha o Pagamento e segue para criar um novo.
            aplicar_status(
                pendente,
                Pagamento.Status.CANCELADO,
                origem=PagamentoEvento.Origem.CHECKOUT,
                tipo_evento="cobranca_encerrada",
            )

        if fora_de_venda:
            return self._fora_de_venda(request, pedido, fora_de_venda)

        cupom_esgotado = self._cupom_esgotado(pedido)
        if cupom_esgotado is not None:
            messages.error(
                request,
                f"O cupom {cupom_esgotado.codigo} esgotou enquanto este pedido "
                "aguardava pagamento. Faça um novo pedido.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        pagamento = Pagamento(
            pedido=pedido,
            provedor=gateway.provedor,
            valor=pedido.preco,
        )
        # full_clean() antes de salvar: um DecimalField grava truncando
        # silenciosamente um valor com mais de 2 casas decimais, então sem
        # isso um bug de arredondamento em pedido.preco só apareceria como
        # divergência de centavos na Stripe, nunca como erro aqui.
        pagamento.full_clean()
        pagamento.save()
        try:
            cobranca = gateway.criar_cobranca(
                pagamento,
                self._return_url(request, pagamento),
                expira_em=pedido.prazo_pagamento,
            )
        except CobrancaFalhou:
            # A cobrança nunca chegou a existir no provedor: este Pagamento
            # não tem mais como avançar, então é marcado como cancelado em
            # vez de ficar "pendente" para sempre.
            logger.error(
                "Falha ao criar cobrança para o pagamento #%s.",
                pagamento.pk,
                exc_info=True,
            )
            aplicar_status(
                pagamento,
                Pagamento.Status.CANCELADO,
                origem=PagamentoEvento.Origem.CHECKOUT,
                tipo_evento="cobranca_falhou",
            )
            return self._falha(request, pedido)
        pagamento.id_externo = cobranca.id_externo
        pagamento.save(update_fields=["id_externo"])

        return self._responder(request, gateway, pedido, pagamento, cobranca)

    @staticmethod
    def _cobranca_concluida(request, gateway, pedido, pagamento):
        """O cliente já concluiu a cobrança no provedor: aprova se já foi
        paga (sem esperar o webhook) e, se não, avisa que o pagamento está
        em processamento. Nunca cancela o Pagamento nem cria outra cobrança.
        """
        try:
            sincronizar_cobranca(
                pagamento,
                gateway,
                origem=PagamentoEvento.Origem.CHECKOUT,
                tipo_evento="cobranca_concluida",
            )
        except ConsultaFalhou:
            logger.warning(
                "Falha ao consultar a cobrança concluída do pagamento #%s.",
                pagamento.pk,
                exc_info=True,
            )
        if pagamento.status == Pagamento.Status.APROVADO:
            messages.success(
                request, "Pagamento confirmado! O conteúdo comprado já está liberado."
            )
        else:
            messages.info(
                request,
                "Seu pagamento está em processamento. Não é preciso pagar de novo: "
                "o acesso é liberado assim que o pagamento for confirmado.",
            )
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)

    @staticmethod
    def _itens_fora_de_venda(pedido):
        """Produtos do pedido que deixaram de estar à venda (ver
        ProdutoAVendaMixin) depois do checkout. Barram retomar ou abrir
        cobrança, mas nunca uma cobrança que o cliente já concluiu: o que já
        foi pago é honrado (issue #198).
        """
        itens = pedido.itens.select_related("modulo", "arquivo", "pacote")
        return [item.produto for item in itens if not item.produto.a_venda]

    @staticmethod
    def _fora_de_venda(request, pedido, produtos):
        nomes = ", ".join(f'"{produto}"' for produto in produtos)
        messages.error(
            request,
            f"Este pedido tem itens que não estão mais à venda: {nomes}. Adicione "
            "ao carrinho os itens disponíveis e finalize a compra de novo.",
        )
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)

    @staticmethod
    def _cupom_esgotado(pedido):
        """Um pedido antigo pode ter deixado de reservar o uso do cupom
        (ver Cupom.usos_consumidos) e, enquanto isso, outros pedidos o
        esgotaram. Antes de abrir uma nova cobrança, reconfere cada cupom com
        a linha travada (select_for_update) — serializa dois pedidos antigos
        disputando o último uso, como no checkout — e devolve o primeiro que
        não puder mais ser usado por este pedido (ou None).
        """
        cupons = Cupom.objects.select_for_update().filter(
            pk__in=pedido.descontos.filter(cupom__isnull=False).values("cupom_id")
        )
        for cupom in cupons.order_by("pk"):
            if cupom.esgotado_para(pedido):
                return cupom
        return None

    @staticmethod
    def _return_url(request, pagamento):
        return request.build_absolute_uri(
            reverse(
                "pagamentos:pagamento_retorno", kwargs={"pagamento_pk": pagamento.pk}
            ),
        )

    @staticmethod
    def _falha(request, pedido):
        messages.error(
            request,
            "Não foi possível iniciar o pagamento agora. Tente novamente em instantes.",
        )
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)

    def _responder(self, request, gateway, pedido, pagamento, cobranca):
        if cobranca.url_pagamento:
            return redirect(cobranca.url_pagamento)

        return render(
            request,
            f"pagamentos/pagamento_checkout_{gateway.provedor}.html",
            {
                "pedido": pedido,
                "pagamento": pagamento,
                # Vai para o JS via json_script, nunca interpolado numa string JS.
                "stripe_config": {
                    "publicKey": settings.STRIPE_PUBLIC_KEY,
                    "clientSecret": cobranca.client_secret,
                },
                "return_url": self._return_url(request, pagamento),
            },
        )


class PagamentoRetornoView(LoginRequiredMixin, View):
    """Página de retorno após a confirmação do pagamento no front-end
    (client-side) ou após um redirecionamento do provedor (ex.: 3D Secure).

    O webhook (PagamentoWebhookView) pode ainda não ter chegado quando o
    usuário retorna aqui, então a cobrança é consultada no provedor
    (`sincronizar_cobrancas_do_pedido`), como a Stripe recomenda para a
    página de retorno: um pagamento já pago é aprovado na hora.
    """

    def get(self, request, *args, **kwargs):
        pagamento = get_object_or_404(
            Pagamento,
            pk=kwargs["pagamento_pk"],
            pedido__usuario=request.user,
        )
        em_processamento = False
        if pagamento.status == Pagamento.Status.PENDENTE:
            em_processamento = sincronizar_cobrancas_do_pedido(pagamento.pedido)
            pagamento.refresh_from_db()
        return render(
            request,
            "pagamentos/pagamento_retorno.html",
            {"pagamento": pagamento, "pagamento_em_processamento": em_processamento},
        )


@method_decorator(never_cache, name="get")
@method_decorator(
    ratelimit(key="user", rate="30/m", method="GET", block=True), name="get"
)
class PedidoStatusPagamentoView(LoginRequiredMixin, View):
    """Situação do pagamento de um pedido, em JSON, para o JS das telas de
    "pagamento em processamento" (static/pagamentos/js/status_pagamento.js)
    trocar o estado sozinho quando o pagamento é confirmado (issue #210).

    Só lê o banco, nunca consulta o provedor: quem aprova é o webhook, a
    consulta feita ao abrir a página (#197) e a reconciliação periódica.
    Assim um poll a cada poucos segundos custa uma query, não uma chamada à
    Stripe com a linha do Pagamento travada.

    `status`:
    - "aprovado": algum Pagamento do pedido foi aprovado;
    - "pendente": ainda há cobrança PENDENTE no provedor;
    - "recusado": nenhuma das duas (recusada, cancelada ou expirada).
    """

    def get(self, request, *args, **kwargs):
        pedido = get_object_or_404(Pedido, pk=kwargs["pedido_pk"], usuario=request.user)
        pagamentos = pedido.pagamentos.all()
        if pagamentos.filter(status=Pagamento.Status.APROVADO).exists():
            status = "aprovado"
        elif (
            pagamentos.filter(status=Pagamento.Status.PENDENTE)
            .exclude(id_externo="")
            .exists()
        ):
            status = "pendente"
        else:
            status = "recusado"
        return JsonResponse({"status": status})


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
            logger.warning(
                "Webhook %s: assinatura ou payload inválido.",
                gateway.provedor,
                exc_info=True,
            )
            return HttpResponseBadRequest("Webhook inválido.")

        if evento.ignorar:
            logger.info(
                "Webhook %s: evento %s (%s) ignorado pelo gateway.",
                gateway.provedor,
                evento.id_evento_externo,
                evento.tipo_evento,
            )
            return HttpResponse(status=200)

        # select_for_update + atomic: a Stripe reentrega webhooks (timeout,
        # 5xx, etc.), então duas entregas do mesmo evento podem chegar quase
        # simultaneamente. Travar a linha do Pagamento serializa as duas: a
        # segunda só roda depois que a primeira gravou seu PagamentoEvento,
        # e então é reconhecida como duplicada pelo id_evento_externo. A
        # tabela de transições em aplicar_status cuida do resto (eventos
        # fora de ordem, "resend" pelo Dashboard, etc.).
        with transaction.atomic():
            try:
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
            except Http404:
                # Responde 200: para a Stripe, 404 é falha e ela reentrega o
                # mesmo evento por até 3 dias, contaminando as métricas de
                # saúde do endpoint. Um Pagamento não encontrado (ambiente
                # errado, registro perdido) não vai se resolver com
                # reentrega — só fica registrado no log para investigação.
                logger.warning(
                    "Webhook %s: pagamento não encontrado (pagamento_id=%s, id_externo=%r, "
                    "tipo_evento=%s, id_evento_externo=%s).",
                    gateway.provedor,
                    evento.pagamento_id,
                    evento.id_externo,
                    evento.tipo_evento,
                    evento.id_evento_externo,
                )
                return HttpResponse(status=200)

            if (
                evento.id_evento_externo
                and pagamento.eventos.filter(
                    id_evento_externo=evento.id_evento_externo
                ).exists()
            ):
                logger.info(
                    "Webhook %s (%s) já processado para o pagamento #%s; ignorando reentrega.",
                    evento.id_evento_externo,
                    evento.tipo_evento,
                    pagamento.pk,
                )
                return HttpResponse(status=200)

            try:
                transacao_confere = conferir_transacao(gateway, pagamento, evento)
            except ConsultaFalhou:
                # 500: a Stripe reentrega e a consulta é tentada de novo.
                logger.warning(
                    "Webhook %s: falha ao consultar a transação do pagamento #%s "
                    "para conferir o evento %s.",
                    gateway.provedor,
                    pagamento.pk,
                    evento.id_evento_externo,
                    exc_info=True,
                )
                return HttpResponse(status=500)
            if not transacao_confere:
                # 200: reentregar não muda a transação do evento. Nada é
                # gravado no Pagamento — o evento é de outra cobrança.
                return HttpResponse(status=200)

            # Antes de aplicar o status, para que o id da transação fique
            # gravado mesmo quando a transição é recusada (ex.: "resend" de
            # checkout.session.completed de um pagamento aprovado antes de
            # o campo existir).
            registrar_id_transacao(pagamento, evento.id_transacao_externo)

            # Uma divergência mantém o Pagamento PENDENTE, mas o evento é
            # gravado e a resposta continua 200: reentregar o mesmo evento
            # não mudaria o que a Stripe cobrou.
            aplicar_status(
                pagamento,
                conferir_aprovacao(pagamento, evento.status, evento.cobrado),
                origem=PagamentoEvento.Origem.WEBHOOK,
                tipo_evento=evento.tipo_evento,
                payload=evento.payload,
                id_evento_externo=evento.id_evento_externo,
            )

        return HttpResponse(status=200)
