"""Fechamento do pedido no checkout por produto (#7).

Um pedido tem um produto só (sem carrinho). Quem não está logado informa
nome, e-mail, CPF e celular, que ficam no pedido; a conta só nasce na
aprovação do pagamento (vendas.compradores).

Contra pedido duplicado:

- a `chave_checkout` do formulário: o mesmo envio (duplo clique, refresh)
  devolve o mesmo pedido;
- o pedido em aberto do mesmo e-mail e produto, com o mesmo preço, que este
  navegador ou esta conta já tem (duas abas) é reaproveitado. Nunca um
  pedido achado só pelo e-mail, que pode ser de outra pessoa.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError
from django.db import transaction
from django.utils import timezone

from omiva.core.emails import agendar_email
from omiva.core.models import ConfiguracaoVendas
from omiva.financeiro import services as financeiro
from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import para_centavos
from omiva.pagamentos.gateways import obter_gateway
from omiva.pagamentos.gateways import provedor_padrao
from omiva.pagamentos.models import Pagamento
from omiva.usuarios.validadores import nome_completo_valido
from omiva.vendas.acesso import pedidos_do_comprador
from omiva.vendas.models import Cupom
from omiva.vendas.models import Pedido
from omiva.vendas.models import PedidoDesconto
from omiva.vendas.models import PedidoItem
from omiva.vendas.tasks import enviar_email_pedido_criado

# Pagamentos que tiram o pedido de "em aberto": pago, em disputa ou já
# devolvido. Um pedido assim nunca é reaproveitado por um checkout novo.
_STATUS_FECHADOS = (
    Pagamento.Status.APROVADO,
    Pagamento.Status.EM_DISPUTA,
    Pagamento.Status.ESTORNADO,
    Pagamento.Status.CHARGEBACK,
)


_CUPOM_ESGOTADO = "Este cupom esgotou."


class CheckoutInvalido(Exception):
    """O checkout não pode fechar o pedido. `campo` é o campo do
    formulário a que o erro pertence (None: erro geral)."""

    def __init__(self, mensagem: str, campo: str | None = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.campo = campo


@dataclass(frozen=True)
class DadosComprador:
    """Dados do comprador, já normalizados pelo formulário."""

    nome: str
    email: str
    cpf: str
    telefone: str


def cupom_do_produto(
    produto, codigo: str, *, travar: bool = False, conferir_uso: bool = True
) -> Cupom:
    """O cupom `codigo` do dono do produto, vigente, válido para ele e (com
    `conferir_uso`) com uso disponível. `travar` trava a linha
    (select_for_update) para dois checkouts não disputarem o último uso.

    Raises:
        CheckoutInvalido: cupom inexistente, fora da validade, de outro
            produto ou esgotado.
    """
    cupons = Cupom.objects.aplicaveis_a(produto).filter(codigo=codigo.strip().upper())
    cupom = cupons.first()
    if cupom is not None and travar:
        cupom = Cupom.objects.select_for_update().get(pk=cupom.pk)
    if cupom is None or not cupom.vigente:
        msg = "Cupom inválido ou fora da validade."
        raise CheckoutInvalido(msg, "cupom")
    if conferir_uso and cupom.esgotado:
        raise CheckoutInvalido(_CUPOM_ESGOTADO, "cupom")
    return cupom


def preco_com_cupom(produto, cupom: Cupom | None) -> tuple[Decimal, Decimal]:
    """(preço a pagar, desconto) do produto com o cupom.

    Raises:
        CheckoutInvalido: o valor com desconto fica abaixo do mínimo do
            gateway ou não cobre a taxa da plataforma (venda gratuita fica
            fora do MVP).
    """
    desconto = cupom.calcular_desconto(produto.preco) if cupom else Decimal("0.00")
    preco = produto.preco - desconto
    minimo = obter_gateway(provedor_padrao()).capacidades.valor_minimo_centavos
    try:
        financeiro.calcular_para_preco(preco)
        valido = para_centavos(preco) >= minimo
    except RateioInvalido:
        valido = False
    if not valido:
        msg = "Este cupom não pode ser usado neste produto."
        raise CheckoutInvalido(msg, "cupom")
    return preco, desconto


def fechar_pedido(
    request,
    produto,
    dados: DadosComprador,
    *,
    codigo_cupom: str,
    chave,
    afiliacao=None,
) -> Pedido:
    """O pedido deste checkout: o mesmo da `chave`, um em aberto que este
    comprador já tem, ou um novo. Guarda o comprador na conta logada (CPF,
    celular e nome que ela ainda não tem) e agenda o e-mail "pedido
    recebido" quando cria um pedido.

    `afiliacao` (já conferida por afiliados.services.afiliacao_do_checkout)
    fica congelada no pedido novo, com a comissão do produto (#10).

    Precisa rodar dentro de uma transação (ATOMIC_REQUESTS).

    Raises:
        CheckoutInvalido: cupom recusado ou chave de outro checkout.
    """
    do_envio = _pedido_da_chave(chave, produto, dados)
    if do_envio is not None:
        return do_envio

    cupom = None
    if codigo_cupom:
        # O uso é conferido depois: um pedido em aberto reaproveitado já
        # reserva o dele.
        cupom = cupom_do_produto(produto, codigo_cupom, travar=True, conferir_uso=False)
    preco, desconto = preco_com_cupom(produto, cupom)
    usuario = request.user if request.user.is_authenticated else None
    if usuario is not None:
        _completar_cadastro(usuario, dados)

    aberto = _pedido_em_aberto(request, produto, dados, preco, cupom, afiliacao)
    if aberto is None and cupom is not None and cupom.esgotado:
        raise CheckoutInvalido(_CUPOM_ESGOTADO, "cupom")
    if aberto is not None:
        aberto.comprador_nome = dados.nome
        aberto.comprador_cpf = dados.cpf
        aberto.comprador_telefone = dados.telefone
        aberto.chave_checkout = chave
        aberto.save()
        return aberto

    try:
        with transaction.atomic():
            pedido = Pedido.objects.create(
                usuario=usuario,
                comprador_nome=dados.nome,
                comprador_email=dados.email,
                comprador_cpf=dados.cpf,
                comprador_telefone=dados.telefone,
                chave_checkout=chave,
                parcelas_sem_juros=produto.parcelas_sem_juros,
                garantia_dias=produto.garantia_dias,
                afiliacao=afiliacao,
                comissao_afiliado=produto.comissao_afiliado if afiliacao else 0,
            )
    except IntegrityError:
        # Outro envio com a mesma chave (duplo clique) gravou primeiro.
        do_envio = _pedido_da_chave(chave, produto, dados)
        if do_envio is None:
            raise
        return do_envio
    PedidoItem.objects.create(pedido=pedido, produto=produto, preco=produto.preco)
    if cupom is not None:
        PedidoDesconto.objects.create(pedido=pedido, cupom=cupom, valor=desconto)
    pedido.recalcular_preco()
    agendar_email(enviar_email_pedido_criado, pedido.pk)
    return pedido


def _pedido_da_chave(chave, produto, dados: DadosComprador) -> Pedido | None:
    """O pedido já fechado por este mesmo envio. A chave vem só do HTML do
    formulário: quem a tem é o próprio comprador. Uma chave de outro
    produto ou e-mail é recusada."""
    pedido = Pedido.objects.filter(chave_checkout=chave).first()
    if pedido is None:
        return None
    mesmo_checkout = (
        pedido.comprador_email == dados.email
        and pedido.itens.filter(produto=produto).exists()
    )
    if not mesmo_checkout:
        msg = "Este formulário expirou. Recarregue a página e tente de novo."
        raise CheckoutInvalido(msg)
    return pedido


def _pedido_em_aberto(
    request, produto, dados, preco, cupom, afiliacao
) -> Pedido | None:
    """Pedido deste comprador (sessão ou conta) para o mesmo produto e
    e-mail, no prazo de pagamento, ainda não pago e com as mesmas condições
    (preço, cupom, parcelas sem juros, garantia, afiliado e comissão).
    Condições diferentes pedem um pedido novo, com os valores de agora."""
    horas = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas
    candidatos = (
        pedidos_do_comprador(request)
        .filter(
            comprador_email=dados.email,
            itens__produto=produto,
            cancelado_em__isnull=True,
            data_criacao__gt=timezone.now() - timedelta(hours=horas),
            preco=preco,
            parcelas_sem_juros=produto.parcelas_sem_juros,
            garantia_dias=produto.garantia_dias,
            afiliacao=afiliacao,
            comissao_afiliado=produto.comissao_afiliado if afiliacao else 0,
        )
        .exclude(pagamentos__status__in=_STATUS_FECHADOS)
        .order_by("-pk")
    )
    for pedido in candidatos:
        cupons = set(pedido.descontos.values_list("cupom_id", flat=True))
        if cupons == ({cupom.pk} if cupom else set()):
            return pedido
    return None


def _completar_cadastro(usuario, dados: DadosComprador) -> None:
    """Grava na conta logada o que ela ainda não tem, para a próxima compra
    não pedir de novo. CPF e celular já preenchidos nunca são trocados.

    O nome é um só (#30): o digitado vira o da conta. A exceção é quem já é
    recebedor, cujo nome só é gravado se o da conta não for válido (o
    checkout bloqueia o campo quando é)."""
    campos = []
    for campo, valor in (
        ("cpf", dados.cpf),
        ("telefone", dados.telefone),
    ):
        if not getattr(usuario, campo) and valor:
            setattr(usuario, campo, valor)
            campos.append(campo)
    if dados.nome and dados.nome != usuario.nome_completo:
        if not usuario.eh_recebedor or not nome_completo_valido(usuario.nome_completo):
            usuario.nome_completo = dados.nome
            campos.append("nome_completo")
    if campos:
        usuario.save(update_fields=campos)
