from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


class ConfiguracaoSingleton(models.Model):
    """Base para configurações editáveis pelo admin com um único registro
    (pk=1). Leia sempre via `carregar()`, que cria o registro com os
    defaults dos campos na primeira vez."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def carregar(cls):
        configuracao, _ = cls.objects.get_or_create(pk=1)
        return configuracao


class ConfiguracaoSistema(ConfiguracaoSingleton):
    """Configurações gerais do sistema, editáveis no painel de configurações.

    Attributes:
        nome_sistema (str): Nome exibido no título das páginas e na barra de
            navegação.
    """

    nome_sistema = models.CharField(
        max_length=255,
        default="MJ Cursos",
        verbose_name="Nome do sistema",
        help_text="Exibido no título das páginas e na barra de navegação.",
    )

    class Meta:
        verbose_name = "Configuração do sistema"
        verbose_name_plural = "Configurações do sistema"

    def __str__(self):
        return "Configurações do sistema"


class ConfiguracaoVendas(ConfiguracaoSingleton):
    """Configurações do app de vendas, editáveis pelo admin.

    Attributes:
        cupom_reserva_checkout_minutos (int): Por quanto tempo um pedido
            recém-fechado reserva o uso do cupom enquanto o usuário não
            inicia o pagamento.
        cupom_reserva_pendente_horas (int): Por quanto tempo um pagamento
            PENDENTE (ex.: boleto/pix aguardando) continua reservando o uso
            do cupom.
        valor_minimo_pedido (Decimal): Menor valor com que um pedido pode
            ser finalizado e pago.
        pedido_prazo_pagamento_horas (int): Por quanto tempo, a partir do
            checkout, um pedido pode ser pago com os preços gravados nele.
            Vencido sem pagamento, é cancelado automaticamente.
    """

    cupom_reserva_checkout_minutos = models.PositiveIntegerField(
        default=30,
        verbose_name="Reserva do cupom após o checkout (minutos)",
        help_text=(
            "Tempo em que um pedido recém-fechado, ainda sem pagamento "
            "iniciado, conta como uso do cupom."
        ),
    )
    cupom_reserva_pendente_horas = models.PositiveIntegerField(
        default=24,
        verbose_name="Reserva do cupom com pagamento pendente (horas)",
        help_text=(
            "Tempo em que um pagamento pendente (ex.: boleto ou pix aguardando "
            "compensação) conta como uso do cupom. Depois disso o uso é "
            "liberado para outros clientes."
        ),
    )
    valor_minimo_pedido = models.DecimalField(
        default=Decimal("0.50"),
        max_digits=10,
        decimal_places=2,
        # Piso da Stripe para BRL: abaixo disso a cobrança é rejeitada e, em
        # valor zero, o pedido poderia ser aprovado sem cobrança alguma.
        validators=[MinValueValidator(Decimal("0.50"))],
        verbose_name="Valor mínimo do pedido (R$)",
        help_text=(
            "Menor valor com que um pedido pode ser finalizado e pago. "
            "Checado no checkout e de novo antes de criar a cobrança. Não "
            "pode ser menor que R$ 0,50, o mínimo aceito pela Stripe."
        ),
    )
    pedido_prazo_pagamento_horas = models.PositiveIntegerField(
        default=24,
        validators=[MinValueValidator(1)],
        verbose_name="Prazo para pagar o pedido (horas)",
        help_text=(
            "Tempo, a partir do fechamento do pedido, em que ele pode ser pago "
            "com os preços e descontos daquele momento. Vencido sem pagamento, "
            "o pedido é cancelado automaticamente e o cliente precisa refazer a "
            "compra pelo carrinho, com os preços atuais."
        ),
    )

    class Meta:
        verbose_name = "Configuração de vendas"
        verbose_name_plural = "Configurações de vendas"

    def __str__(self):
        return "Configurações de vendas"
