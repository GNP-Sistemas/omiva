"""Checkout por produto (#7): uma página com os dados do comprador, o
cupom, o meio de pagamento, as parcelas e o cartão. O POST fecha o pedido
(vendas.checkout) e já inicia o pagamento (pagamentos.views.
IniciarPagamentoMixin), sem exigir conta."""

import uuid

from django.contrib import messages
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.formats import number_format
from django.views import View
from django_ratelimit.decorators import ratelimit

from omiva.afiliados.services import afiliacao_do_checkout
from omiva.afiliados.services import afiliacao_do_cookie
from omiva.conteudos.acesso import eh_dono
from omiva.conteudos.acesso import pode_ver_produto
from omiva.conteudos.acesso import possui_produto
from omiva.conteudos.models import Produto
from omiva.financeiro import services as financeiro
from omiva.pagamentos.gateways import Meio
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.pagamentos.gateways.base import MEIOS_DO_CHECKOUT
from omiva.pagamentos.views import IniciarPagamentoMixin
from omiva.pagamentos.views import com_csp_do_checkout
from omiva.pagamentos.views import url_do_script
from omiva.vendas.acesso import lembrar_pedido
from omiva.vendas.checkout import CheckoutInvalido
from omiva.vendas.checkout import DadosComprador
from omiva.vendas.checkout import cupom_do_produto
from omiva.vendas.checkout import fechar_pedido
from omiva.vendas.checkout import preco_com_cupom
from omiva.vendas.forms import CheckoutForm
from omiva.vendas.models import Pedido


def _reais(valor) -> str:
    return number_format(valor, 2, force_grouping=True)


def rotulo_parcelamento(opcao: financeiro.OpcaoParcelamento) -> str:
    """Texto de uma opção de parcelamento no seletor do checkout."""
    if opcao.parcelas == 1:
        return f"À vista: R$ {_reais(opcao.total)}"
    texto = f"{opcao.parcelas}x de R$ {_reais(opcao.valor_parcela)}"
    if opcao.com_juros:
        return f"{texto} (total R$ {_reais(opcao.total)})"
    return f"{texto} sem juros"


class _ProdutoDoCheckoutMixin:
    """Carrega o produto à venda do slug. Fora da venda, quem pode ver o
    produto volta para a página dele com o aviso; os outros recebem 404.
    Quem já tem o produto (ou é o dono dele) não compra: vai para a página
    dele."""

    def dispatch(self, request, *args, **kwargs):
        slug = kwargs["slug"]
        self.produto = (
            Produto.objects.a_venda()
            .select_related("produtor__usuario")
            .filter(slug=slug)
            .first()
        )
        if self.produto is None:
            produto = Produto.objects.filter(slug=slug).first()
            if produto is None or not pode_ver_produto(request.user, produto):
                raise Http404
            messages.error(request, "Este produto não está à venda no momento.")
            return redirect("produtos:detalhar", pk=produto.pk)
        if eh_dono(request.user, self.produto):
            messages.info(request, "Este produto é seu: não dá para comprá-lo.")
            return redirect("produtos:detalhar", pk=self.produto.pk)
        if possui_produto(request.user, self.produto):
            messages.info(request, "Você já possui este produto.")
            return redirect("produtos:detalhar", pk=self.produto.pk)
        self.gateway = obter_gateway(provedor_padrao())
        return super().dispatch(request, *args, **kwargs)

    def opcoes(self, preco):
        """Opções de parcelamento no cartão, para o seletor. Com afiliado no
        cookie, saem as que a comissão não deixaria fechar (parte do
        produtor zerada no sem juros)."""
        if Meio.CARTAO not in self.gateway.capacidades.meios:
            return []
        afiliacao = afiliacao_do_cookie(self.request, self.produto)
        return [
            {"parcelas": opcao.parcelas, "rotulo": rotulo_parcelamento(opcao)}
            for opcao in financeiro.opcoes_de_parcelamento(
                preco,
                parcelas_sem_juros=self.produto.parcelas_sem_juros,
                parcelas_max=self.gateway.capacidades.parcelas_max,
                comissao_afiliado=self.produto.comissao_afiliado if afiliacao else 0,
            )
        ]


@method_decorator(
    ratelimit(key="ip", rate="10/m", method="POST", block=True), name="post"
)
class CheckoutView(_ProdutoDoCheckoutMixin, IniciarPagamentoMixin, View):
    template_name = "vendas/checkout.html"

    def get(self, request, *args, **kwargs):
        form = CheckoutForm(usuario=request.user, initial={"chave": uuid.uuid4()})
        return self._render(form)

    def post(self, request, *args, **kwargs):
        form = CheckoutForm(request.POST, usuario=request.user)
        if not form.is_valid():
            messages.error(request, "Confira os campos destacados.")
            return self._render(form)
        dados = form.cleaned_data
        try:
            pedido = fechar_pedido(
                request,
                self.produto,
                DadosComprador(
                    nome=dados["nome"],
                    email=dados["email"],
                    cpf=dados["cpf"],
                    telefone=dados["telefone"],
                ),
                codigo_cupom=dados["cupom"],
                chave=dados["chave"],
                afiliacao=afiliacao_do_checkout(
                    request, self.produto, email=dados["email"], cpf=dados["cpf"]
                ),
            )
        except CheckoutInvalido as erro:
            form.add_error(erro.campo, erro.mensagem)
            messages.error(request, erro.mensagem)
            return self._render(form)
        lembrar_pedido(request, pedido)
        messages.success(request, f"Pedido #{pedido.pk} recebido.")
        pedido = Pedido.objects.select_for_update().get(pk=pedido.pk)
        return self.iniciar_pagamento(request, pedido)

    def _render(self, form):
        meios = [m for m in MEIOS_DO_CHECKOUT if m in self.gateway.capacidades.meios]
        contexto = {
            "produto": self.produto,
            "form": form,
            "meios": meios,
            "meio_escolhido": self.request.POST.get("meio") or next(iter(meios), ""),
            "opcoes_parcelas": self.opcoes(self.produto.preco),
            "parcelas_escolhidas": self.request.POST.get("parcelas", "1"),
            "url_cupom": reverse("checkout:cupom", kwargs={"slug": self.produto.slug}),
        }
        config = None
        if Meio.CARTAO in meios:
            config = self.gateway.config_checkout(Meio.CARTAO)
            contexto["checkout"] = config
            contexto["scripts"] = [url_do_script(s) for s in config.scripts]
        response = render(self.request, self.template_name, contexto)
        return com_csp_do_checkout(response, config) if config else response


@method_decorator(
    ratelimit(key="ip", rate="20/m", method="POST", block=True), name="post"
)
class CheckoutCupomView(_ProdutoDoCheckoutMixin, View):
    """Botão "Aplicar" do cupom: confere o cupom e devolve o preço e as
    parcelas com o desconto, em JSON, sem fechar pedido nem reservar uso."""

    def post(self, request, *args, **kwargs):
        codigo = request.POST.get("cupom", "").strip().upper()
        cupom = None
        try:
            if codigo:
                cupom = cupom_do_produto(self.produto, codigo)
            preco, desconto = preco_com_cupom(self.produto, cupom)
        except CheckoutInvalido as erro:
            return JsonResponse({"valido": False, "mensagem": erro.mensagem})
        mensagem = (
            f"Cupom {cupom.codigo} aplicado: R$ {_reais(desconto)} de desconto."
            if cupom
            else "Cupom removido."
        )
        return JsonResponse(
            {
                "valido": True,
                "mensagem": mensagem,
                "preco": f"R$ {_reais(preco)}",
                "opcoes": self.opcoes(preco),
            }
        )
