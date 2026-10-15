from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.formats import number_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import CreateView
from django.views.generic import DeleteView
from django.views.generic import DetailView
from django.views.generic import ListView
from django.views.generic import UpdateView
from django_ratelimit.decorators import ratelimit

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.models import Modulo
from gnp_lms.core.emails import agendar_email
from gnp_lms.core.mixins import MENSAGEM_FORM_INVALIDO
from gnp_lms.core.mixins import MensagemFormInvalidoMixin
from gnp_lms.core.mixins import MensagemSucessoMixin
from gnp_lms.core.models import ConfiguracaoVendas
from gnp_lms.pagamentos.models import Pagamento
from gnp_lms.pagamentos.models import PagamentoEvento
from gnp_lms.pagamentos.services import aplicar_status
from gnp_lms.pagamentos.services import sincronizar_cobrancas_do_pedido
from gnp_lms.vendas.forms import CarrinhoCupomForm
from gnp_lms.vendas.forms import CupomForm
from gnp_lms.vendas.forms import PedidoAdminForm
from gnp_lms.vendas.forms import PedidoItemFormSet
from gnp_lms.vendas.forms import PromocaoForm
from gnp_lms.vendas.forms import PromocaoItemFormSet
from gnp_lms.vendas.mixins import CarrinhoMixin
from gnp_lms.vendas.mixins import PedidoDoUsuarioMixin
from gnp_lms.vendas.models import Carrinho
from gnp_lms.vendas.models import CarrinhoDesconto
from gnp_lms.vendas.models import CarrinhoItem
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import Pedido
from gnp_lms.vendas.models import PedidoDesconto
from gnp_lms.vendas.models import PedidoHistorico
from gnp_lms.vendas.models import PedidoItem
from gnp_lms.vendas.models import PedidoItemAcrescimo
from gnp_lms.vendas.models import PedidoItemDesconto
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.tasks import enviar_email_pedido_criado

PRODUTO_MODELS = {"modulo": Modulo, "arquivo": Arquivo, "pacote": Pacote}


def _redirect_carrinho(request):
    """Redireciona para request.POST['next'] se for uma URL seguro do
    próprio site, senão para a página do carrinho. Usado pelas ações de
    remover item / aplicar cupom para que o mini-carrinho em modal (que
    pode ser aberto em qualquer página) não tire o usuário de onde estava.
    """
    next_url = request.POST.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("vendas:carrinho_detalhar")


def _avisar_reprecificacao(request, reprecificacao):
    """Transforma o resultado de Carrinho.reprecificar em mensagens."""
    for produto in reprecificacao.itens_removidos:
        messages.warning(
            request,
            f'"{produto}" não está mais à venda e foi removido do carrinho.',
        )
    for produto, anterior, novo in reprecificacao.precos_alterados:
        messages.warning(
            request,
            f"O preço de {produto} mudou de R$ {number_format(anterior, decimal_pos=2)} "
            f"para R$ {number_format(novo, decimal_pos=2)}.",
        )
    for promocao in reprecificacao.promocoes_removidas:
        messages.warning(request, f"A promoção {promocao.nome} não está mais vigente.")
    for promocao in reprecificacao.promocoes_aplicadas:
        messages.info(request, f"A promoção {promocao.nome} foi aplicada.")
    if reprecificacao.total_mudou:
        messages.warning(
            request,
            "O valor do carrinho foi atualizado de "
            f"R$ {number_format(reprecificacao.preco_anterior, decimal_pos=2)} para "
            f"R$ {number_format(reprecificacao.preco_novo, decimal_pos=2)}.",
        )


class CarrinhoDetalharView(CarrinhoMixin, DetailView):
    model = Carrinho
    template_name = "vendas/carrinho_detalhar.html"
    context_object_name = "carrinho"

    def get_object(self, queryset=None):
        carrinho = self.get_carrinho()
        # Mostra sempre o valor atual (preço/promoção/cupom de agora), para
        # o checkout raramente precisar devolver o usuário para cá.
        _avisar_reprecificacao(self.request, carrinho.reprecificar())
        return carrinho


