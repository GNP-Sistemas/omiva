from decimal import Decimal

from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.core.validators import RegexValidator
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
        cor_primaria (str): Cor da marca (#RRGGBB), base da variável CSS
            `--brand-color`; as variantes clara e escura derivam dela.
        login_titulo (str): Frase de destaque no painel colorido das telas de
            entrada (login, verificação em duas etapas).
        login_subtitulo (str): Texto abaixo de `login_titulo`.
        home_titulo (str): Título do hero da página inicial.
        home_subtitulo (str): Texto abaixo de `home_titulo`.
        rodape_descricao (str): Descrição sob o nome do sistema no rodapé.
        email_contato (str): E-mail da coluna "Contato" do rodapé.
        rodape_direitos (str): Texto da linha de copyright do rodapé.
    """

    nome_sistema = models.CharField(
        max_length=255,
        default="MJ Cursos",
        verbose_name="Nome do sistema",
        help_text="Exibido no título das páginas e na barra de navegação.",
    )
    # Vai direto para um <style> em base.html: o formato estrito é o que
    # impede injeção de CSS/HTML.
    cor_primaria = models.CharField(
        max_length=7,
        default="#4c1d95",
        validators=[
            RegexValidator(
                r"\A#[0-9a-fA-F]{6}\Z",
                "Informe uma cor no formato #RRGGBB.",
            )
        ],
        verbose_name="Cor principal",
        help_text=(
            "Usada na barra de navegação, nos botões e nos destaques. O texto "
            "sobre ela é branco, então escolha uma cor escura o bastante."
        ),
    )
    login_titulo = models.CharField(
        max_length=255,
        default="Conhecimento prático para você se destacar na carreira.",
        verbose_name="Título da tela de login",
        help_text="Frase de destaque no painel colorido das telas de entrada.",
    )
    login_subtitulo = models.TextField(
        default=(
            "Aulas em vídeo, materiais de apoio e acompanhamento do seu "
            "progresso, tudo em um só lugar."
        ),
        verbose_name="Subtítulo da tela de login",
    )
    home_titulo = models.CharField(
        max_length=255,
        default="Aprenda no seu ritmo, com quem entende do assunto",
        verbose_name="Título da página inicial",
    )
    home_subtitulo = models.CharField(
        max_length=255,
        default="Módulos, arquivos e kits para você evoluir na carreira.",
        verbose_name="Subtítulo da página inicial",
    )
    rodape_descricao = models.TextField(
        default=(
            "Cursos online com aulas em vídeo, materiais de apoio e "
            "acompanhamento do seu progresso."
        ),
        verbose_name="Descrição no rodapé",
    )
    email_contato = models.EmailField(
        default="contato@mjcursos.com.br",
        verbose_name="E-mail de contato",
        help_text="Exibido na coluna Contato do rodapé.",
    )
    rodape_direitos = models.CharField(
        max_length=255,
        default="Todos os direitos reservados.",
        verbose_name="Texto de direitos no rodapé",
        help_text="Exibido depois de “© ano nome do sistema.”",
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


class ConfiguracaoConteudos(ConfiguracaoSingleton):
    """Configurações do app de conteúdos, editáveis pelo admin.

    Attributes:
        limiar_concluir_aula (int): Percentual do vídeo, a partir do qual a
            aula conta como concluída. Mudar o valor não desfaz conclusões já
            registradas.
    """

    limiar_concluir_aula = models.PositiveSmallIntegerField(
        default=90,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        verbose_name="Limiar para concluir a aula (%)",
        help_text=(
            "Percentual do vídeo que o aluno precisa atingir para a aula contar "
            "como concluída. Vale daqui em diante: aulas já concluídas "
            "continuam concluídas."
        ),
    )

    class Meta:
        verbose_name = "Configuração de conteúdos"
        verbose_name_plural = "Configurações de conteúdos"

    def __str__(self):
        return "Configurações de conteúdos"
