from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from decimal import ROUND_HALF_UP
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
from gnp_lms.core.models import ConfiguracaoVendas
from gnp_lms.usuarios.models import Usuario

TIPO_DESCONTO_CHOICES = [
    ("percentual", "Percentual"),
    ("fixo", "Fixo"),
]

_CENTAVOS = Decimal("0.01")


def quantizar_valor(valor):
    """Arredonda para duas casas (ROUND_HALF_UP), como um valor monetário."""
    return Decimal(valor).quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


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

    @property
    def preco_final(self):
        """Preço do item depois dos seus descontos e acréscimos."""
        descontos = sum((d.valor for d in self.descontos.all()), Decimal("0.00"))
        acrescimos = sum((a.valor for a in self.acrescimos.all()), Decimal("0.00"))
        return max(self.preco - descontos + acrescimos, Decimal("0.00"))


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
        constraints = [
            models.CheckConstraint(
                condition=Q(preco__gte=0),
                name="%(app_label)s_%(class)s_preco_nao_negativo",
            ),
        ]

    def recalcular_preco(self):
        """Recalcula e persiste `preco` a partir dos itens/descontos/acréscimos
        atuais. O resultado nunca fica negativo: descontos que passem do
        subtotal são limitados a zerar o valor (e um valor zero é barrado no
        checkout por ConfiguracaoVendas.valor_minimo_pedido)."""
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
        desconto_pedido = sum(
            (desconto.valor for desconto in self.descontos.all()), Decimal("0.00")
        )
        preco = subtotal - desconto_itens + acrescimo_itens - desconto_pedido
        self.preco = max(preco, Decimal("0.00"))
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
        return _vigente(self)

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
        from gnp_lms.pagamentos.models import Pagamento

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
        carrinho/pedido), já quantizado em centavos e limitado a `base`:
        um cupom fixo maior que o subtotal zera o valor, nunca o deixa
        negativo."""
        base = Decimal(base)
        if self.tipo == "percentual":
            desconto = quantizar_valor(base * self.valor / Decimal("100"))
        else:
            desconto = self.valor
        return max(min(desconto, base), Decimal("0.00"))


def _vigente(obj):
    """Regra de vigência compartilhada por Cupom e Promocao: ativo e dentro
    do período (datas nulas não limitam)."""
    if not obj.ativo:
        return False
    agora = timezone.now()
    if obj.data_inicio and obj.data_inicio > agora:
        return False
    if obj.data_fim and obj.data_fim < agora:
        return False
    return True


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
    data_inicio = models.DateTimeField(
        blank=True, null=True, verbose_name="Data início"
    )
    data_fim = models.DateTimeField(blank=True, null=True)
    ativo = models.BooleanField(default=True)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nome

    @property
    def vigente(self):
        return _vigente(self)

    def calcular_preco(self, preco):
        """Aplica o desconto da promoção sobre `preco` (sem checar vigência).
        Já quantizado em centavos (ROUND_HALF_UP): é o valor exibido na
        vitrine e o que o carrinho precisa cobrar, então o arredondamento
        acontece uma única vez, aqui."""
        return max(
            quantizar_valor(Decimal(preco) - self.calcular_desconto(preco)),
            Decimal("0.00"),
        )

    def calcular_desconto(self, preco):
        """Valor de desconto desta promoção sobre `preco`, quantizado em
        centavos e limitado a `preco` (nunca negativa o item)."""
        preco = Decimal(preco)
        if self.tipo == "percentual":
            desconto = quantizar_valor(preco * self.valor / Decimal("100"))
        else:
            desconto = self.valor
        return max(min(desconto, preco), Decimal("0.00"))

    @classmethod
    def vigente_para(cls, produto):
        """A promoção vigente que dá o menor preço para `produto` (Modulo,
        Arquivo ou Pacote), ou None se não houver nenhuma. É a mesma regra
        de `preco_promocional` em conteudos.models — o carrinho precisa
        cobrar exatamente o preço que a vitrine mostra."""
        campo = _campo_do_produto(produto)
        melhor = None
        menor_preco = Decimal(produto.preco)
        itens = PromocaoItem.objects.filter(**{campo: produto}).select_related(
            "promocao"
        )
        for item in itens:
            promocao = item.promocao
            if not promocao.vigente:
                continue
            preco = promocao.calcular_preco(produto.preco)
            if preco < menor_preco:
                menor_preco, melhor = preco, promocao
        return melhor


def _campo_do_produto(produto):
    """Nome do campo de ProdutoRefBase que referencia `produto`."""
    for campo, modelo in (("modulo", Modulo), ("arquivo", Arquivo), ("pacote", Pacote)):
        if isinstance(produto, modelo):
            return campo
    msg = f"Produto não vendável: {produto!r}."
    raise TypeError(msg)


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
        cancelado_em (datetime): Quando o pedido foi cancelado por vencer o
            prazo de pagamento sem ser pago (ver
            pagamentos.services.cancelar_pedidos_vencidos). Nulo enquanto
            não cancelado.
    """

    carrinho = models.ForeignKey(
        "Carrinho",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos",
    )
    cancelado_em = models.DateTimeField(null=True, blank=True, editable=False)

    def __str__(self):
        return f"Pedido #{self.pk}"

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

        Um item de pacote não dá acesso via PacoteUsuario (que é apenas o
        comprovante da compra do pacote); concede-se acesso a cada módulo/
        arquivo incluído no pacote individualmente, conforme documentado em
        PacoteUsuario.
        """
        if self.usuario_id is None:
            return

        for item in self.itens.all():
            if item.modulo_id:
                ModuloUsuario.objects.get_or_create(
                    usuario=self.usuario, modulo=item.modulo
                )
                self._conceder_acesso_aulas(item.modulo)
            elif item.arquivo_id:
                ArquivoUsuario.objects.get_or_create(
                    usuario=self.usuario, arquivo=item.arquivo
                )
            elif item.pacote_id:
                PacoteUsuario.objects.get_or_create(
                    usuario=self.usuario, pacote=item.pacote
                )
                for modulo in item.pacote.modulos.all():
                    ModuloUsuario.objects.get_or_create(
                        usuario=self.usuario, modulo=modulo
                    )
                    self._conceder_acesso_aulas(modulo)
                for arquivo in item.pacote.arquivos.all():
                    ArquivoUsuario.objects.get_or_create(
                        usuario=self.usuario, arquivo=arquivo
                    )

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

        filtro_produto = (
            Q(modulo=modulo) | Q(pacote__modulos=modulo)
            if modulo
            else Q(arquivo=arquivo) | Q(pacote__arquivos=arquivo)
        )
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


class ItemDescontoBase(models.Model):
    """Desconto aplicado a um item específico (hoje, sempre por promoção).

    Attributes:
        promocao (Promocao): Promoção que originou o desconto, para
            rastreabilidade e para revalidar a vigência no checkout. Nulo
            em descontos lançados manualmente pelo admin.
        valor (Decimal): Valor de desconto efetivamente aplicado (snapshot)
    """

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


class PedidoItemDesconto(ItemDescontoBase):
    pedido_item = models.ForeignKey(
        PedidoItem,
        on_delete=models.CASCADE,
        related_name="descontos",
    )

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
        constraints = [
            *DescontoAplicadoBase.Meta.constraints,
            # Um mesmo cupom não pode ser contado duas vezes no mesmo pedido
            # (ver CarrinhoDesconto).
            models.UniqueConstraint(
                fields=["pedido", "cupom"],
                condition=Q(cupom__isnull=False),
                name="vendas_pedidodesconto_cupom_unico_por_pedido",
            ),
        ]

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

    def reprecificar(self):
        """Traz o carrinho para os valores de agora. `CarrinhoItem.preco` e
        os descontos são snapshots de quando o item/cupom entrou no
        carrinho; entre isso e o checkout o preço do produto pode ter
        mudado, a promoção pode ter expirado (ou outra melhor passado a
        valer) e o valor do cupom percentual fica calculado sobre uma base
        antiga.

        Política de preço: o cliente paga o preço atual do produto, sem
        janela de garantia do preço antigo. Quem chama decide o que fazer
        com a mudança (o checkout devolve ao carrinho se o total mudou).

        - o item cujo produto não está mais à venda (ver
          ProdutoAVendaMixin) é removido do carrinho;
        - `item.preco` passa a ser `produto.preco`;
        - os descontos de item por promoção são refeitos com a promoção
          vigente do produto (mesma regra da vitrine), só onde mudou;
          descontos de item lançados à mão pelo admin (sem promoção) são
          mantidos;
        - o valor de cada cupom é recalculado sobre o novo valor restante.

        Não revalida vigência/uso do cupom: isso exige o lock do checkout
        (PedidoCheckoutView._revalidar_cupons). Persiste tudo e devolve uma
        Reprecificacao descrevendo o que mudou.
        """
        resultado = Reprecificacao(preco_anterior=self.preco)
        itens = self.itens.select_related("modulo", "arquivo", "pacote")
        for item in itens:
            produto = item.produto
            if not produto.a_venda:
                resultado.itens_removidos.append(produto)
                item.delete()
                continue
            if item.preco != produto.preco:
                resultado.precos_alterados.append((produto, item.preco, produto.preco))
                item.preco = produto.preco
                item.save(update_fields=["preco", "data_atualizacao"])

            descontos_promocao = item.descontos.filter(promocao__isnull=False)
            atuais = [(d.promocao, d.valor) for d in descontos_promocao]
            promocao = Promocao.vigente_para(produto)
            esperados = (
                [(promocao, promocao.calcular_desconto(item.preco))] if promocao else []
            )
            if atuais == esperados:
                continue
            descontos_promocao.delete()
            if promocao:
                CarrinhoItemDesconto.objects.create(
                    carrinho_item=item, promocao=promocao, valor=esperados[0][1]
                )
            promocoes_antes = {p for p, _ in atuais}
            promocoes_depois = {p for p, _ in esperados}
            resultado.promocoes_removidas.extend(promocoes_antes - promocoes_depois)
            resultado.promocoes_aplicadas.extend(promocoes_depois - promocoes_antes)

        descontos_cupom = list(self.descontos.filter(cupom__isnull=False))
        if descontos_cupom:
            # Zera os cupons para achar a base (valor restante depois dos
            # descontos de item), igual a CarrinhoCupomAplicarView.
            self.descontos.filter(cupom__isnull=False).update(valor=Decimal("0.00"))
            self.recalcular_preco()
            for desconto in descontos_cupom:
                desconto.valor = desconto.cupom.calcular_desconto(self.preco)
                desconto.save(update_fields=["valor"])

        self.recalcular_preco()
        resultado.preco_novo = self.preco
        return resultado


@dataclass
class Reprecificacao:
    """O que `Carrinho.reprecificar` mudou.

    Attributes:
        preco_anterior (Decimal): Total do carrinho antes
        preco_novo (Decimal): Total do carrinho depois
        precos_alterados (list): (produto, preço antigo, preço novo) de cada
            item cujo produto mudou de preço
        promocoes_removidas (list): Promoções que deixaram de valer para
            algum item (expiraram ou foram superadas por outra)
        promocoes_aplicadas (list): Promoções que passaram a valer para
            algum item
        itens_removidos (list): Produtos que deixaram de estar à venda e
            cujos itens saíram do carrinho
    """

    preco_anterior: Decimal
    preco_novo: Decimal | None = None
    precos_alterados: list = field(default_factory=list)
    promocoes_removidas: list = field(default_factory=list)
    promocoes_aplicadas: list = field(default_factory=list)
    itens_removidos: list = field(default_factory=list)

    @property
    def total_mudou(self):
        return self.preco_novo != self.preco_anterior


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

    def aplicar_promocao_vigente(self):
        """Registra como CarrinhoItemDesconto a promoção vigente do produto
        (a que dá o menor preço), se houver. É o que faz o carrinho cobrar
        o `preco_promocional` exibido na vitrine em vez do preço cheio."""
        promocao = Promocao.vigente_para(self.produto)
        if promocao is None:
            return None
        return CarrinhoItemDesconto.objects.create(
            carrinho_item=self,
            promocao=promocao,
            valor=promocao.calcular_desconto(self.preco),
        )


class CarrinhoItemDesconto(ItemDescontoBase):
    carrinho_item = models.ForeignKey(
        CarrinhoItem,
        on_delete=models.CASCADE,
        related_name="descontos",
    )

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
        constraints = [
            *DescontoAplicadoBase.Meta.constraints,
            # Aplicar o mesmo cupom N vezes no mesmo carrinho empilharia o
            # desconto (3x PROMO40 = 120%). A view também barra isso, mas a
            # constraint garante no banco.
            models.UniqueConstraint(
                fields=["carrinho", "cupom"],
                condition=Q(cupom__isnull=False),
                name="vendas_carrinhodesconto_cupom_unico_por_carrinho",
            ),
        ]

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
