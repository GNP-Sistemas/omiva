from datetime import timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import ArquivoUsuario
from omiva.conteudos.models import AulaUsuario
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import ModuloUsuario
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.models import Usuario

TIPO_DESCONTO_CHOICES = [
    ("percentual", "Percentual"),
    ("fixo", "Fixo"),
]

_CENTAVOS = Decimal("0.01")


def quantizar_valor(valor):
    """Arredonda para duas casas (ROUND_HALF_UP), como um valor monetário."""
    return Decimal(valor).quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


class Cupom(models.Model):
    """Código de desconto inserido manualmente pelo usuário.

    Attributes:
        codigo (str): Código do cupom (ex: "PROMO10")
        tipo (str): "percentual" ou "fixo"
        valor (Decimal): Percentual (0-100) ou valor fixo do desconto
        data_inicio (datetime): Início da validade
        data_fim (datetime): Fim da validade
        uso_maximo (int): Número máximo de usos totais (nulo = ilimitado)
        ativo (bool): Se o cupom está disponível para uso
        data_criacao (datetime): Data de criação do cupom
    """

    codigo = models.CharField(max_length=50, unique=True, verbose_name="Código")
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

    def __str__(self):
        return self.codigo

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
    """Pedido de venda.

    Attributes:
        usuario (Usuario): Comprador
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
        ]

    def __str__(self):
        return f"Pedido #{self.pk}"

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
        """Concede ao usuário acesso aos módulos/arquivos comprados neste
        pedido. Idempotente (usa get_or_create), pode ser chamado mais de
        uma vez com segurança — necessário porque webhooks de pagamento
        podem ser reentregues pelo provedor.
        """
        if self.usuario_id is None:
            return

        for item in self.itens.all():
            if item.modulo_id:
                ModuloUsuario.objects.get_or_create(
                    usuario=self.usuario, modulo=item.modulo
                )
                for aula in item.modulo.aulas.all():
                    AulaUsuario.objects.get_or_create(usuario=self.usuario, aula=aula)
            elif item.arquivo_id:
                ArquivoUsuario.objects.get_or_create(
                    usuario=self.usuario, arquivo=item.arquivo
                )

    def revogar_acesso(self):
        """Revoga o acesso concedido por `conceder_acesso` a este pedido
        (estorno/chargeback). Idempotente, pode ser chamado mais de uma vez
        com segurança.

        Antes de remover o acesso a um módulo/arquivo, verifica se o usuário
        ainda tem acesso a ele por outro pedido com pagamento aprovado
        (comprou de novo) — nesse caso, o acesso é preservado.
        """
        if self.usuario_id is None:
            return

        for item in self.itens.all():
            if item.modulo_id:
                self._revogar_acesso_modulo(item.modulo)
            elif item.arquivo_id:
                self._revogar_acesso_arquivo(item.arquivo)

    def _revogar_acesso_modulo(self, modulo):
        if self._tem_acesso_por_outro_pedido(modulo=modulo):
            return
        ModuloUsuario.objects.filter(usuario=self.usuario, modulo=modulo).delete()
        AulaUsuario.objects.filter(usuario=self.usuario, aula__modulo=modulo).delete()

    def _revogar_acesso_arquivo(self, arquivo):
        if self._tem_acesso_por_outro_pedido(arquivo=arquivo):
            return
        ArquivoUsuario.objects.filter(usuario=self.usuario, arquivo=arquivo).delete()

    def _tem_acesso_por_outro_pedido(self, *, modulo=None, arquivo=None):
        """Verifica se o usuário tem acesso a `modulo` ou `arquivo` por um
        pedido diferente deste, com pagamento aprovado.
        """
        # Import tardio: pagamentos.models importa Pedido daqui, então um
        # import no topo do módulo criaria um ciclo.
        from omiva.pagamentos.models import Pagamento

        filtro_produto = Q(modulo=modulo) if modulo else Q(arquivo=arquivo)
        return (
            PedidoItem.objects.filter(
                filtro_produto,
                pedido__usuario=self.usuario,
                pedido__pagamentos__status=Pagamento.Status.APROVADO,
            )
            .exclude(pedido=self)
            .exists()
        )


class PedidoItem(models.Model):
    """Produto comprado num Pedido: exatamente um módulo ou um arquivo.

    Attributes:
        pedido (Pedido): Pedido do item
        modulo (Modulo): Módulo comprado (mutuamente exclusivo com arquivo)
        arquivo (Arquivo): Arquivo comprado (mutuamente exclusivo com modulo)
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
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pedido_itens",
        verbose_name="Módulo",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pedido_itens",
    )
    preco = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(modulo__isnull=False, arquivo__isnull=True)
                    | Q(modulo__isnull=True, arquivo__isnull=False)
                ),
                name="vendas_pedidoitem_exatamente_um_produto",
            ),
        ]

    def __str__(self):
        return f"{self.pedido} - {self.produto}"

    @property
    def produto(self):
        return self.modulo or self.arquivo

    def clean(self):
        super().clean()
        campos = ("modulo", "arquivo")
        preenchidos = [campo for campo in campos if getattr(self, f"{campo}_id")]
        if len(preenchidos) != 1:
            erro = "Selecione exatamente um entre módulo e arquivo."
            raise ValidationError(dict.fromkeys(campos, erro))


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

    def __str__(self):
        return f"{self.pedido} - {self.status_anterior} -> {self.status_novo}"