class CarrinhoItemAdicionarView(CarrinhoMixin, View):
    def post(self, request, *args, **kwargs):
        carrinho = self.get_carrinho()
        produto_campo = self._produto_do_post(request)
        if produto_campo is None:
            messages.error(
                request, "Informe um módulo, arquivo ou pacote para adicionar."
            )
            return redirect("vendas:carrinho_detalhar")

        campo, produto_id = produto_campo
        produto = PRODUTO_MODELS[campo].objects.a_venda().filter(pk=produto_id).first()
        if produto is None:
            # Mesma resposta para pk inexistente e produto fora de venda: não
            # revela o nome de rascunhos/pacotes inativos a quem chuta pks.
            messages.error(request, "Este produto não está disponível para venda.")
            return redirect("vendas:carrinho_detalhar")

        with transaction.atomic():
            item = CarrinhoItem(
                carrinho=carrinho, preco=produto.preco, **{campo: produto}
            )
            item.full_clean()
            item.save()
            item.aplicar_promocao_vigente()
            carrinho.recalcular_preco()
        messages.success(request, f'"{produto}" adicionado ao carrinho.')
        return redirect("vendas:carrinho_detalhar")

    @staticmethod
    def _produto_do_post(request):
        for campo in PRODUTO_MODELS:
            produto_id = request.POST.get(f"{campo}_id")
            if produto_id:
                return campo, produto_id
        return None


class CarrinhoItemRemoverView(CarrinhoMixin, View):
    def post(self, request, *args, **kwargs):
        carrinho = self.get_carrinho()
        item = get_object_or_404(CarrinhoItem, pk=kwargs["item_pk"], carrinho=carrinho)
        produto = item.produto
        item.delete()

        carrinho.recalcular_preco()
        messages.success(request, f'"{produto}" removido do carrinho.')
        return _redirect_carrinho(request)


@method_decorator(
    [
        # Por IP: barra força bruta de códigos vinda de várias contas (ou
        # anônima) atrás do mesmo IP.
        ratelimit(key="ip", rate="10/m", method="POST", block=True),
        # Por usuário (com fallback pra IP se anônimo): barra uma conta só
        # tentando por vários IPs/proxies.
        ratelimit(key="user_or_ip", rate="10/m", method="POST", block=True),
    ],
    name="post",
)
class CarrinhoCupomAplicarView(CarrinhoMixin, View):
    """Aplica um cupom ao carrinho. Regra: um cupom por carrinho — aplicar
    outro substitui o anterior; aplicar o mesmo de novo não faz nada. O
    limite de uso (uso_maximo) é checado aqui só para dar feedback cedo;
    quem o consome de fato, com lock, é PedidoCheckoutView.
    """

    def post(self, request, *args, **kwargs):
        carrinho = self.get_carrinho()
        form = CarrinhoCupomForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Informe um código de cupom.")
            return _redirect_carrinho(request)

        cupom = Cupom.objects.filter(codigo=form.cleaned_data["codigo"]).first()
        if cupom is None or not cupom.vigente:
            messages.error(request, "Cupom inválido ou expirado.")
            return _redirect_carrinho(request)

        if cupom.esgotado:
            messages.error(request, "Cupom esgotado.")
            return _redirect_carrinho(request)

        if carrinho.descontos.filter(cupom=cupom).exists():
            messages.info(request, f"O cupom {cupom.codigo} já está aplicado.")
            return _redirect_carrinho(request)

        with transaction.atomic():
            # Substitui qualquer outro cupom e recalcula para que o desconto
            # seja calculado sobre o valor restante do carrinho (itens já
            # com descontos/acréscimos próprios), nunca empilhado.
            carrinho.descontos.filter(cupom__isnull=False).delete()
            carrinho.recalcular_preco()

            desconto = CarrinhoDesconto(
                carrinho=carrinho,
                cupom=cupom,
                valor=cupom.calcular_desconto(carrinho.preco),
            )
            desconto.full_clean()
            desconto.save()
            carrinho.recalcular_preco()

        messages.success(request, f"Cupom {cupom.codigo} aplicado.")
        return _redirect_carrinho(request)


