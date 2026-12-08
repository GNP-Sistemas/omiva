"""Regras da afiliação (#10): quem pode se afiliar, as decisões do produtor,
o link com o cookie e a atribuição da venda no checkout e na cobrança.

- Só se afilia quem tem conta de recebimento que recebe no gateway padrão
  (em verificação ou ativa) e a produto à venda de outro produtor, com
  afiliação aberta (aprovada na hora) ou com aprovação (pendente).
- O link `/a/<codigo>/` grava um cookie assinado por produto, com o prazo
  do produto: vale o último link clicado. Visita direta não apaga o cookie.
- No checkout, a afiliação do cookie só vale se ainda está aprovada, o
  afiliado está ativo e recebe no gateway, e o comprador não é ele mesmo
  (conta, e-mail ou CPF). Ela fica congelada no Pedido, com a comissão.
- Na cobrança, se o afiliado não puder mais receber no gateway, a venda
  segue sem ele e a comissão fica com o produtor (decisão 2).
"""

import logging
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Subquery
from django.utils import timezone

from omiva.afiliados.models import Afiliacao
from omiva.afiliados.models import Clique
from omiva.conteudos.models import COOKIE_AFILIADO_DIAS_MAX
from omiva.conteudos.models import Produto
from omiva.core.emails import agendar_email
from omiva.financeiro.models import ContaRecebimento
from omiva.financeiro.rateio import RateioInvalido
from omiva.financeiro.rateio import de_centavos
from omiva.financeiro.services import calcular_para_preco
from omiva.financeiro.services import conta_que_vende
from omiva.pagamentos.gateways import provedor_padrao
from omiva.usuarios.models import DadosCadastrais

logger = logging.getLogger(__name__)

PREFIXO_COOKIE = "omiva_afiliado_"
_SALT_COOKIE = "omiva.afiliados.cookie"


class AfiliacaoNaoPermitida(Exception):
    """O pedido de afiliação ou a decisão do produtor não vale. A mensagem
    é para a pessoa."""


class SemDadosDeRecebimento(AfiliacaoNaoPermitida):
    """Falta o cadastro de recebimento: a tela manda a pessoa preenchê-lo."""


# Pedido de afiliação e decisões do produtor
# ------------------------------------------------------------------------------


def modos_que_aceitam_pedidos():
    return (Produto.Afiliacao.ABERTA, Produto.Afiliacao.APROVACAO)


def solicitar_afiliacao(usuario, produto: Produto) -> Afiliacao:
    """Afilia `usuario` ao `produto`: aprovada na hora na afiliação aberta,
    pendente (com e-mail ao produtor) na com aprovação.

    Raises:
        SemDadosDeRecebimento: falta o cadastro de recebimento.
        AfiliacaoNaoPermitida: produto próprio, fora de venda ou fechado à
            afiliação; conta de recebimento ainda não criada ou recusada;
            afiliação já existente.
    """
    if produto.produtor.usuario_id == usuario.pk:
        msg = "Você não pode se afiliar ao seu próprio produto."
        raise AfiliacaoNaoPermitida(msg)
    if not produto.a_venda or produto.afiliacao not in modos_que_aceitam_pedidos():
        msg = "Este produto não está aceitando afiliados."
        raise AfiliacaoNaoPermitida(msg)
    existente = Afiliacao.objects.filter(usuario=usuario, produto=produto).first()
    if existente is not None:
        situacao = existente.get_status_display().lower()
        msg = f"Você já tem uma afiliação a este produto ({situacao})."
        raise AfiliacaoNaoPermitida(msg)
    _conferir_conta(usuario)

    aberta = produto.afiliacao == Produto.Afiliacao.ABERTA
    afiliacao = Afiliacao.objects.create(
        usuario=usuario,
        produto=produto,
        status=Afiliacao.Status.APROVADA if aberta else Afiliacao.Status.PENDENTE,
        decidida_em=timezone.now() if aberta else None,
    )
    if not aberta:
        from omiva.afiliados.tasks import enviar_email_pedido_afiliacao

        agendar_email(enviar_email_pedido_afiliacao, afiliacao.pk)
    return afiliacao


