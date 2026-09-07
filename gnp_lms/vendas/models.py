from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import ArquivoUsuario
from gnp_lms.conteudos.models import AulaUsuario
from gnp_lms.conteudos.models import Pacote
from gnp_lms.conteudos.models import PacoteUsuario
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import ModuloUsuario
from gnp_lms.usuarios.models import Usuario

TIPO_DESCONTO_CHOICES = [
    ("percentual", "Percentual"),
    ("fixo", "Fixo"),
]


class ProdutoRefBase(models.Model):
    """Referencia exatamente um produto vendável: módulo, arquivo ou pacote.

    Attributes:
        modulo (Modulo): Módulo referenciado (mutuamente exclusivo com arquivo/pacote)
        arquivo (Arquivo): Arquivo referenciado (mutuamente exclusivo com modulo/pacote)
        pacote (Pacote): Pacote referenciado (mutuamente exclusivo com modulo/arquivo)
    """

    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_modulo",
        verbose_name="Módulo",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_arquivo",
    )
    pacote = models.ForeignKey(
        Pacote,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_pacote",
    )

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(modulo__isnull=False, arquivo__isnull=True, pacote__isnull=True)
                    | Q(modulo__isnull=True, arquivo__isnull=False, pacote__isnull=True)
                    | Q(modulo__isnull=True, arquivo__isnull=True, pacote__isnull=False)
                ),
                name="%(app_label)s_%(class)s_exatamente_um_produto",
            ),
        ]

    @property
    def produto(self):
        return self.modulo or self.arquivo or self.pacote

    def clean(self):
        super().clean()
        campos = ("modulo", "arquivo", "pacote")
        preenchidos = [campo for campo in campos if getattr(self, f"{campo}_id")]
        if len(preenchidos) != 1:
            erro = "Selecione exatamente um entre módulo, arquivo e pacote."
            raise ValidationError(dict.fromkeys(campos, erro))


class ItemBase(ProdutoRefBase):
    """Linha de item com preço próprio (snapshot) e timestamps.

    Attributes:
        preco (Decimal): Preço do item no momento da adição (independente do
                          preço atual do módulo/arquivo/pacote referenciado)
        data_criacao (datetime): Data de criação do item
        data_atualizacao (datetime): Data de atualização do item
    """

    preco = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta(ProdutoRefBase.Meta):
        abstract = True


class PedidoCarrinhoBase(models.Model):
    """Cabeçalho comum a Pedido e Carrinho.

    Attributes:
        usuario (Usuario): Usuário dono do registro (nulo enquanto anônimo)
        preco (Decimal): Soma dos itens (denormalizado)
        data_criacao (datetime): Data de criação
        data_atualizacao (datetime): Data de atualização
    """

    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_usuario",
    )
    preco = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def recalcular_preco(self):
        """Recalcula e persiste `preco` a partir dos itens/descontos/acréscimos atuais."""
        itens = list(self.itens.all())
        subtotal = sum((item.preco for item in itens), Decimal("0.00"))
        desconto_itens = sum(
            (desconto.valor for item in itens for desconto in item.descontos.all()),
            Decimal("0.00"),
        )
        acrescimo_itens = sum(
            (acrescimo.valor for item in itens for acrescimo in item.acrescimos.all()),
            Decimal("0.00"),
        )
        desconto_pedido = sum((desconto.valor for desconto in self.descontos.all()), Decimal("0.00"))
        self.preco = subtotal - desconto_itens + acrescimo_itens - desconto_pedido
        self.save(update_fields=["preco", "data_atualizacao"])


