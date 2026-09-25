from django.db import models


class ConfiguracaoSistema(models.Model):
    """
    Modelo representando as configurações do sistema. Este modelo pode ser utilizado para armazenar informações como nome do sistema, versão, e outras configurações relevantes.
    """

    nome_sistema = models.CharField(max_length=255)
    versao = models.CharField(max_length=50)
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.nome_sistema} - {self.versao}"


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


class ConfiguracaoVendas(ConfiguracaoSingleton):
    """Configurações do app de vendas, editáveis pelo admin.

    Attributes:
        cupom_reserva_checkout_minutos (int): Por quanto tempo um pedido
            recém-fechado reserva o uso do cupom enquanto o usuário não
            inicia o pagamento.
        cupom_reserva_pendente_horas (int): Por quanto tempo um pagamento
            PENDENTE (ex.: boleto/pix aguardando) continua reservando o uso
            do cupom.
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

    class Meta:
        verbose_name = "Configuração de vendas"
        verbose_name_plural = "Configurações de vendas"

    def __str__(self):
        return "Configurações de vendas"