def _conferir_conta(usuario) -> None:
    if not DadosCadastrais.objects.filter(usuario=usuario).exists():
        msg = "Informe seus dados de recebimento antes de se afiliar."
        raise SemDadosDeRecebimento(msg)
    provedor = provedor_padrao()
    if not provedor or not conta_que_vende(usuario.pk, provedor):
        recusada = ContaRecebimento.objects.filter(
            usuario=usuario, provedor=provedor
        ).exists()
        msg = (
            "Sua conta de recebimento não foi aprovada pela operadora de "
            "pagamento. Confira em Recebimentos."
            if recusada
            else "Sua conta de recebimento ainda está sendo criada. Tente de novo "
            "em alguns instantes."
        )
        raise AfiliacaoNaoPermitida(msg)


# Transições que o produtor pode fazer: de onde cada decisão parte.
_TRANSICOES = {
    Afiliacao.Status.APROVADA: (
        Afiliacao.Status.PENDENTE,
        Afiliacao.Status.RECUSADA,
        Afiliacao.Status.REVOGADA,
    ),
    Afiliacao.Status.RECUSADA: (Afiliacao.Status.PENDENTE,),
    Afiliacao.Status.REVOGADA: (Afiliacao.Status.APROVADA,),
}


def decidir(afiliacao: Afiliacao, status: str) -> Afiliacao:
    """Aprova, recusa ou revoga a afiliação, pelo produtor. A aprovação e a
    recusa de um pedido avisam o afiliado por e-mail. A revogação vale
    para os pedidos novos: os já fechados continuam do afiliado.

    Raises:
        AfiliacaoNaoPermitida: a transição não parte do status atual.
    """
    if afiliacao.status not in _TRANSICOES[status]:
        msg = (
            "Esta afiliação está "
            f"{afiliacao.get_status_display().lower()} e não pode ser "
            f"{_PARTICIPIO[status]}."
        )
        raise AfiliacaoNaoPermitida(msg)
    anterior = afiliacao.status
    afiliacao.status = status
    afiliacao.decidida_em = timezone.now()
    afiliacao.save(update_fields=["status", "decidida_em", "data_atualizacao"])
    if anterior == Afiliacao.Status.PENDENTE:
        from omiva.afiliados.tasks import enviar_email_afiliacao_decidida

        agendar_email(enviar_email_afiliacao_decidida, afiliacao.pk, status)
    return afiliacao


_PARTICIPIO = {
    Afiliacao.Status.APROVADA: "aprovada",
    Afiliacao.Status.RECUSADA: "recusada",
    Afiliacao.Status.REVOGADA: "revogada",
}


# Link e cookie
# ------------------------------------------------------------------------------


def nome_do_cookie(produto_id: int) -> str:
    return f"{PREFIXO_COOKIE}{produto_id}"


def afiliacao_que_atribui(afiliacao: Afiliacao) -> bool:
    """Se a afiliação pode atribuir uma venda agora: aprovada, com o
    afiliado ativo e o produto à venda."""
    return (
        afiliacao.aprovada and afiliacao.usuario.is_active and afiliacao.produto.a_venda
    )


def destino_do_link(afiliacao: Afiliacao) -> str:
    """Para onde o link leva: a página de vendas externa do produto, se
    houver, ou a página do produto no Omiva."""
    produto = afiliacao.produto
    return produto.url_pagina_vendas or produto.get_absolute_url()


def registrar_clique(afiliacao: Afiliacao, *, contar: bool) -> None:
    """Conta o clique (`contar=False` acima do rate limit: o visitante
    segue para a página, só o clique não conta)."""
    if contar:
        Clique.objects.create(afiliacao=afiliacao)


def gravar_cookie(response, request, afiliacao: Afiliacao) -> None:
    """Cookie assinado do produto com o código da afiliação, pelo prazo do
    produto. Um link de outro afiliado do mesmo produto o substitui."""
    response.set_signed_cookie(
        nome_do_cookie(afiliacao.produto_id),
        afiliacao.codigo,
        salt=_SALT_COOKIE,
        max_age=afiliacao.produto.cookie_afiliado_dias * 24 * 60 * 60,
        secure=request.is_secure(),
        httponly=True,
        samesite="Lax",
    )


def afiliacao_do_cookie(request, produto: Produto) -> Afiliacao | None:
    """A afiliação do cookie do produto, se ela ainda atribui a venda e o
    afiliado recebe no gateway padrão. Não confere o comprador: ver
    `afiliacao_do_checkout`."""
    codigo = request.get_signed_cookie(
        nome_do_cookie(produto.pk),
        default=None,
        salt=_SALT_COOKIE,
        max_age=timedelta(days=COOKIE_AFILIADO_DIAS_MAX),
    )
    if not codigo:
        return None
    afiliacao = (
        Afiliacao.objects.select_related("usuario", "produto__produtor__usuario")
        .filter(codigo=codigo, produto=produto)
        .first()
    )
    if afiliacao is None or not afiliacao_que_atribui(afiliacao):
        return None
    provedor = provedor_padrao()
    if not provedor or not conta_que_vende(afiliacao.usuario_id, provedor):
        return None
    return afiliacao


