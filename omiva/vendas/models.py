from datetime import timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from omiva.conteudos.models import GARANTIA_CHOICES
from omiva.conteudos.models import GARANTIA_PADRAO
from omiva.conteudos.models import Produto
from omiva.conteudos.models import ProdutoUsuario
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Usuario

TIPO_DESCONTO_CHOICES = [
    ("percentual", "Percentual"),
    ("fixo", "Fixo"),
]

_CENTAVOS = Decimal("0.01")


def quantizar_valor(valor):
    """Arredonda para duas casas (ROUND_HALF_UP), como um valor monetário."""
    return Decimal(valor).quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


class CupomQuerySet(models.QuerySet):
    def aplicaveis_a(self, produto):
        """Cupons do dono de `produto` que valem para ele (regra em
        Cupom.vale_para). Não olha vigência nem usos."""
        return (
            self.filter(produtor_id=produto.produtor_id)
            .filter(Q(produtos__isnull=True) | Q(produtos=produto))
            .distinct()
        )


class Cupom(models.Model):
    """Código de desconto de um produtor, inserido pelo comprador.

    Attributes:
        produtor (Produtor): Dono do cupom. Só vale para produtos dele
        produtos (Produto): Produtos em que o cupom vale. Vazio = todos os
            produtos do produtor
        codigo (str): Código do cupom (ex: "PROMO10"), em maiúsculas e
            único por produtor
        tipo (str): "percentual" ou "fixo"
        valor (Decimal): Percentual (0-100) ou valor fixo do desconto
        data_inicio (datetime): Início da validade
        data_fim (datetime): Fim da validade
        uso_maximo (int): Número máximo de usos totais (nulo = ilimitado)
        ativo (bool): Se o cupom está disponível para uso
        data_criacao (datetime): Data de criação do cupom
    """

    produtor = models.ForeignKey(
        Produtor, on_delete=models.CASCADE, related_name="cupons"
    )
    produtos = models.ManyToManyField(
        Produto,
        blank=True,
        related_name="cupons",
        help_text="Deixe vazio para valer em todos os seus produtos.",
    )
    codigo = models.CharField(max_length=50, verbose_name="Código")
    tipo = models.CharField(max_length=10, choices=TIPO_DESCONTO_CHOICES)
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_inicio = models.DateTimeField(
        blank=True, null=True, verbose_name="Data início"
    )
    data_fim = models.DateTimeField(blank=True, null=True)
    uso_maximo = models.PositiveIntegerField(
        blank=True, null=True, verbose_name="Uso máximo"
    )
    ativo = models.BooleanField(default=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    objects = CupomQuerySet.as_manager()

    class Meta:
        verbose_name = "cupom"
        verbose_name_plural = "cupons"
        constraints = [
            models.UniqueConstraint(
                fields=["produtor", "codigo"],
                name="vendas_cupom_codigo_unico_por_produtor",
            ),
        ]

    def __str__(self):
        return self.codigo

    def save(self, *args, **kwargs):
        self.codigo = self.codigo.strip().upper()
        super().save(*args, **kwargs)

    def vale_para(self, produto):
        """Se o cupom se aplica a `produto`: só produtos do mesmo produtor e,
        se houver lista, só os da lista."""
        if produto.produtor_id != self.produtor_id:
            return False
        produtos = self.produtos.all()
        return not produtos.exists() or produtos.filter(pk=produto.pk).exists()

    @property
    def vigente(self):
        """Ativo e dentro do período de validade (datas em aberto = sem limite)."""
        if not self.ativo:
            return False
        agora = timezone.now()
        if self.data_inicio and self.data_inicio > agora:
            return False
        if self.data_fim and self.data_fim < agora:
            return False
        return True

    def usos_consumidos(self, excluir_pedido=None):
        """Quantos pedidos consomem um uso deste cupom agora. Conta o pedido:

        - com Pagamento APROVADO ou EM_DISPUTA (a disputa ainda pode voltar a
          aprovado);
        - com Pagamento PENDENTE criado dentro da janela de reserva
          (boleto/pix aguardando compensação);
        - recém-fechado, dentro da janela de reserva do checkout — ainda sem
          Pagamento, mas o usuário está a caminho da tela de pagamento.

        Pedido cancelado (`cancelado_em`) nunca conta. Pedido abandonado,
        com pagamento cancelado, recusado, estornado, contestado (chargeback)
        ou com pendência antiga libera o uso automaticamente, sem contador. As
        janelas vêm de ConfiguracaoVendas (admin).
        """
        # Import tardio: pagamentos.models importa Pedido daqui, então um
        # import no topo do módulo criaria um ciclo.
        from omiva.pagamentos.models import Pagamento

        configuracao = ConfiguracaoVendas.carregar()
        agora = timezone.now()
        reserva_pendente = agora - timedelta(
            hours=configuracao.cupom_reserva_pendente_horas
        )
        reserva_checkout = agora - timedelta(
            minutes=configuracao.cupom_reserva_checkout_minutos
        )
        pedidos = Pedido.objects.filter(descontos__cupom=self).filter(
            Q(
                pagamentos__status__in=[
                    Pagamento.Status.APROVADO,
                    Pagamento.Status.EM_DISPUTA,
                ]
            )
            | Q(
                pagamentos__status=Pagamento.Status.PENDENTE,
                pagamentos__data_criacao__gte=reserva_pendente,
            )
            | Q(data_criacao__gte=reserva_checkout)
        )
        pedidos = pedidos.filter(cancelado_em__isnull=True)
        if excluir_pedido is not None:
            pedidos = pedidos.exclude(pk=excluir_pedido.pk)
        return pedidos.distinct().count()

    def esgotado_para(self, pedido):
        """Se `pedido` não pode mais usar este cupom: os usos consumidos
        pelos *outros* pedidos já atingem o uso_maximo."""
        return (
            self.uso_maximo is not None
            and self.usos_consumidos(excluir_pedido=pedido) >= self.uso_maximo
        )

    @property
    def esgotado(self):
        return self.uso_maximo is not None and self.usos_consumidos() >= self.uso_maximo

    def calcular_desconto(self, base):
        """Valor de desconto deste cupom sobre `base` (o valor restante do
        pedido), já quantizado em centavos e limitado a `base`: um cupom
        fixo maior que o subtotal zera o valor, nunca o deixa negativo."""
        base = Decimal(base)
        if self.tipo == "percentual":
            desconto = quantizar_valor(base * self.valor / Decimal("100"))
        else:
            desconto = self.valor
        return max(min(desconto, base), Decimal("0.00"))


class Pedido(models.Model):
    """Pedido de venda, fechado no checkout por produto (#7).

    Quem compra sem conta fica só com os dados `comprador_*`: a conta é
    criada (ou a existente, achada pelo e-mail) e ligada em `usuario` quando
    o pagamento é aprovado (ver vendas.compradores).

    Attributes:
        usuario (Usuario): Comprador. Vazio até a aprovação, na compra sem
            login
        comprador_nome (str): Nome informado no checkout
        comprador_email (str): E-mail informado no checkout, em minúsculas
        comprador_cpf (str): CPF informado no checkout, só dígitos
        comprador_telefone (str): Celular com DDD, só dígitos
        chave_checkout (UUID): Chave de idempotência do formulário de
            checkout: o mesmo envio (duplo clique, refresh) devolve o mesmo
            pedido
        parcelas_sem_juros (int): Até quantas parcelas o produtor oferecia
            sem juros no checkout (1 = nenhuma). Vale para todo o prazo de
            pagamento, como o preço
        garantia_dias (int): Garantia do produto no checkout. O fim dela é
            gravado no Pagamento na aprovação (Pagamento.garantia_ate)
        afiliacao (Afiliacao): Afiliação que trouxe a venda, conferida no
            checkout (afiliados.services.afiliacao_do_checkout). Congelada:
            uma revogação depois disso não tira a venda do afiliado (#10)
        comissao_afiliado (int): Comissão do produto, em %, no checkout (0
            sem afiliado)
        preco (Decimal): Soma dos itens menos os descontos (denormalizado)
        cancelado_em (datetime): Quando o pedido foi cancelado por vencer o
            prazo de pagamento sem ser pago (ver
            pagamentos.services.cancelar_pedidos_vencidos). Nulo enquanto
            não cancelado.
        data_criacao (datetime): Data de criação
        data_atualizacao (datetime): Data de atualização
    """

    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos",
    )
    comprador_nome = models.CharField("Nome do comprador", max_length=255, blank=True)
    comprador_email = models.EmailField("E-mail do comprador", blank=True)
    comprador_cpf = models.CharField("CPF do comprador", max_length=11, blank=True)
    comprador_telefone = models.CharField(
        "Celular do comprador", max_length=11, blank=True
    )
    chave_checkout = models.UUIDField(
        null=True, blank=True, unique=True, editable=False
    )
    parcelas_sem_juros = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1)]
    )
    garantia_dias = models.PositiveSmallIntegerField(
        choices=GARANTIA_CHOICES, default=GARANTIA_PADRAO
    )
    afiliacao = models.ForeignKey(
        "afiliados.Afiliacao",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pedidos",
        verbose_name="Afiliação",
    )
    comissao_afiliado = models.PositiveSmallIntegerField(
        "Comissão do afiliado (%)", default=0
    )
    preco = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    cancelado_em = models.DateTimeField(null=True, blank=True, editable=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(preco__gte=0),
                name="vendas_pedido_preco_nao_negativo",
            ),
            models.CheckConstraint(
                condition=Q(afiliacao__isnull=True, comissao_afiliado=0)
                | Q(afiliacao__isnull=False, comissao_afiliado__gt=0),
                name="vendas_pedido_comissao_so_com_afiliado",
            ),
        ]

    def __str__(self):
        return f"Pedido #{self.pk}"

    @property
    def email_contato(self):
        """Para onde vão os e-mails do pedido: a conta, se já houver, ou o
        e-mail informado no checkout."""
        return self.usuario.email if self.usuario_id else self.comprador_email

    def recalcular_preco(self):
        """Recalcula e persiste `preco` a partir dos itens e descontos
        atuais. O resultado nunca fica negativo: descontos que passem do
        subtotal são limitados a zerar o valor."""
        subtotal = sum((item.preco for item in self.itens.all()), Decimal("0.00"))
        descontos = sum(
            (desconto.valor for desconto in self.descontos.all()), Decimal("0.00")
        )
        self.preco = max(subtotal - descontos, Decimal("0.00"))
        self.save(update_fields=["preco", "data_atualizacao"])

    @property
    def prazo_pagamento(self):
        """Até quando o pedido pode ser pago com os preços gravados nele
        (ConfiguracaoVendas.pedido_prazo_pagamento_horas, a partir do
        checkout)."""
        horas = ConfiguracaoVendas.carregar().pedido_prazo_pagamento_horas
        return self.data_criacao + timedelta(hours=horas)

    @property
    def prazo_pagamento_vencido(self):
        """Cancelado, ou fora do prazo mas ainda não cancelado pela task
        periódica. Não diz nada sobre ter sido pago: quem usa checa isso
        antes."""
        return self.cancelado_em is not None or timezone.now() >= self.prazo_pagamento

    def conceder_acesso(self):
        """Dá ao usuário a posse dos produtos comprados neste pedido.
        Idempotente (get_or_create): webhooks de pagamento podem ser
        reentregues pelo provedor. Vale mesmo para produto suspenso depois
        da compra: o que foi pago é honrado.
        """
        if self.usuario_id is None:
            return
        for item in self.itens.all():
            ProdutoUsuario.objects.get_or_create(
                usuario_id=self.usuario_id, produto_id=item.produto_id
            )

    def revogar_acesso(self):
        """Revoga a posse dada por `conceder_acesso` (estorno/chargeback).
        Idempotente.

        Preserva a posse de um produto que o usuário também comprou por
        outro pedido com pagamento aprovado.
        """
        if self.usuario_id is None:
            return
        for item in self.itens.all():
            if not self._tem_acesso_por_outro_pedido(item.produto_id):
                ProdutoUsuario.objects.filter(
                    usuario_id=self.usuario_id, produto_id=item.produto_id
                ).delete()

    def _tem_acesso_por_outro_pedido(self, produto_id):
        """Se o usuário comprou `produto_id` também por um pedido diferente
        deste, com pagamento aprovado."""
        # Import tardio: pagamentos.models importa Pedido daqui, então um
        # import no topo do módulo criaria um ciclo.
        from omiva.pagamentos.models import Pagamento

        return (
            PedidoItem.objects.filter(
                produto_id=produto_id,
                pedido__usuario_id=self.usuario_id,
                pedido__pagamentos__status=Pagamento.Status.APROVADO,
            )
            .exclude(pedido=self)
            .exists()
        )


