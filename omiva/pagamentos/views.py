import logging

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.http import HttpResponseBadRequest
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django_ratelimit.decorators import ratelimit

from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import de_centavos
from omiva.afiliados.services import afiliado_da_cobranca
from omiva.financeiro.services import ContaAusente
from omiva.pagamentos.gateways import CobrancaConcluida
from omiva.pagamentos.gateways import CobrancaFalhou
from omiva.pagamentos.gateways import ConsultaFalhou
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways import TipoCheckout
from omiva.pagamentos.gateways import WebhookInvalido
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.pagamentos.gateways.base import MEIOS_DO_CHECKOUT
from omiva.pagamentos.models import Pagamento
from omiva.pagamentos.models import PagamentoEvento
from omiva.pagamentos.services import aplicar_status
from omiva.pagamentos.services import comprador_do_pedido
from omiva.pagamentos.services import processar_evento
from omiva.pagamentos.services import sincronizar_cobranca
from omiva.pagamentos.services import sincronizar_cobrancas_do_pedido
from omiva.vendas.acesso import pedidos_do_comprador
from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido

logger = logging.getLogger(__name__)


class IniciarPagamentoMixin:
    """Cria um Pagamento para um Pedido e inicia a cobrança no gateway padrão
    escolhido no painel (`provedor_padrao`), pelo meio escolhido no POST
    (`meio`: Pix ou cartão; `parcelas` e `token_cartao` no cartão). Usado
    pela página do pedido (`PagamentoIniciarView`) e pelo checkout por
    produto (vendas.views_checkout), que fecha o pedido e paga no mesmo POST.

    A página de pagamento vem do adaptador (`config_checkout`), por tipo e
    sem nada do provedor nos templates: redirecionamento para a página do
    provedor, QR Code de Pix (`pagamento_checkout_pix.html`) ou o
    formulário de cartão da Omiva (`pagamento_checkout_cartao.html`), cujo
    JS de tokenização é do adaptador e manda só o token (`token_cartao`) de
    volta para esta view. Só essas páginas recebem a CSP estendida com as
    origens que o adaptador declara. Sem gateway padrão, o pagamento é
    recusado com uma mensagem.

    O valor cobrado é o rateio do pedido (financeiro.rateio): o preço à
    vista, mais os juros no cartão parcelado. O Rateio é gravado junto com
    o Pagamento, com as taxas do painel daquele momento.

    Nunca há mais de uma cobrança pagável por pedido: o Pedido é travado
    (select_for_update) durante a requisição — ATOMIC_REQUESTS=True já
    fornece a transação — então POSTs simultâneos (duplo clique, refresh,
    duas abas) são serializados; um pedido já pago ou fora do prazo de
    pagamento é recusado; um Pagamento PENDENTE com cobrança ainda aberta
    no provedor é retomado em vez de gerar uma segunda cobrança, qualquer
    que seja o meio escolhido agora; e uma cobrança já concluída pelo
    cliente (paga, ou boleto/pix aguardando compensação) nunca é cancelada
    nem substituída (issue #197). Um pedido com item que deixou de estar à
    venda não retoma nem abre cobrança (issue #198).
    """

    def iniciar_pagamento(self, request, pedido):
        """`pedido` precisa vir travado (select_for_update)."""
        if pedido.pagamentos.filter(status=Pagamento.Status.APROVADO).exists():
            messages.info(request, "Este pedido já está pago.")
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        # Antes de retomar ou criar cobrança: o pedido guarda os preços do
        # checkout e só vale até o fim do prazo, mesmo que a task que cancela
        # os vencidos ainda não tenha passado por ele.
        if pedido.prazo_pagamento_vencido:
            messages.error(
                request,
                "O prazo para pagar este pedido terminou. Faça uma nova compra, "
                "com os preços atuais.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        provedor = provedor_padrao()
        if not provedor:
            messages.error(
                request,
                "O pagamento pelo site ainda não está disponível: nenhum gateway "
                "de pagamento configurado.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        fora_de_venda = self._itens_fora_de_venda(pedido)
        gateway = obter_gateway(provedor)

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

        escolha = self._escolha(request, gateway, pedido)
        if escolha is None:
            messages.error(request, "Escolha um meio de pagamento válido.")
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)
        meio, parcelas, token_cartao = escolha

        afiliado = afiliado_da_cobranca(pedido, gateway.provedor)
        try:
            produtor = financeiro.produtor_do_pedido(pedido)
            calculo = financeiro.calcular_para_pedido(
                pedido, parcelas=parcelas, com_afiliado=afiliado is not None
            )
        except RateioInvalido as erro:
            logger.error("Pedido #%s sem rateio possível: %s", pedido.pk, erro)
            messages.error(
                request, "Não foi possível calcular o pagamento deste pedido."
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)
        if calculo.total_centavos < gateway.capacidades.valor_minimo_centavos:
            messages.error(
                request,
                "O valor deste pedido está abaixo do mínimo aceito pelo meio de "
                "pagamento.",
            )
            return redirect("vendas:pedido_detalhar", pk=pedido.pk)

        if meio == Meio.CARTAO and not token_cartao:
            return self._formulario_cartao(request, gateway, pedido, parcelas)

        pagamento = Pagamento(
            pedido=pedido,
            provedor=gateway.provedor,
            valor=de_centavos(calculo.total_centavos),
            meio=meio,
            parcelas=parcelas,
        )
        # full_clean() antes de salvar: um DecimalField grava truncando
        # silenciosamente um valor com mais de 2 casas decimais, então sem
        # isso um bug de arredondamento só apareceria como divergência de
        # centavos no provedor, nunca como erro aqui.
        pagamento.full_clean()
        pagamento.save()
        rateio = financeiro.registrar_rateio(pagamento, calculo, produtor, afiliado)
        try:
            cobranca = gateway.criar_cobranca(
                pagamento,
                self._return_url(request, pagamento),
                expira_em=pedido.prazo_pagamento,
                rateio=financeiro.partes_para_gateway(rateio),
                comprador=comprador_do_pedido(pedido),
                token_cartao=token_cartao,
            )
        except CobrancaFalhou, ContaAusente:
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
    def _escolha(request, gateway, pedido):
        """(meio, parcelas, token do cartão) do POST, ou None se o meio não
        é oferecido pelo checkout e pelo gateway, ou o parcelamento não está
        entre os oferecidos (`opcoes_do_pedido`). Sem meio no POST, Pix."""
        meio = request.POST.get("meio") or Meio.PIX
        if meio not in MEIOS_DO_CHECKOUT or meio not in gateway.capacidades.meios:
            return None
        try:
            parcelas = int(request.POST.get("parcelas") or 1)
        except ValueError:
            return None
        if meio == Meio.CARTAO:
            oferecidas = {o.parcelas for o in opcoes_do_pedido(pedido, gateway)}
            if parcelas not in oferecidas:
                return None
        elif parcelas != 1:
            return None
        return meio, parcelas, request.POST.get("token_cartao", "").strip()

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
        Produto.a_venda) depois do checkout. Barram retomar ou abrir
        cobrança, mas nunca uma cobrança que o cliente já concluiu: o que já
        foi pago é honrado (issue #198).
        """
        itens = pedido.itens.select_related("produto__produtor__usuario")
        return [item.produto for item in itens if not item.produto.a_venda]

    @staticmethod
    def _fora_de_venda(request, pedido, produtos):
        nomes = ", ".join(f'"{produto}"' for produto in produtos)
        messages.error(
            request,
            f"Este pedido tem itens que não estão mais à venda: {nomes}. Faça uma "
            "nova compra com os itens disponíveis.",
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

    def _formulario_cartao(self, request, gateway, pedido, parcelas):
        """Formulário de cartão da Omiva, com o JS de tokenização do
        adaptador: os dados do cartão ficam no navegador e só o token volta
        para esta view."""
        config = gateway.config_checkout(Meio.CARTAO)
        response = render(
            request,
            "pagamentos/pagamento_checkout_cartao.html",
            {
                "pedido": pedido,
                "opcoes_parcelas": opcoes_do_pedido(pedido, gateway),
                "parcelas_escolhidas": parcelas,
                "checkout": config,
                "scripts": [url_do_script(script) for script in config.scripts],
            },
        )
        return com_csp_do_checkout(response, config)

    def _responder(self, request, gateway, pedido, pagamento, cobranca):
        if cobranca.url_pagamento:
            return redirect(cobranca.url_pagamento)

        config = gateway.config_checkout(pagamento.meio)
        if config.tipo != TipoCheckout.PIX:
            # Cartão já cobrado (sem 3D Secure): a página de retorno consulta
            # o provedor e mostra o resultado.
            return redirect("pagamentos:pagamento_retorno", pagamento_pk=pagamento.pk)
        response = render(
            request,
            "pagamentos/pagamento_checkout_pix.html",
            {
                "pedido": pedido,
                "pagamento": pagamento,
                "cobranca": cobranca,
                "scripts": [url_do_script(script) for script in config.scripts],
            },
        )
        return com_csp_do_checkout(response, config)


@method_decorator(
    ratelimit(key="user_or_ip", rate="10/m", method="POST", block=True),
    name="post",
)
class PagamentoIniciarView(IniciarPagamentoMixin, View):
    """Pagar (ou retomar o pagamento de) um pedido já fechado, pela página
    do pedido. Vale para a conta logada e para o pedido guardado na sessão
    (compra sem conta, vendas.acesso)."""

    def post(self, request, *args, **kwargs):
        pedido = get_object_or_404(
            pedidos_do_comprador(request, Pedido.objects.select_for_update()),
            pk=kwargs["pedido_pk"],
        )
        return self.iniciar_pagamento(request, pedido)


def opcoes_do_pedido(pedido, gateway) -> list[financeiro.OpcaoParcelamento]:
    """Parcelamentos no cartão oferecidos para o pedido, com as parcelas sem
    juros e a comissão do afiliado gravadas nele no checkout."""
    return financeiro.opcoes_de_parcelamento(
        pedido.preco,
        parcelas_sem_juros=pedido.parcelas_sem_juros,
        parcelas_max=gateway.capacidades.parcelas_max,
        comissao_afiliado=pedido.comissao_afiliado,
    )


def url_do_script(script: str) -> str:
    """Script do adaptador: URL absoluta do provedor, ou arquivo estático."""
    return script if script.startswith("https://") else static(script)


def com_csp_do_checkout(response, config):
    """Soma à CSP desta resposta (e só desta) as origens que o adaptador
    declara para a página de pagamento. Respeita o modo da CSP
    (DJANGO_CSP_MODO): sem política ativa, nada é acrescentado."""
    if not config.origens_csp:
        return response
    for atributo, base in (
        ("_csp_config", settings.SECURE_CSP),
        ("_csp_ro_config", settings.SECURE_CSP_REPORT_ONLY),
    ):
        if base:
            politica = {diretiva: list(valores) for diretiva, valores in base.items()}
            for diretiva, origens in config.origens_csp.items():
                politica.setdefault(diretiva, [])
                politica[diretiva] += [
                    o for o in origens if o not in politica[diretiva]
                ]
            setattr(response, atributo, politica)
    return response


@method_decorator(
    ratelimit(key="user_or_ip", rate="30/m", method="GET", block=True), name="get"
)
class PagamentoRetornoView(View):
    """Página de retorno após a confirmação do pagamento no front-end
    (client-side) ou após um redirecionamento do provedor (ex.: 3D Secure).

    O webhook (PagamentoWebhookView) pode ainda não ter chegado quando o
    usuário retorna aqui, então a cobrança é consultada no provedor
    (`sincronizar_cobrancas_do_pedido`): um pagamento já pago é aprovado na
    hora.
    """

    def get(self, request, *args, **kwargs):
        pagamento = get_object_or_404(
            Pagamento,
            pk=kwargs["pagamento_pk"],
            pedido__in=pedidos_do_comprador(request),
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
    ratelimit(key="user_or_ip", rate="30/m", method="GET", block=True), name="get"
)
class PedidoStatusPagamentoView(View):
    """Situação do pagamento de um pedido, em JSON, para o JS das telas de
    "pagamento em processamento" (static/pagamentos/js/status_pagamento.js)
    trocar o estado sozinho quando o pagamento é confirmado (issue #210).

    Só lê o banco, nunca consulta o provedor: quem aprova é o webhook, a
    consulta feita ao abrir a página (#197) e a reconciliação periódica.
    Assim um poll a cada poucos segundos custa uma query, não uma chamada à
    provedor com a linha do Pagamento travada.

    `status`:
    - "aprovado": algum Pagamento do pedido foi aprovado;
    - "pendente": ainda há cobrança PENDENTE no provedor;
    - "recusado": nenhuma das duas (recusada, cancelada ou expirada).
    """

    def get(self, request, *args, **kwargs):
        pedido = get_object_or_404(
            pedidos_do_comprador(request), pk=kwargs["pedido_pk"]
        )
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

        return HttpResponse(status=processar_evento(gateway, evento))