def eh_o_proprio_afiliado(afiliado, request, *, email: str, cpf: str) -> bool:
    """Se quem compra é o afiliado: a mesma conta logada, o mesmo e-mail ou
    o mesmo CPF (o do perfil ou o do cadastro de recebimento)."""
    if request.user.is_authenticated and request.user.pk == afiliado.pk:
        return True
    if email and email.lower() == afiliado.email.lower():
        return True
    if not cpf:
        return False
    documentos = {afiliado.cpf}
    documentos.update(
        DadosCadastrais.objects.filter(usuario=afiliado).values_list(
            "documento", flat=True
        )
    )
    return cpf in documentos


def afiliacao_do_checkout(request, produto: Produto, *, email: str, cpf: str):
    """A afiliação que leva a venda deste checkout, ou None (sem cookie,
    afiliação que não atribui mais ou compra do próprio afiliado)."""
    afiliacao = afiliacao_do_cookie(request, produto)
    if afiliacao is None:
        return None
    if eh_o_proprio_afiliado(afiliacao.usuario, request, email=email, cpf=cpf):
        return None
    return afiliacao


def afiliado_da_cobranca(pedido, provedor: str):
    """Quem recebe a comissão na cobrança do pedido: o afiliado congelado
    no checkout, se a conta dele ainda recebe no gateway da cobrança. Uma
    revogação depois do checkout não tira a venda dele. Sem conta, a venda
    segue sem afiliado (decisão 2): o split não teria para quem pagar."""
    if pedido.afiliacao_id is None:
        return None
    afiliado_id = pedido.afiliacao.usuario_id
    if conta_que_vende(afiliado_id, provedor):
        return pedido.afiliacao.usuario
    logger.warning(
        "Pedido #%s: o afiliado #%s não recebe no gateway %s; a venda segue "
        "sem afiliado.",
        pedido.pk,
        afiliado_id,
        provedor,
    )
    return None


# Vitrine e listas
# ------------------------------------------------------------------------------


def comissao_estimada(produto: Produto) -> Decimal | None:
    """Comissão de uma venda à vista pelo preço cheio, em reais (None se o
    preço não cobre as taxas)."""
    try:
        calculo = calcular_para_preco(
            produto.preco, comissao_afiliado=produto.comissao_afiliado
        )
    except RateioInvalido:
        return None
    return de_centavos(calculo.afiliado_centavos)


def vitrine(usuario, termo: str = ""):
    """Produtos à venda de outros produtores, com afiliação aberta ou com
    aprovação, com o status da afiliação do usuário (`status_afiliacao`,
    None se ainda não se afiliou)."""
    minhas = Afiliacao.objects.filter(usuario=usuario, produto=OuterRef("pk"))
    return (
        Produto.objects.a_venda()
        .filter(afiliacao__in=modos_que_aceitam_pedidos())
        .exclude(produtor__usuario=usuario)
        .buscar(termo)
        .select_related("produtor__usuario")
        .annotate(status_afiliacao=Subquery(minhas.values("status")[:1]))
    )


def afiliacoes_do_usuario(usuario):
    """As afiliações do usuário, com o total de cliques (`total_cliques`)."""
    return (
        Afiliacao.objects.filter(usuario=usuario)
        .select_related("produto")
        .annotate(total_cliques=Count("cliques"))
        .order_by("-data_atualizacao", "-pk")
    )


def afiliacoes_do_produto(produto: Produto):
    """As afiliações do produto, com o total de cliques e de pedidos pagos
    (`total_cliques`, `total_vendas`)."""
    from omiva.pagamentos.models import Pagamento

    return (
        Afiliacao.objects.filter(produto=produto)
        .select_related("usuario")
        .annotate(
            total_cliques=Count("cliques", distinct=True),
            total_vendas=Count(
                "pedidos",
                filter=Q(pedidos__pagamentos__status=Pagamento.Status.APROVADO),
                distinct=True,
            ),
        )
        .order_by("-data_criacao", "-pk")
    )