@method_decorator(
    ratelimit(key="user", rate="10/m", method="POST", block=True), name="post"
)
class PedidoCheckoutView(LoginRequiredMixin, CarrinhoMixin, View):
    """Converte o carrinho atual em um Pedido. O carrinho não é apagado
    (fica como snapshot/rastreabilidade), a sessão apenas passa a apontar
    para um carrinho novo.
    """

    def post(self, request, *args, **kwargs):
        carrinho = self.get_carrinho()
        if not carrinho.itens.exists():
            messages.error(request, "Carrinho vazio.")
            return redirect("vendas:carrinho_detalhar")

        with transaction.atomic():
            # O pedido nasce com os valores de agora, não com os snapshots
            # do carrinho. Se o total mudou, o usuário confere antes de
            # pagar (em vez de ser cobrado diferente sem aviso).
            reprecificacao = carrinho.reprecificar()
            _avisar_reprecificacao(request, reprecificacao)
            if reprecificacao.total_mudou or reprecificacao.itens_removidos:
                return redirect("vendas:carrinho_detalhar")
            if not self._revalidar_cupons(request, carrinho):
                return redirect("vendas:carrinho_detalhar")

            # Abaixo do mínimo da Stripe o pedido ficaria preso ou, em valor
            # zero, poderia ser aprovado sem cobrança alguma. Checado de novo
            # em PagamentoIniciarView, como defesa em profundidade.
            valor_minimo = ConfiguracaoVendas.carregar().valor_minimo_pedido
            if carrinho.preco < valor_minimo:
                messages.error(
                    request,
                    "O valor mínimo para finalizar a compra é "
                    f"R$ {number_format(valor_minimo, decimal_pos=2)}.",
                )
                return redirect("vendas:carrinho_detalhar")

            pedido = Pedido.objects.create(usuario=request.user, carrinho=carrinho)

            for item in carrinho.itens.all():
                pedido_item = PedidoItem.objects.create(
                    pedido=pedido,
                    modulo=item.modulo,
                    arquivo=item.arquivo,
                    pacote=item.pacote,
                    preco=item.preco,
                )
                PedidoItemDesconto.objects.bulk_create(
                    PedidoItemDesconto(
                        pedido_item=pedido_item,
                        promocao=desconto.promocao,
                        valor=desconto.valor,
                    )
                    for desconto in item.descontos.all()
                )
                PedidoItemAcrescimo.objects.bulk_create(
                    PedidoItemAcrescimo(pedido_item=pedido_item, valor=acrescimo.valor)
                    for acrescimo in item.acrescimos.all()
                )

            PedidoDesconto.objects.bulk_create(
                PedidoDesconto(
                    pedido=pedido,
                    cupom=desconto.cupom,
                    promocao=desconto.promocao,
                    valor=desconto.valor,
                )
                for desconto in carrinho.descontos.all()
            )

            pedido.recalcular_preco()
            PedidoHistorico.objects.create(pedido=pedido, status_novo="criado")
            agendar_email(enviar_email_pedido_criado, pedido.pk)

        del request.session["carrinho_id"]
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)

    @staticmethod
    def _revalidar_cupons(request, carrinho):
        """Reconfere cada cupom do carrinho com a linha do Cupom travada
        (select_for_update): entre aplicar no carrinho e fechar o pedido o
        cupom pode ter sido desativado, expirado ou esgotado por outro
        checkout. O lock serializa dois checkouts disputando o último uso —
        o segundo só conta os usos depois que o primeiro gravou o seu
        PedidoDesconto. Devolve False (e remove o cupom do carrinho) se
        algum não estiver mais disponível.
        """
        descontos = carrinho.descontos.filter(cupom__isnull=False)
        for desconto in descontos:
            cupom = Cupom.objects.select_for_update().get(pk=desconto.cupom_id)
            if not cupom.vigente or cupom.esgotado:
                messages.error(
                    request, f"O cupom {cupom.codigo} não está mais disponível."
                )
                desconto.delete()
                carrinho.recalcular_preco()
                return False
        return True


class PedidoUsuarioListarView(LoginRequiredMixin, ListView):
    model = Pedido
    template_name = "vendas/pedido_usuario_listar.html"
    context_object_name = "pedidos"

    def get_queryset(self):
        return Pedido.objects.filter(usuario=self.request.user).order_by(
            "-data_criacao"
        )


class PedidoDetalharView(LoginRequiredMixin, PedidoDoUsuarioMixin, DetailView):
    model = Pedido
    template_name = "vendas/pedido_detalhar.html"
    context_object_name = "pedido"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Antes de olhar o banco: o webhook pode estar atrasado, e oferecer
        # "Pagar agora" para uma cobrança já paga ou em compensação levaria
        # o cliente a pagar de novo (issue #197).
        context["pagamento_em_processamento"] = sincronizar_cobrancas_do_pedido(
            self.object
        )
        context["tem_pagamento_aprovado"] = self.object.pagamentos.filter(
            status=Pagamento.Status.APROVADO,
        ).exists()
        context["prazo_pagamento_vencido"] = self.object.prazo_pagamento_vencido
        return context


