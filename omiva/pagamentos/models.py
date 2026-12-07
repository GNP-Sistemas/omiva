from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from omiva.pagamentos.gateways import GATEWAYS
from omiva.pagamentos.gateways import Meio
from omiva.vendas.models import Pedido


def validar_provedor(valor):
    """O provedor de um Pagamento novo precisa ser um gateway registrado em
    `omiva.pagamentos.gateways.GATEWAYS`. Pagamentos antigos de um gateway
    que saiu do registro continuam válidos no banco: a validação só roda no
    `full_clean()` de quem cria a cobrança."""
    if valor not in GATEWAYS:
        msg = f"Provedor de pagamento não registrado: {valor!r}."
        raise ValidationError(msg)


class Pagamento(models.Model):
    """Uma tentativa de cobrança de um Pedido em um provedor de pagamento.

    Um Pedido pode ter mais de um Pagamento (ex.: uma tentativa recusada
    seguida de uma nova tentativa). O status é atualizado a partir dos
    webhooks recebidos do provedor (ver PagamentoWebhookView).

    Attributes:
        pedido (Pedido): Pedido cobrado
        provedor (str): Provedor usado nesta tentativa (chave de GATEWAYS)
        status (str): Status atual do pagamento
        valor (Decimal): Valor cobrado do comprador: o preço do pedido no
            momento da criação, mais os juros se o parcelamento for com
            juros (ver financeiro.models.Rateio)
        meio (str): Meio de pagamento escolhido (Pix, cartão)
        parcelas (int): Parcelas no cartão (1 nos demais meios)
        id_externo (str): Identificador da cobrança no provedor
        id_transacao_externo (str): Identificador da transação efetivamente
            cobrada no provedor. Só é
            conhecido depois que a cobrança é concluída — preenchido pelo
            webhook/reconciliação — e é o que a API de estorno exige.
        aprovado_em (datetime): Primeira aprovação (vazio se nunca aprovado)
        garantia_ate (datetime): Fim do prazo de reembolso: a aprovação mais
            a garantia do pedido. O comprador pede o reembolso até lá, e os
            créditos da venda só são liberados depois
        data_criacao (datetime): Data de criação
        data_atualizacao (datetime): Data da última atualização de status
    """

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
    provedor = models.CharField(max_length=20, validators=[validar_provedor])
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDENTE
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    meio = models.CharField(max_length=20, choices=Meio.choices, default=Meio.PIX)
    parcelas = models.PositiveSmallIntegerField(default=1)
    id_externo = models.CharField(max_length=255, blank=True)
    id_transacao_externo = models.CharField(max_length=255, blank=True)
    aprovado_em = models.DateTimeField(null=True, blank=True, editable=False)
    garantia_ate = models.DateTimeField(null=True, blank=True, editable=False)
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

    def registrar_aprovacao(self, agora=None) -> None:
        """Grava a primeira aprovação e o fim da garantia do pedido.
        Idempotente: a disputa ganha (EM_DISPUTA -> APROVADO) não recomeça
        a garantia."""
        if self.aprovado_em is not None:
            return
        self.aprovado_em = agora or timezone.now()
        self.garantia_ate = self.aprovado_em + timedelta(days=self.pedido.garantia_dias)
        self.save(update_fields=["aprovado_em", "garantia_ate", "data_atualizacao"])


class Estorno(models.Model):
    """Um estorno confirmado pelo provedor, parcial ou total. Os débitos
    proporcionais no livro-razão (financeiro.Lancamento) apontam para ele.

    O estorno parcial mantém o Pagamento APROVADO; só o total o leva a
    ESTORNADO e revoga o acesso (ver pagamentos.services.aplicar_status).

    Attributes:
        pagamento (Pagamento): Pagamento estornado.
        id_externo (str): Identificador do estorno no provedor; vazio no
            estorno total registrado pela mudança de status, quando o evento
            não o identificou.
        centavos (int): Valor devolvido por este estorno.
        total (bool): Registrado pela mudança para ESTORNADO, com o que
            faltava estornar.
    """

    pagamento = models.ForeignKey(
        Pagamento, on_delete=models.PROTECT, related_name="estornos"
    )
    id_externo = models.CharField(max_length=255, blank=True)
    centavos = models.PositiveIntegerField()
    total = models.BooleanField(default=False)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["pagamento", "id_externo"],
                condition=~models.Q(id_externo=""),
                name="pagamentos_estorno_id_externo_unico_por_pagamento",
            ),
            models.UniqueConstraint(
                fields=["pagamento"],
                condition=models.Q(total=True),
                name="pagamentos_estorno_um_total_por_pagamento",
            ),
            models.CheckConstraint(
                condition=models.Q(centavos__gt=0),
                name="pagamentos_estorno_positivo",
            ),
        ]

    def __str__(self):
        return f"Estorno de {self.centavos} centavos do pagamento #{self.pagamento_id}"


class Reembolso(models.Model):
    """Pedido de reembolso feito pelo comprador dentro da garantia (ver
    pagamentos.services.solicitar_reembolso). O estorno do que faltava é
    disparado no gateway na hora; quem o confirma é o webhook, que leva o
    Pagamento a ESTORNADO. Um por pagamento.

    Attributes:
        pagamento (Pagamento): Pagamento reembolsado.
        usuario (Usuario): Comprador que pediu.
        motivo (str): Motivo escolhido na lista (opcional).
        comentario (str): Texto livre do comprador (opcional).
        centavos (int): Valor pedido de volta (o que faltava estornar).
        id_externo (str): Identificador do estorno no gateway.
    """

    class Motivo(models.TextChoices):
        NAO_ERA_O_ESPERADO = (
            "nao_era_o_esperado",
            "O conteúdo não era o que eu esperava",
        )
        QUALIDADE = "qualidade", "Não gostei da qualidade"
        SEM_TEMPO = "sem_tempo", "Não vou ter tempo de usar"
        COMPRA_ENGANO = "compra_engano", "Comprei por engano"
        OUTRO = "outro", "Outro motivo"

    pagamento = models.OneToOneField(
        Pagamento, on_delete=models.PROTECT, related_name="reembolso"
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reembolsos"
    )
    motivo = models.CharField(max_length=30, choices=Motivo.choices, blank=True)
    comentario = models.TextField(max_length=1000, blank=True)
    centavos = models.PositiveIntegerField()
    id_externo = models.CharField(max_length=255, blank=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(centavos__gt=0),
                name="pagamentos_reembolso_positivo",
            ),
        ]

    def __str__(self):
        return f"Reembolso do pagamento #{self.pagamento_id}"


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
        id_evento_externo (str): Identificador do evento no provedor. Único
            quando preenchido: uma reentrega do
            mesmo evento é reconhecida e ignorada pelo webhook.
        data_criacao (datetime): Data de recebimento do evento
    """

    class Origem(models.TextChoices):
        WEBHOOK = "webhook", "Webhook do provedor"
        RECONCILIACAO = "reconciliacao", "Reconciliação periódica"
        CHECKOUT = "checkout", "Fluxo de checkout"
        ADMIN = "admin", "Ação administrativa"
        COMPRADOR = "comprador", "Pedido do comprador"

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
            # Deduplica reentregas de webhook. A unicidade é global, não por
            # provedor: um adaptador cujos ids possam colidir com os de outro
            # provedor precisa prefixá-los.
            models.UniqueConstraint(
                fields=["id_evento_externo"],
                condition=~models.Q(id_evento_externo=""),
                name="pagamentos_pagamentoevento_id_evento_externo_unico",
            ),
        ]

    def __str__(self):
        return f"{self.pagamento} - {self.tipo_evento}"
