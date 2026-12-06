from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.core.validators import RegexValidator
from django.db import models


def _validar_extensoes(valor):
    if not extensoes_da_lista(valor):
        msg = "Informe ao menos uma extensão."
        raise ValidationError(msg)
    for extensao in extensoes_da_lista(valor):
        if not extensao.isalnum():
            msg = f"Extensão inválida: {extensao}. Use só letras e números."
            raise ValidationError(msg)


def extensoes_da_lista(valor):
    """Extensões de uma lista separada por vírgulas, sem ponto e em
    minúsculas (".MP4, mov" -> ["mp4", "mov"])."""
    return [
        parte.strip().lstrip(".").lower() for parte in valor.split(",") if parte.strip()
    ]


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
        default="Omiva",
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
        default="Módulos e arquivos para você evoluir na carreira.",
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
        default="contato@omiva.com.br",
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
        pedido_prazo_pagamento_horas (int): Por quanto tempo, a partir do
            checkout, um pedido pode ser pago com os preços gravados nele.
            Vencido sem pagamento, é cancelado automaticamente.
        preco_minimo_produto (Decimal): Menor preço que o produtor pode
            dar a um produto. Mudar o valor não tira da venda o que já está
            publicado.
        primeiro_acesso_validade_dias (int): Por quantos dias vale o link
            de "definir senha" que quem comprou sem conta recebe na
            aprovação do pagamento.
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
    pedido_prazo_pagamento_horas = models.PositiveIntegerField(
        default=24,
        validators=[MinValueValidator(1)],
        verbose_name="Prazo para pagar o pedido (horas)",
        help_text=(
            "Tempo, a partir do fechamento do pedido, em que ele pode ser pago "
            "com os preços e descontos daquele momento. Vencido sem pagamento, "
            "o pedido é cancelado automaticamente e o cliente precisa refazer a "
            "compra, com os preços atuais."
        ),
    )
    preco_minimo_produto = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("5.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name="Preço mínimo de um produto (R$)",
        help_text=(
            "Menor preço que o produtor pode cobrar. Abaixo disso, as taxas da "
            "plataforma e do gateway podem passar do valor da venda. Vale para "
            "os próximos cadastros e edições; o que já está publicado continua."
        ),
    )
    primeiro_acesso_validade_dias = models.PositiveSmallIntegerField(
        default=7,
        validators=[MinValueValidator(1)],
        verbose_name="Validade do link de primeiro acesso (dias)",
        help_text=(
            "Quem compra sem conta recebe, na aprovação do pagamento, um link para "
            'definir a senha. Vencido, a pessoa usa o "Esqueci minha senha".'
        ),
    )

    class Meta:
        verbose_name = "Configuração de vendas"
        verbose_name_plural = "Configurações de vendas"

    def __str__(self):
        return "Configurações de vendas"


def gateway_padrao_inicial():
    """Gateway padrão com que a configuração nasce: nenhum, em qualquer
    ambiente real (a equipe escolhe no painel). Só os testes começam com o
    GatewayFalso (PAGAMENTOS_GATEWAY_PADRAO_INICIAL em config/settings/test.py),
    para que todo teste tenha produtos à venda sem preparar o painel."""
    return getattr(settings, "PAGAMENTOS_GATEWAY_PADRAO_INICIAL", "")