class PedidoItem(models.Model):
    """Produto comprado num Pedido.

    Attributes:
        pedido (Pedido): Pedido do item
        produto (Produto): Produto comprado
        preco (Decimal): Preço do produto no fechamento do pedido (snapshot,
            independente do preço atual do produto)
        data_criacao (datetime): Data de criação do item
        data_atualizacao (datetime): Data de atualização do item
    """

    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="itens",
    )
    produto = models.ForeignKey(
        Produto,
        on_delete=models.PROTECT,
        related_name="pedido_itens",
    )
    preco = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.pedido} - {self.produto}"


class PedidoDesconto(models.Model):
    """Cupom aplicado a um Pedido.

    Attributes:
        pedido (Pedido): Pedido com desconto
        cupom (Cupom): Cupom aplicado
        valor (Decimal): Valor de desconto efetivamente aplicado (snapshot)
        data_criacao (datetime): Data em que o desconto foi aplicado
    """

    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="descontos",
    )
    cupom = models.ForeignKey(
        Cupom,
        on_delete=models.PROTECT,
        related_name="pedido_descontos",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Um mesmo cupom não pode ser contado duas vezes no mesmo pedido
            # (3x PROMO40 = 120%).
            models.UniqueConstraint(
                fields=["pedido", "cupom"],
                name="vendas_pedidodesconto_cupom_unico_por_pedido",
            ),
        ]

    def __str__(self):
        return f"{self.pedido} - {self.cupom}"


class PedidoHistorico(models.Model):
    """Registro de transição de status de um Pedido.

    Attributes:
        pedido (Pedido): Pedido
        status_anterior (str): Status antes da transição
        status_novo (str): Status depois da transição
        data_criacao (datetime): Data em que a transição ocorreu
    """

    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="historico",
    )
    status_anterior = models.CharField(max_length=30, blank=True)
    status_novo = models.CharField(max_length=30)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Sem ordem, o PostgreSQL devolve as linhas na ordem física, que não
        # é a de criação (#25). O pk desempata transições no mesmo instante.
        ordering = ["data_criacao", "pk"]

    def __str__(self):
        return f"{self.pedido} - {self.status_anterior} -> {self.status_novo}"