class PedidoAdminCriarView(PermissionRequiredMixin, View):
    """Permite que um membro da equipe crie um pedido em nome de um usuário
    (ex.: venda por telefone, cortesia). Com "pular pagamento" marcado, o
    pedido é criado já como pago — sem chamar nenhum gateway — e o acesso
    ao conteúdo é concedido imediatamente; um Pagamento provedor=MANUAL é
    registrado e aprovado por `aplicar_status`, para manter o histórico de
    "tentativas de pagamento" e os efeitos da aprovação (evento, acesso,
    e-mail) iguais aos do resto do fluxo. Sem a flag, o pedido é criado normal e
    o próprio usuário paga depois pelo fluxo comum (botão "Pagar agora").
    """

    template_name = "vendas/pedido_admin_criar.html"
    permission_required = ["vendas.add_pedido"]

    def _formset(self, data=None):
        return PedidoItemFormSet(
            data, queryset=PedidoItem.objects.none(), prefix="itens"
        )

    def _render(self, form, formset):
        return render(
            self.request, self.template_name, {"form": form, "formset": formset}
        )

    def get(self, request, *args, **kwargs):
        return self._render(PedidoAdminForm(), self._formset())

    def post(self, request, *args, **kwargs):
        form = PedidoAdminForm(request.POST)
        formset = self._formset(request.POST)

        if not (form.is_valid() and formset.is_valid()):
            messages.error(request, MENSAGEM_FORM_INVALIDO)
            return self._render(form, formset)

        produtos = [
            item_form.cleaned_data["produto"]
            for item_form in formset
            if item_form.cleaned_data.get("produto") is not None
        ]
        if not produtos:
            messages.error(request, "Adicione ao menos um item ao pedido.")
            return self._render(form, formset)

        # Mesma regra do carrinho: o item guarda o preço cheio e a promoção
        # vigente entra como desconto do item, então o pedido cobra o
        # `preco_promocional` mostrado na vitrine (e na prévia da tela).
        itens = []
        for produto in produtos:
            promocao = Promocao.vigente_para(produto)
            desconto = (
                promocao.calcular_desconto(produto.preco)
                if promocao
                else Decimal("0.00")
            )
            itens.append((produto, promocao, desconto))

        pular_pagamento = form.cleaned_data["pular_pagamento"]
        if not pular_pagamento:
            # Sem "pular pagamento" o usuário paga pela Stripe, que recusa
            # valores abaixo do mínimo (e a lista inclui produtos fora de
            # venda, até de preço zero). Mesma regra do checkout.
            total = sum(
                (produto.preco - desconto for produto, _, desconto in itens),
                Decimal("0.00"),
            )
            valor_minimo = ConfiguracaoVendas.carregar().valor_minimo_pedido
            if total < valor_minimo:
                messages.error(
                    request,
                    "O valor mínimo de um pedido a pagar é "
                    f"R$ {number_format(valor_minimo, decimal_pos=2)}. Para "
                    'uma cortesia, marque "pular pagamento".',
                )
                return self._render(form, formset)

        with transaction.atomic():
            pedido = Pedido.objects.create(usuario=form.cleaned_data["usuario"])
            for produto, promocao, desconto in itens:
                pedido_item = PedidoItem.objects.create(
                    pedido=pedido,
                    **{produto.tipo_produto: produto},
                    preco=produto.preco,
                )
                if promocao:
                    PedidoItemDesconto.objects.create(
                        pedido_item=pedido_item, promocao=promocao, valor=desconto
                    )

            pedido.recalcular_preco()

            if pular_pagamento:
                pagamento = Pagamento(
                    pedido=pedido,
                    provedor=Pagamento.Provedor.MANUAL,
                    valor=pedido.preco,
                )
                pagamento.full_clean()
                pagamento.save()
                # Aprovado pela máquina de estados, como os outros: grava o
                # PagamentoEvento, o histórico "pago", concede o acesso e
                # envia o e-mail de pagamento confirmado. Sem travar a linha:
                # ninguém fora desta transação vê o Pagamento ainda.
                aplicar_status(
                    pagamento,
                    Pagamento.Status.APROVADO,
                    origem=PagamentoEvento.Origem.ADMIN,
                    tipo_evento="pular_pagamento",
                )
            else:
                PedidoHistorico.objects.create(pedido=pedido, status_novo="criado")
                agendar_email(enviar_email_pedido_criado, pedido.pk)

        messages.success(request, f"Pedido #{pedido.pk} criado com sucesso.")
        return redirect("vendas:pedido_detalhar", pk=pedido.pk)


