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
        id_externo (str): Identificador da cobrança no provedor (na Stripe,
            a Checkout Session `cs_...`)
        id_transacao_externo (str): Identificador da transação efetivamente
            cobrada no provedor (na Stripe, o PaymentIntent `pi_...`). Só é
            conhecido depois que a cobrança é concluída — preenchido pelo
            webhook/reconciliação — e é o que a API de estorno exige.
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
        CHARGEBACK = "chargeback", "Contestado"

    pedido = models.ForeignKey(
        Pedido, on_delete=models.PROTECT, related_name="pagamentos"
    )
    provedor = models.CharField(max_length=20, choices=Provedor.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDENTE
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    id_externo = models.CharField(max_length=255, blank=True)
    id_transacao_externo = models.CharField(max_length=255, blank=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        permissions = [
            # Concedida a poucos operadores: dispara um estorno total no
            # provedor pelo admin (ver PagamentoAdmin.estornar_total).
            ("estornar_pagamento", "Pode estornar pagamento"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["provedor", "id_externo"],
                condition=~models.Q(id_externo=""),
                name="pagamentos_pagamento_id_externo_unico_por_provedor",
            ),
        ]

    def __str__(self):
        return f"Pagamento #{self.pk} - {self.pedido} - {self.get_status_display()}"

    @property
    def pode_ser_estornado(self) -> bool:
        """Só um pagamento APROVADO com a transação do provedor conhecida
        pode ter o estorno disparado pelo app."""
        return self.status == self.Status.APROVADO and bool(self.id_transacao_externo)


class PagamentoEvento(models.Model):
    """Registro de um evento que tentou (ou conseguiu) mudar o status de um
    Pagamento, para auditoria/reconciliação: webhook do provedor, consulta
    da reconciliação periódica, cancelamento no checkout, etc.

    Gravado sempre por `pagamentos.services.aplicar_status`, inclusive quando
    a transição de status é recusada — o registro é a trilha do que chegou,
    não do que foi aplicado.

    Attributes:
        pagamento (Pagamento): Pagamento relacionado ao evento
        origem (str): Quem gerou o evento (webhook, reconciliacao, ...)
        tipo_evento (str): Tipo bruto do evento, conforme o provedor/origem
        payload (dict): Payload bruto do evento
        id_evento_externo (str): Identificador do evento no provedor (ex.:
            `evt_...` da Stripe). Único quando preenchido: uma reentrega do
            mesmo evento é reconhecida e ignorada pelo webhook.
        data_criacao (datetime): Data de recebimento do evento
    """

    class Origem(models.TextChoices):
        WEBHOOK = "webhook", "Webhook do provedor"
        RECONCILIACAO = "reconciliacao", "Reconciliação periódica"
        CHECKOUT = "checkout", "Fluxo de checkout"
        ADMIN = "admin", "Ação administrativa"

    pagamento = models.ForeignKey(
        Pagamento, on_delete=models.CASCADE, related_name="eventos"
    )
    origem = models.CharField(
        max_length=20, choices=Origem.choices, default=Origem.WEBHOOK
    )
    tipo_evento = models.CharField(max_length=100)
    payload = models.JSONField()
    id_evento_externo = models.CharField(max_length=255, blank=True, default="")
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Os ids de evento são únicos dentro de cada provedor e trazem um
            # prefixo próprio (ex.: "evt_" na Stripe), então a unicidade
            # global é suficiente para deduplicar reentregas de webhook.
            models.UniqueConstraint(
                fields=["id_evento_externo"],
                condition=~models.Q(id_evento_externo=""),
                name="pagamentos_pagamentoevento_id_evento_externo_unico",
            ),
        ]

    def __str__(self):
        return f"{self.pagamento} - {self.tipo_evento}"
