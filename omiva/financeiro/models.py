"""Dinheiro da plataforma, do produtor e do afiliado, sem nada de gateway.

Todos os valores ficam em centavos (inteiros). O saldo que o produtor e o
afiliado veem é a soma dos `Lancamento`s deles (o livro-razão), conferida
todo dia com o saldo no gateway (ver services.conferir_saldos).
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F
from django.db.models import Q

from omiva.financeiro.rateio import de_centavos
from omiva.pagamentos.gateways import Papel
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.pagamentos.gateways import StatusRepasse


class ContaRecebimento(models.Model):
    """O recebedor de um usuário num gateway: o cadastro dele no provedor
    (dados pessoais ou da empresa, conta bancária e verificação de
    identidade), que recebe a parte dele de cada venda.

    Só existe depois de criado no gateway (`id_externo` sempre preenchido).
    Um por usuário por gateway.

    Attributes:
        usuario (Usuario): Dono da conta (produtor e/ou afiliado).
        provedor (str): Gateway da conta (chave de GATEWAYS).
        id_externo (str): Identificador do recebedor no gateway.
        situacao (str): Situação da verificação no gateway.
    """

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="contas_recebimento",
    )
    provedor = models.CharField(max_length=20)
    id_externo = models.CharField(max_length=255)
    situacao = models.CharField(
        max_length=20,
        choices=SituacaoRecebedor.choices,
        default=SituacaoRecebedor.PENDENTE,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Conta de recebimento"
        verbose_name_plural = "Contas de recebimento"
        permissions = [
            # Consultar o gateway de novo pelo painel da equipe (#11).
            ("sincronizar_conta", "Pode consultar a conta no gateway"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "provedor"],
                name="financeiro_conta_uma_por_usuario_e_gateway",
            ),
            models.UniqueConstraint(
                fields=["provedor", "id_externo"],
                name="financeiro_conta_id_externo_unico_por_gateway",
            ),
        ]

    def __str__(self):
        return f"{self.usuario} - {self.provedor} ({self.get_situacao_display()})"

    @property
    def pode_vender(self) -> bool:
        """Em verificação ou ativa: os produtos do dono ficam à venda."""
        return self.situacao != SituacaoRecebedor.RECUSADA

    @property
    def pode_receber_repasse(self) -> bool:
        return self.situacao == SituacaoRecebedor.ATIVA


class Rateio(models.Model):
    """Como o valor de um Pagamento se divide, calculado na criação dele
    (financeiro.rateio.calcular) com as taxas do painel daquele momento.

    `total_centavos` é o que o comprador paga (`Pagamento.valor`):
    o preço à vista mais os juros, se o parcelamento for com juros. A
    soma das três partes é sempre o total.

    Attributes:
        pagamento (Pagamento): Pagamento dividido.
        preco_centavos (int): Preço à vista do pedido.
        parcelas (int): Parcelas no cartão (1 no Pix).
        sem_juros (bool): Parcelado sem juros pelo produtor: os juros saem
            da parte dele em vez de serem cobrados do comprador.
        juros_centavos (int): Juros do parcelamento (Tabela Price), todos
            da plataforma, cobrados do comprador ou do produtor.
        total_centavos (int): Valor cobrado do comprador.
        taxa_percentual (Decimal): Taxa percentual do painel, na criação.
        taxa_fixa_centavos (int): Taxa fixa do painel, na criação.
        juros_mensal (Decimal): Juros ao mês do painel, na criação.
        plataforma_centavos (int): Taxa, juros e o centavo de sobra.
        produtor (Usuario): Dono dos produtos do pedido.
        produtor_centavos (int): Parte do produtor.
        afiliado (Usuario | None): Afiliado da venda (#10).
        afiliado_centavos (int): Comissão do afiliado, sobre o preço à vista
            menos a taxa da plataforma.
    """

    pagamento = models.OneToOneField(
        "pagamentos.Pagamento", on_delete=models.PROTECT, related_name="rateio"
    )
    preco_centavos = models.PositiveIntegerField()
    parcelas = models.PositiveSmallIntegerField(default=1)
    sem_juros = models.BooleanField(default=False)
    juros_centavos = models.PositiveIntegerField(default=0)
    total_centavos = models.PositiveIntegerField()
    taxa_percentual = models.DecimalField(max_digits=5, decimal_places=2)
    taxa_fixa_centavos = models.PositiveIntegerField()
    juros_mensal = models.DecimalField(max_digits=5, decimal_places=2)
    plataforma_centavos = models.PositiveIntegerField()
    produtor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    produtor_centavos = models.PositiveIntegerField()
    afiliado = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    afiliado_centavos = models.PositiveIntegerField(default=0)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    total_centavos=F("plataforma_centavos")
                    + F("produtor_centavos")
                    + F("afiliado_centavos")
                ),
                name="financeiro_rateio_partes_somam_o_total",
            ),
        ]

    def __str__(self):
        return f"Rateio do pagamento #{self.pagamento_id}"

    def partes(self) -> list[tuple[str, int | None, int]]:
        """(papel, usuário, centavos) de cada parte com valor, a plataforma
        primeiro."""
        partes = [
            (Papel.PLATAFORMA, None, self.plataforma_centavos),
            (Papel.PRODUTOR, self.produtor_id, self.produtor_centavos),
        ]
        if self.afiliado_id and self.afiliado_centavos:
            partes.append((Papel.AFILIADO, self.afiliado_id, self.afiliado_centavos))
        return partes


class Repasse(models.Model):
    """Saque: transferência do saldo de um recebedor para a conta bancária
    dele, pedida por ele (ver services.solicitar_repasse).

    Attributes:
        usuario (Usuario): Quem recebe.
        provedor (str): Gateway da conta de recebimento.
        centavos (int): Valor transferido (o sacado menos a taxa).
        taxa_centavos (int): Taxa do saque, paga pelo recebedor (#9).
        status (str): Status normalizado no gateway.
        id_externo (str): Identificador do repasse no gateway.
        chave (str): Chave de idempotência: o mesmo pedido nunca vira dois
            repasses.
    """

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="repasses"
    )
    provedor = models.CharField(max_length=20)
    centavos = models.PositiveIntegerField()
    taxa_centavos = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=20, choices=StatusRepasse.choices, default=StatusRepasse.PENDENTE
    )
    id_externo = models.CharField(max_length=255, blank=True)
    chave = models.CharField(max_length=100, unique=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(centavos__gt=0), name="financeiro_repasse_positivo"
            ),
        ]

    def __str__(self):
        return f"Repasse #{self.pk} - {self.usuario} ({self.get_status_display()})"

    @property
    def valor(self) -> Decimal:
        return de_centavos(self.centavos)

    @property
    def taxa(self) -> Decimal:
        return de_centavos(self.taxa_centavos)


class Lancamento(models.Model):
    """Uma linha do livro-razão: crédito (centavos > 0) ou débito (< 0) no
    saldo de um usuário num gateway, ou na receita da plataforma
    (`usuario` vazio).

    Um valor conta como disponível a partir de `liberado_em`; antes disso
    está "a liberar". Lançamentos nunca são editados nem apagados: uma
    correção é outro lançamento. `chave` torna cada efeito idempotente
    (reentregas de webhook, reconciliação).

    Attributes:
        provedor (str): Gateway onde o dinheiro está.
        usuario (Usuario | None): Dono do saldo; vazio na plataforma.
        papel (str): Papel na venda (vazio no repasse, que sai do saldo
            todo do usuário).
        tipo (str): O que gerou o lançamento.
        centavos (int): Valor, positivo no crédito e negativo no débito.
        liberado_em (datetime): Quando passa a contar como disponível.
        parcela (int | None): Parcela do cartão do crédito de venda.
        pagamento (Pagamento | None): Venda de origem.
        estorno (Estorno | None): Estorno de origem.
        repasse (Repasse | None): Repasse de origem (o débito do repasse,
            a taxa dele e a devolução quando ele falha).
        credito (Lancamento | None): Crédito de venda que este débito
            reverte (estorno e contestação).
        chave (str): Identifica o efeito, para não lançá-lo duas vezes.
    """

    class Tipo(models.TextChoices):
        VENDA = "venda", "Venda"
        ESTORNO = "estorno", "Estorno"
        CHARGEBACK = "chargeback", "Contestação"
        REPASSE = "repasse", "Repasse"
        REPASSE_DEVOLVIDO = "repasse_devolvido", "Repasse devolvido"
        TAXA_REPASSE = "taxa_repasse", "Taxa de saque"

    provedor = models.CharField(max_length=20)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lancamentos",
    )
    papel = models.CharField(max_length=20, choices=Papel.choices, blank=True)
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    centavos = models.BigIntegerField()
    liberado_em = models.DateTimeField()
    parcela = models.PositiveSmallIntegerField(null=True, blank=True)
    pagamento = models.ForeignKey(
        "pagamentos.Pagamento",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lancamentos",
    )
    estorno = models.ForeignKey(
        "pagamentos.Estorno",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lancamentos",
    )
    repasse = models.ForeignKey(
        Repasse,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lancamentos",
    )
    credito = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="debitos",
    )
    chave = models.CharField(max_length=100, unique=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Lançamento"
        verbose_name_plural = "Lançamentos"
        indexes = [
            models.Index(
                fields=["usuario", "provedor", "liberado_em"],
                name="financeiro_lanc_saldo_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(usuario__isnull=True, papel=Papel.PLATAFORMA)
                | (Q(usuario__isnull=False) & ~Q(papel=Papel.PLATAFORMA)),
                name="financeiro_lancamento_sem_usuario_so_da_plataforma",
            ),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.centavos} ({self.chave})"


class DivergenciaSaldo(models.Model):
    """Diferença entre o saldo de um recebedor no gateway e o do
    livro-razão, achada pela conferência diária (services.conferir_saldos).
    A equipe acompanha e marca como conferida em /equipe/divergencias/; a
    conferência é definitiva (se o saldo voltar a divergir, a do dia
    seguinte cria outra).

    Attributes:
        conta (ContaRecebimento): Conta conferida.
        saldo_gateway_centavos (int): Disponível + a liberar no gateway.
        saldo_livro_centavos (int): Disponível + a liberar no livro-razão.
        conferida_em (datetime): Quando a equipe conferiu. Vazio se pendente.
        conferida_por (Usuario): Quem conferiu.
        nota (str): O que a equipe achou.
    """

    conta = models.ForeignKey(
        ContaRecebimento, on_delete=models.PROTECT, related_name="divergencias"
    )
    saldo_gateway_centavos = models.BigIntegerField()
    saldo_livro_centavos = models.BigIntegerField()
    conferida_em = models.DateTimeField(null=True, blank=True, editable=False)
    conferida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="divergencias_conferidas",
    )
    nota = models.TextField(blank=True, editable=False)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Divergência de saldo"
        verbose_name_plural = "Divergências de saldo"
        permissions = [
            ("conferir_divergencia", "Pode marcar divergência como conferida"),
        ]

    def __str__(self):
        return f"{self.conta}: gateway {self.saldo_gateway_centavos}, livro {self.saldo_livro_centavos}"

    @property
    def diferenca_centavos(self) -> int:
        return self.saldo_gateway_centavos - self.saldo_livro_centavos