class ConfiguracaoPagamentos(ConfiguracaoSingleton):
    """Gateway das vendas novas e regras de dinheiro, editáveis no painel.

    Os valores valem para as vendas seguintes: o rateio de cada pagamento
    guarda as taxas do momento em que foi criado.

    Attributes:
        gateway_padrao (str): Provedor das vendas novas (chave de
            `pagamentos.gateways.GATEWAYS`). Vazio: nada fica à venda.
            Validado pelo formulário da aba (só provedores disponíveis), não
            por choices, para que um adaptador novo não exija migration.
        taxa_percentual (Decimal): Parte percentual da taxa da plataforma,
            sobre o preço à vista.
        taxa_fixa (Decimal): Parte fixa da taxa da plataforma, por venda.
        juros_mensal (Decimal): Juros do parcelamento no cartão (% ao mês,
            Tabela Price), somados ao valor cobrado e todos da plataforma.
        valor_minimo_parcela (Decimal): Menor valor de uma parcela no
            cartão: o checkout não oferece parcelamentos abaixo dele.
        taxa_saque (Decimal): Taxa de transferência de cada saque, paga
            pelo recebedor: descontada do valor sacado.
        saque_minimo (Decimal): Menor valor de um saque; sempre acima da
            taxa, para o saque nunca virar só taxa.
    """

    gateway_padrao = models.CharField(
        max_length=20,
        blank=True,
        default=gateway_padrao_inicial,
        verbose_name="Gateway padrão",
        help_text=(
            "Provedor que recebe as vendas novas. Pagamentos já feitos em outro "
            "gateway continuam nele (estorno, conciliação e repasse). Só ficam à "
            "venda os produtos de quem tem conta de recebimento neste gateway."
        ),
    )
    taxa_percentual = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("9.90"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        verbose_name="Taxa da plataforma (%)",
        help_text=(
            "Percentual sobre o preço à vista de cada venda. As taxas do gateway "
            "saem de dentro da taxa da plataforma."
        ),
    )
    taxa_fixa = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("1.99"),
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Taxa fixa por venda (R$)",
        help_text="Somada à taxa percentual em cada venda.",
    )
    juros_mensal = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("2.99"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        verbose_name="Juros do parcelamento (% ao mês)",
        help_text=(
            "Tabela Price, somada ao valor cobrado no cartão parcelado e toda da "
            "plataforma. No parcelamento sem juros oferecido pelo produtor, sai da "
            "parte dele."
        ),
    )
    valor_minimo_parcela = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("5.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name="Valor mínimo da parcela (R$)",
        help_text=(
            "O checkout só oferece os parcelamentos no cartão em que cada parcela "
            "fica igual ou acima deste valor."
        ),
    )
    taxa_saque = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Taxa por saque (R$)",
        help_text=(
            "Cobrada pelo gateway em cada transferência para a conta bancária e "
            "paga pelo produtor: sai do valor sacado."
        ),
    )
    saque_minimo = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("10.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
        verbose_name="Saque mínimo (R$)",
        help_text="Menor valor que o produtor pode sacar. Precisa ser maior que a taxa.",
    )

    class Meta:
        verbose_name = "Configuração de pagamentos"
        verbose_name_plural = "Configurações de pagamentos"

    def __str__(self):
        return "Configurações de pagamentos"

    def clean(self):
        super().clean()
        if (
            self.saque_minimo is not None
            and self.taxa_saque is not None
            and self.saque_minimo <= self.taxa_saque
        ):
            raise ValidationError(
                {
                    "saque_minimo": "O saque mínimo precisa ser maior que a taxa por saque."
                }
            )


class ConfiguracaoConteudos(ConfiguracaoSingleton):
    """Configurações do app de conteúdos, editáveis pelo admin.

    Attributes:
        limiar_concluir_aula (int): Percentual do vídeo, a partir do qual a
            aula conta como concluída. Mudar o valor não desfaz conclusões já
            registradas.
        video_tamanho_maximo_mb (int): Maior vídeo que o produtor envia.
        video_extensoes (str): Extensões aceitas no vídeo, separadas por
            vírgula.
        arquivo_tamanho_maximo_mb (int): Maior arquivo que o produtor envia.
        arquivo_extensoes (str): Extensões aceitas nos arquivos.
        capa_tamanho_maximo_mb (int): Maior imagem de capa de um produto.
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
    video_tamanho_maximo_mb = models.PositiveIntegerField(
        default=4096,
        validators=[MinValueValidator(1)],
        verbose_name="Tamanho máximo do vídeo (MB)",
        help_text="Maior vídeo de aula que o produtor pode enviar (4096 MB = 4 GB).",
    )
    video_extensoes = models.CharField(
        max_length=255,
        default="mp4, mov, mkv, webm",
        validators=[_validar_extensoes],
        verbose_name="Extensões de vídeo aceitas",
        help_text="Separadas por vírgula. O vídeo é convertido para HLS depois do envio.",
    )
    arquivo_tamanho_maximo_mb = models.PositiveIntegerField(
        default=500,
        validators=[MinValueValidator(1)],
        verbose_name="Tamanho máximo do arquivo (MB)",
        help_text="Maior arquivo (e-book ou material de apoio) que o produtor pode enviar.",
    )
    arquivo_extensoes = models.CharField(
        max_length=255,
        default="pdf, epub, zip, mp3, docx, xlsx, pptx",
        validators=[_validar_extensoes],
        verbose_name="Extensões de arquivo aceitas",
        help_text="Separadas por vírgula.",
    )
    capa_tamanho_maximo_mb = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1)],
        verbose_name="Tamanho máximo da capa (MB)",
        help_text="Imagem de capa do produto, em JPG, PNG ou WebP.",
    )

    class Meta:
        verbose_name = "Configuração de conteúdos"
        verbose_name_plural = "Configurações de conteúdos"

    def __str__(self):
        return "Configurações de conteúdos"