class HistoricoBase(models.Model):
    """Registro de transição de status.

    Attributes:
        status_anterior (str): Status antes da transição
        status_novo (str): Status depois da transição
        data_criacao (datetime): Data em que a transição ocorreu
    """

    status_anterior = models.CharField(max_length=30, blank=True)
    status_novo = models.CharField(max_length=30)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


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
    data_inicio = models.DateTimeField(blank=True, null=True, verbose_name="Data início")
    data_fim = models.DateTimeField(blank=True, null=True)
    uso_maximo = models.PositiveIntegerField(blank=True, null=True, verbose_name="Uso máximo")
    ativo = models.BooleanField(default=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.codigo


class Promocao(models.Model):
    """Desconto automático aplicado a produtos específicos, sem código.

    Attributes:
        nome (str): Nome da promoção
        descricao (str): Descrição da promoção
        tipo (str): "percentual" ou "fixo"
        valor (Decimal): Percentual (0-100) ou valor fixo do desconto
        data_inicio (datetime): Início da validade
        data_fim (datetime): Fim da validade
        ativo (bool): Se a promoção está ativa
        data_criacao (datetime): Data de criação da promoção
    """

    nome = models.CharField(max_length=100)
    descricao = models.TextField(blank=True, verbose_name="Descrição")
    tipo = models.CharField(max_length=10, choices=TIPO_DESCONTO_CHOICES)
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_inicio = models.DateTimeField(blank=True, null=True, verbose_name="Data início")
    data_fim = models.DateTimeField(blank=True, null=True)
    ativo = models.BooleanField(default=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nome

    @property
    def vigente(self):
        if not self.ativo:
            return False
        agora = timezone.now()
        if self.data_inicio and self.data_inicio > agora:
            return False
        if self.data_fim and self.data_fim < agora:
            return False
        return True

    def calcular_preco(self, preco):
        """Aplica o desconto da promoção sobre `preco` (sem checar vigência)."""
        preco = Decimal(preco)
        if self.tipo == "percentual":
            desconto = preco * (self.valor / Decimal("100"))
        else:
            desconto = self.valor
        return max(preco - desconto, Decimal("0.00"))


class PromocaoItem(ProdutoRefBase):
    """Produto ao qual uma Promocao se aplica."""

    promocao = models.ForeignKey(
        Promocao,
        on_delete=models.CASCADE,
        related_name="promocao_itens",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta(ProdutoRefBase.Meta):
        pass

    def __str__(self):
        return f"{self.promocao} - {self.produto}"


class DescontoAplicadoBase(models.Model):
    """Aplicação de um Cupom ou uma Promocao a um Pedido/Carrinho (ou item).

    Attributes:
        cupom (Cupom): Cupom aplicado (mutuamente exclusivo com promocao)
        promocao (Promocao): Promoção aplicada (mutuamente exclusivo com cupom)
        valor (Decimal): Valor de desconto efetivamente aplicado (snapshot)
        data_criacao (datetime): Data em que o desconto foi aplicado
    """

    cupom = models.ForeignKey(
        Cupom,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_cupom",
    )
    promocao = models.ForeignKey(
        Promocao,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_promocao",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(cupom__isnull=False, promocao__isnull=True)
                    | Q(cupom__isnull=True, promocao__isnull=False)
                ),
                name="%(app_label)s_%(class)s_exatamente_um_desconto",
            ),
        ]

    @property
    def origem(self):
        return self.cupom or self.promocao

    def clean(self):
        super().clean()
        campos = ("cupom", "promocao")
        preenchidos = [campo for campo in campos if getattr(self, f"{campo}_id")]
        if len(preenchidos) != 1:
            erro = "Selecione exatamente um entre cupom e promoção."
            raise ValidationError(dict.fromkeys(campos, erro))


class Pedido(PedidoCarrinhoBase):
    """Pedido de venda. Pode ser criado por usuário anônimo; finalizá-lo exige
    a criação de um Usuario.

    Attributes:
        carrinho (Carrinho): Carrinho de origem, se houver (apenas rastreabilidade)
    """

    carrinho = models.ForeignKey(
        "Carrinho",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos",
    )

    def __str__(self):
        return f"Pedido #{self.pk}"

    def conceder_acesso(self):
        """Concede ao usuário acesso aos módulos/arquivos comprados neste
        pedido. Idempotente (usa get_or_create), pode ser chamado mais de
        uma vez com segurança — necessário porque webhooks de pagamento
        podem ser reentregues pelo provedor.

        Um item de pacote não dá acesso via PacoteUsuario (que é apenas o
        comprovante da compra do pacote); concede-se acesso a cada módulo/
        arquivo incluído no pacote individualmente, conforme documentado em
        PacoteUsuario.
        """
        if self.usuario_id is None:
            return

        for item in self.itens.all():
            if item.modulo_id:
                ModuloUsuario.objects.get_or_create(usuario=self.usuario, modulo=item.modulo)
                self._conceder_acesso_aulas(item.modulo)
            elif item.arquivo_id:
                ArquivoUsuario.objects.get_or_create(usuario=self.usuario, arquivo=item.arquivo)
            elif item.pacote_id:
                PacoteUsuario.objects.get_or_create(usuario=self.usuario, pacote=item.pacote)
                for modulo in item.pacote.modulos.all():
                    ModuloUsuario.objects.get_or_create(usuario=self.usuario, modulo=modulo)
                    self._conceder_acesso_aulas(modulo)
                for arquivo in item.pacote.arquivos.all():
                    ArquivoUsuario.objects.get_or_create(usuario=self.usuario, arquivo=arquivo)

    def _conceder_acesso_aulas(self, modulo):
        """Libera todas as aulas do módulo para o usuário do pedido."""
        for aula in modulo.aulas.all():
            AulaUsuario.objects.get_or_create(usuario=self.usuario, aula=aula)

    def revogar_acesso(self):
        """Revoga o acesso concedido por `conceder_acesso` a este pedido
        (estorno/chargeback). Idempotente, pode ser chamado mais de uma vez
        com segurança.

        Antes de remover o acesso a um módulo/arquivo, verifica se o usuário
        ainda tem acesso a ele por outro pedido com pagamento aprovado
        (comprou de novo, ou também via um pacote comprado separadamente) —
        nesse caso, o acesso é preservado.

        Não remove o `PacoteUsuario` de itens de pacote: ele é apenas o
        comprovante histórico da compra do pacote (não controla acesso,
        conforme documentado em PacoteUsuario), então preservá-lo mantém o
        registro de que a compra existiu, mesmo estornada.
        """
        if self.usuario_id is None:
            return

        for item in self.itens.all():
            if item.modulo_id:
                self._revogar_acesso_modulo(item.modulo)
            elif item.arquivo_id:
                self._revogar_acesso_arquivo(item.arquivo)
            elif item.pacote_id:
                for modulo in item.pacote.modulos.all():
                    self._revogar_acesso_modulo(modulo)
                for arquivo in item.pacote.arquivos.all():
                    self._revogar_acesso_arquivo(arquivo)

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
        """Verifica se o usuário tem acesso a `modulo` ou `arquivo` (direto
        ou incluído em um pacote) por um pedido diferente deste, com
        pagamento aprovado.
        """
        # Import tardio: pagamentos.models importa Pedido daqui, então um
        # import no topo do módulo criaria um ciclo.
        from gnp_lms.pagamentos.models import Pagamento

        filtro_produto = Q(modulo=modulo) | Q(pacote__modulos=modulo) if modulo else Q(
            arquivo=arquivo
        ) | Q(pacote__arquivos=arquivo)
        return (
            PedidoItem.objects.filter(
                filtro_produto,
                pedido__usuario=self.usuario,
                pedido__pagamentos__status=Pagamento.Status.APROVADO,
            )
            .exclude(pedido=self)
            .exists()
        )


class PedidoItem(ItemBase):
    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="itens",
    )

    class Meta(ItemBase.Meta):
        pass

    def __str__(self):
        return f"{self.pedido} - {self.modulo or self.arquivo or self.pacote}"