class CupomListarAdminView(PermissionRequiredMixin, ListView):
    model = Cupom
    template_name = "vendas/cupom_listar_admin.html"
    context_object_name = "cupons"
    permission_required = ["vendas.view_cupom"]


class CupomCriarView(
    PermissionRequiredMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, CreateView
):
    model = Cupom
    template_name = "vendas/cupom_form.html"
    form_class = CupomForm
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.add_cupom"]
    success_message = 'Cupom "%(objeto)s" criado com sucesso.'


class CupomAtualizarView(
    PermissionRequiredMixin, MensagemSucessoMixin, MensagemFormInvalidoMixin, UpdateView
):
    model = Cupom
    template_name = "vendas/cupom_form.html"
    form_class = CupomForm
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.change_cupom"]
    success_message = 'Cupom "%(objeto)s" atualizado com sucesso.'


class CupomExcluirView(PermissionRequiredMixin, MensagemSucessoMixin, DeleteView):
    model = Cupom
    template_name = "vendas/cupom_excluir.html"
    success_url = reverse_lazy("vendas:cupom_listar_admin")
    permission_required = ["vendas.delete_cupom"]
    success_message = 'Cupom "%(objeto)s" excluído com sucesso.'


class PromocaoListarAdminView(PermissionRequiredMixin, ListView):
    model = Promocao
    template_name = "vendas/promocao_listar_admin.html"
    context_object_name = "promocoes"
    permission_required = ["vendas.view_promocao"]


class PromocaoDetalharView(PermissionRequiredMixin, DetailView):
    model = Promocao
    template_name = "vendas/promocao_detalhar.html"
    context_object_name = "promocao"
    permission_required = ["vendas.view_promocao"]


class PromocaoItensMixin(MensagemFormInvalidoMixin):
    """Edita os produtos da promoção (PromocaoItemFormSet) junto com ela e
    salva os dois na mesma transação.

    form_valid devolve o redirect sem passar pelo super(), então a mensagem
    de sucesso (`success_message`) é enviada aqui, depois do commit. Com o
    form principal inválido o formset nem é validado (form_invalid já avisa);
    com só o formset inválido, o aviso de erro sai daqui.
    """

    def get_formset(self):
        data = self.request.POST if self.request.method == "POST" else None
        return PromocaoItemFormSet(data, instance=self.object, prefix="itens")

    def get_context_data(self, **kwargs):
        kwargs.setdefault("formset", self.get_formset())
        return super().get_context_data(**kwargs)

    def form_valid(self, form):
        formset = self.get_formset()
        if not formset.is_valid():
            messages.error(self.request, self.mensagem_form_invalido)
            return self.render_to_response(
                self.get_context_data(form=form, formset=formset)
            )
        with transaction.atomic():
            self.object = form.save()
            formset.instance = self.object
            formset.save()
        messages.success(self.request, self.success_message % {"objeto": self.object})
        return redirect(self.get_success_url())


class PromocaoCriarView(PermissionRequiredMixin, PromocaoItensMixin, CreateView):
    model = Promocao
    template_name = "vendas/promocao_form.html"
    form_class = PromocaoForm
    success_url = reverse_lazy("vendas:promocao_listar_admin")
    permission_required = ["vendas.add_promocao"]
    success_message = 'Promoção "%(objeto)s" criada com sucesso.'


class PromocaoAtualizarView(PermissionRequiredMixin, PromocaoItensMixin, UpdateView):
    model = Promocao
    template_name = "vendas/promocao_form.html"
    form_class = PromocaoForm
    success_url = reverse_lazy("vendas:promocao_listar_admin")
    permission_required = ["vendas.change_promocao"]
    success_message = 'Promoção "%(objeto)s" atualizada com sucesso.'


class PromocaoExcluirView(PermissionRequiredMixin, MensagemSucessoMixin, DeleteView):
    model = Promocao
    template_name = "vendas/promocao_excluir.html"
    success_url = reverse_lazy("vendas:promocao_listar_admin")
    permission_required = ["vendas.delete_promocao"]
    success_message = 'Promoção "%(objeto)s" excluída com sucesso.'
