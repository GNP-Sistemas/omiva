"""Afiliação (#10): quem divulga um produto de outro produtor e ganha uma
comissão sobre as vendas que o link dele trouxe.

A regra de quem pode se afiliar, do link, do cookie e da atribuição no
checkout fica em `afiliados.services`. A comissão entra no rateio da venda
(financeiro.rateio) e no livro-razão como a parte do papel AFILIADO.
"""

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.crypto import get_random_string

# Sem letras e números que se confundem (0/o, 1/l/i): o link é copiado e,
# às vezes, digitado.
_ALFABETO_CODIGO = "abcdefghjkmnpqrstuvwxyz23456789"
TAMANHO_CODIGO = 10


def gerar_codigo() -> str:
    return get_random_string(TAMANHO_CODIGO, _ALFABETO_CODIGO)


class Afiliacao(models.Model):
    """Um usuário afiliado a um produto, com o código do link
    `/a/<codigo>/`.

    Só a afiliação APROVADA atribui vendas. O produtor aprova ou recusa
    a pendente, revoga a aprovada e pode aprovar de novo uma recusada ou
    revogada. A venda já fechada no checkout continua do afiliado depois de
    uma revogação: o afiliado fica congelado no Pedido.

    Attributes:
        usuario (Usuario): O afiliado.
        produto (Produto): O produto divulgado.
        codigo (str): Código único do link.
        status (str): Pendente, aprovada, recusada ou revogada.
        decidida_em (datetime): Última aprovação, recusa ou revogação.
    """

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Aguardando aprovação"
        APROVADA = "aprovada", "Aprovada"
        RECUSADA = "recusada", "Recusada"
        REVOGADA = "revogada", "Revogada"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="afiliacoes",
    )
    produto = models.ForeignKey(
        "conteudos.Produto",
        on_delete=models.CASCADE,
        related_name="afiliacoes",
    )
    codigo = models.CharField(
        max_length=TAMANHO_CODIGO, unique=True, default=gerar_codigo, editable=False
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDENTE
    )
    decidida_em = models.DateTimeField(null=True, blank=True, editable=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "afiliação"
        verbose_name_plural = "afiliações"
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "produto"],
                name="afiliados_afiliacao_unica_por_produto",
            ),
        ]

    def __str__(self):
        return f"{self.usuario} em {self.produto}"

    def get_absolute_url(self):
        """O link de divulgação."""
        return reverse("afiliados_link:link", kwargs={"codigo": self.codigo})

    @property
    def url_divulgacao(self) -> str:
        """O link absoluto, para copiar e divulgar."""
        return settings.URL_BASE + self.get_absolute_url()

    @property
    def aprovada(self) -> bool:
        return self.status == self.Status.APROVADA


class Clique(models.Model):
    """Um clique no link de uma afiliação. Só a afiliação e a data: nada
    de IP ou navegador do visitante (LGPD). Os cliques acima do rate limit
    não são gravados."""

    afiliacao = models.ForeignKey(
        Afiliacao, on_delete=models.CASCADE, related_name="cliques"
    )
    data_criacao = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "clique"
        verbose_name_plural = "cliques"

    def __str__(self):
        return f"Clique em {self.afiliacao.codigo}"
