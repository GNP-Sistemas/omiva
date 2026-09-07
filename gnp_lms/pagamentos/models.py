from django.db import models

from gnp_lms.vendas.models import Pedido


class Pagamento(models.Model):
    """Uma tentativa de cobrança de um Pedido em um provedor de pagamento.

    Um Pedido pode ter mais de um Pagamento (ex.: uma tentativa recusada
    seguida de uma nova tentativa). O status é atualizado a partir dos
    webhooks recebidos do provedor (ver PagamentoWebhookView).

    Attributes:
        pedido (Pedido): Pedido cobrado
        provedor (str): Provedor usado nesta tentativa (stripe, pagarme, ...)
        status (str): Status atual do pagamento
        valor (Decimal): Valor cobrado (snapshot de pedido.preco no momento da criação)
        id_externo (str): Identificador da cobrança no provedor
        data_criacao (datetime): Data de criação
        data_atualizacao (datetime): Data da última atualização de status
    """

    class Provedor(models.TextChoices):
        STRIPE = "stripe", "Stripe"
        PAGARME = "pagarme", "Pagar.me"
        MERCADO_PAGO = "mercado_pago", "Mercado Pago"
        MANUAL = "manual", "Manual (sem gateway)"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        APROVADO = "aprovado", "Aprovado"
        RECUSADO = "recusado", "Recusado"
        CANCELADO = "cancelado", "Cancelado"
        EM_DISPUTA = "em_disputa", "Em disputa"
        ESTORNADO = "estornado", "Estornado"

    pedido = models.ForeignKey(Pedido, on_delete=models.PROTECT, related_name="pagamentos")
    provedor = models.CharField(max_length=20, choices=Provedor.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDENTE)
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    id_externo = models.CharField(max_length=255, blank=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provedor", "id_externo"],
                condition=~models.Q(id_externo=""),
                name="pagamentos_pagamento_id_externo_unico_por_provedor",
            ),
        ]

    def __str__(self):
        return f"Pagamento #{self.pk} - {self.pedido} - {self.get_status_display()}"


class PagamentoEvento(models.Model):
    """Registro bruto de um evento de webhook recebido para um Pagamento,
    para auditoria/reconciliação.

    Attributes:
        pagamento (Pagamento): Pagamento relacionado ao evento
        tipo_evento (str): Tipo bruto do evento, conforme o provedor
        payload (dict): Payload bruto do evento
        data_criacao (datetime): Data de recebimento do evento
    """

    pagamento = models.ForeignKey(Pagamento, on_delete=models.CASCADE, related_name="eventos")
    tipo_evento = models.CharField(max_length=100)
    payload = models.JSONField()
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.pagamento} - {self.tipo_evento}"