class PedidoItemDesconto(models.Model):
    pedido_item = models.ForeignKey(
        PedidoItem,
        on_delete=models.CASCADE,
        related_name="descontos",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.pedido_item} - desconto {self.valor}"


class PedidoItemAcrescimo(models.Model):
    pedido_item = models.ForeignKey(
        PedidoItem,
        on_delete=models.CASCADE,
        related_name="acrescimos",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.pedido_item} - acréscimo {self.valor}"


class PedidoDesconto(DescontoAplicadoBase):
    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="descontos",
    )

    class Meta(DescontoAplicadoBase.Meta):
        pass

    def __str__(self):
        return f"{self.pedido} - {self.cupom or self.promocao}"


class PedidoHistorico(HistoricoBase):
    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="historico",
    )

    def __str__(self):
        return f"{self.pedido} - {self.status_anterior} -> {self.status_novo}"


class Carrinho(PedidoCarrinhoBase):
    """Carrinho de compras. Registro separado de Pedido (não é um status)."""

    def __str__(self):
        return f"Carrinho #{self.pk}"


class CarrinhoItem(ItemBase):
    carrinho = models.ForeignKey(
        Carrinho,
        on_delete=models.CASCADE,
        related_name="itens",
    )

    class Meta(ItemBase.Meta):
        pass

    def __str__(self):
        return f"{self.carrinho} - {self.modulo or self.arquivo or self.pacote}"


class CarrinhoItemDesconto(models.Model):
    carrinho_item = models.ForeignKey(
        CarrinhoItem,
        on_delete=models.CASCADE,
        related_name="descontos",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.carrinho_item} - desconto {self.valor}"


class CarrinhoItemAcrescimo(models.Model):
    carrinho_item = models.ForeignKey(
        CarrinhoItem,
        on_delete=models.CASCADE,
        related_name="acrescimos",
    )
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.carrinho_item} - acréscimo {self.valor}"


class CarrinhoDesconto(DescontoAplicadoBase):
    carrinho = models.ForeignKey(
        Carrinho,
        on_delete=models.CASCADE,
        related_name="descontos",
    )

    class Meta(DescontoAplicadoBase.Meta):
        pass

    def __str__(self):
        return f"{self.carrinho} - {self.cupom or self.promocao}"


class CarrinhoHistorico(HistoricoBase):
    carrinho = models.ForeignKey(
        Carrinho,
        on_delete=models.CASCADE,
        related_name="historico",
    )

    def __str__(self):
        return f"{self.carrinho} - {self.status_anterior} -> {self.status_novo}"
