import os
import posixpath
import uuid

from django.contrib.postgres.lookups import Unaccent
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Case
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Value
from django.db.models import When
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from omiva.conteudos.storage import storage_midia_protegida
from omiva.core.models import ConfiguracaoVendas
from omiva.usuarios.models import Produtor
from omiva.usuarios.models import Usuario


def gerar_caminho_midia_protegida_arquivo(instance, filename):
    """Caminho, relativo ao storage de mídia protegida, de um Arquivo.

    O nome original não entra no caminho (vira uuid): assim não dá para
    adivinhar o arquivo de outro produto. O nome que o aluno vê no download
    vem de Arquivo.nome_download.
    """
    extensao = os.path.splitext(filename)[1].lower()
    return f"arquivos/{uuid.uuid4().hex}{extensao}"


def gerar_caminho_midia_protegida_video(instance, filename):
    """Caminho do .mp4 original de um Video, relativo à mídia protegida.

    Cada vídeo ganha um diretório próprio (uuid): o original fica ali e o
    HLS gerado a partir dele em <diretório>/hls/ (ver Video.diretorio_hls).
    """
    extensao = os.path.splitext(filename)[1].lower()
    return f"videos/{uuid.uuid4().hex}/original{extensao}"


class ProdutoQuerySet(models.QuerySet):
    def a_venda(self):
        """Só o que pode ser vendido (regra em Produto.a_venda)."""
        from omiva.financeiro.models import ContaRecebimento
        from omiva.financeiro.services import SITUACOES_QUE_VENDEM
        from omiva.pagamentos.gateways import provedor_padrao

        provedor = provedor_padrao()
        if not provedor:
            return self.none()
        conta = ContaRecebimento.objects.filter(
            usuario=OuterRef("produtor__usuario"),
            provedor=provedor,
            situacao__in=SITUACOES_QUE_VENDEM,
        )
        return self.filter(
            Exists(conta),
            publicado=True,
            suspenso=False,
            preco__gt=0,
            produtor__suspenso=False,
            produtor__usuario__is_active=True,
        )

    def buscar(self, termo, *, so_nome=False):
        """Filtra pelo `termo` no nome e na descrição (ou só no nome), sem
        diferenciar maiúsculas nem acentos, e ordena pela relevância: casar
        no nome vem antes de casar só na descrição; depois, ordem alfabética.

        Termo vazio não filtra. Não aplica `a_venda()`: quem expõe o
        resultado ao público encadeia as duas.
        """
        termo = termo.strip()
        consulta = self.annotate(ordem_nome=Lower(Unaccent("nome")))
        if not termo:
            return consulta.annotate(relevancia=Value(0)).order_by("ordem_nome", "pk")
        campos = ("nome",) if so_nome else ("nome", "descricao")
        filtro = Q()
        for campo in campos:
            filtro |= Q(**{f"{campo}__unaccent__icontains": termo})
        return (
            consulta.filter(filtro)
            .annotate(
                relevancia=Case(
                    When(nome__unaccent__icontains=termo, then=Value(0)),
                    default=Value(1),
                )
            )
            .order_by("relevancia", "ordem_nome", "pk")
        )


def _slug_unico(nome, *, excluir_pk=None):
    """Slug do nome, com sufixo numérico se já houver outro produto com ele
    (o nome do produto não é único)."""
    base = slugify(nome)[:100] or "produto"
    slug = base
    outros = Produto.objects.exclude(pk=excluir_pk) if excluir_pk else Produto.objects
    sufixo = 2
    while outros.filter(slug=slug).exists():
        slug = f"{base}-{sufixo}"
        sufixo += 1
    return slug


# Prazos de garantia que o produtor pode oferecer: o mínimo é o direito de
# arrependimento do CDC (art. 49) e o máximo, o teto decidido na #9.
GARANTIA_CHOICES = [(7, "7 dias"), (15, "15 dias"), (30, "30 dias")]
GARANTIA_PADRAO = 7

# Afiliação (#10): faixa da comissão e do prazo do cookie que o produtor
# escolhe por produto.
COMISSAO_AFILIADO_MIN = 1
COMISSAO_AFILIADO_MAX = 80
COMISSAO_AFILIADO_PADRAO = 50
COOKIE_AFILIADO_DIAS_MIN = 1
COOKIE_AFILIADO_DIAS_MAX = 180
COOKIE_AFILIADO_DIAS_PADRAO = 60


def validar_https(valor):
    """Página de vendas externa: só https, para o link de afiliado nunca
    mandar o visitante a uma página sem criptografia."""
    if not valor.lower().startswith("https://"):
        msg = "Use um endereço que comece com https://."
        raise ValidationError(msg)


class Produto(models.Model):
    """O que se vende: um curso (módulos e aulas) ou um e-book (arquivos),
    sempre de um produtor (#3).

    Attributes:
        produtor (Produtor): Dono do produto. Um produtor com produto não
            pode ser apagado (PROTECT)
        tipo (str): Curso ou e-book
        nome (str): Nome do produto. Não é único
        slug (str): Gerado do nome na criação, único e estável. A URL
            pública usa o id; o slug é para a vitrine (#13)
        publicado (bool): Rascunho ou publicado. A publicação vale na hora,
            sem aprovação
        em_alta (bool): Destaque da vitrine, só a staff altera
        suspenso (bool): Suspenso pela staff: sai da vitrine e não é mais
            vendido, mas quem já comprou mantém o acesso
        motivo_suspensao (str): Por que a staff suspendeu
        suspenso_em (datetime): Quando foi suspenso. Vazio se não está
        parcelas_sem_juros (int): Até quantas parcelas no cartão o comprador
            paga sem juros (1 = nenhuma). Os juros dessas parcelas saem da
            parte do produtor (financeiro.rateio)
        garantia_dias (int): Prazo de reembolso que o produtor oferece, em
            dias a partir da aprovação (7, 15 ou 30). O saldo de cada venda
            só é liberado depois dele
        afiliacao (str): Fechada, com aprovação ou aberta (#10). Fechar não
            desfaz as afiliações já aprovadas: só barra pedidos novos
        comissao_afiliado (int): Comissão do afiliado, em % (1 a 80) sobre
            o preço pago à vista menos a taxa da plataforma
            (financeiro.rateio). Congelada no pedido
        cookie_afiliado_dias (int): Por quantos dias depois do clique no
            link a venda é atribuída ao afiliado (1 a 180)
        url_pagina_vendas (str): Página de vendas fora do Omiva (https),
            para onde o link de afiliado leva. Vazio: a página do produto
    """

    class Tipo(models.TextChoices):
        CURSO = "curso", "Curso"
        EBOOK = "ebook", "E-book"

    class Afiliacao(models.TextChoices):
        FECHADA = "fechada", "Fechada"
        APROVACAO = "aprovacao", "Com aprovação"
        ABERTA = "aberta", "Aberta"

    produtor = models.ForeignKey(
        Produtor, on_delete=models.PROTECT, related_name="produtos"
    )
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    nome = models.CharField(max_length=100)
    slug = models.SlugField(max_length=110, unique=True, editable=False)
    descricao = models.TextField(verbose_name="Descrição")
    foto = models.ImageField(upload_to="produtos/fotos/", blank=True, null=True)
    preco = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Preço"
    )
    parcelas_sem_juros = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        verbose_name="Parcelas sem juros",
    )
    garantia_dias = models.PositiveSmallIntegerField(
        choices=GARANTIA_CHOICES,
        default=GARANTIA_PADRAO,
        verbose_name="Garantia",
        help_text=(
            "Prazo para o comprador pedir reembolso, contado da aprovação do "
            "pagamento. O valor de cada venda só é liberado para saque depois "
            "dele: uma garantia maior segura o dinheiro por mais tempo."
        ),
    )
    afiliacao = models.CharField(
        max_length=10,
        choices=Afiliacao.choices,
        default=Afiliacao.FECHADA,
        verbose_name="Afiliação",
        help_text=(
            "Aberta: qualquer pessoa com cadastro de recebimento se afilia na "
            "hora. Com aprovação: você aprova cada pedido. Fechada: ninguém "
            "novo se afilia, e os afiliados aprovados continuam."
        ),
    )
    comissao_afiliado = models.PositiveSmallIntegerField(
        default=COMISSAO_AFILIADO_PADRAO,
        validators=[
            MinValueValidator(COMISSAO_AFILIADO_MIN),
            MaxValueValidator(COMISSAO_AFILIADO_MAX),
        ],
        verbose_name="Comissão do afiliado (%)",
        help_text=(
            f"De {COMISSAO_AFILIADO_MIN}% a {COMISSAO_AFILIADO_MAX}% do valor "
            "pago à vista, depois da taxa da plataforma. Vale para os pedidos "
            "novos."
        ),
    )
    cookie_afiliado_dias = models.PositiveSmallIntegerField(
        default=COOKIE_AFILIADO_DIAS_PADRAO,
        validators=[
            MinValueValidator(COOKIE_AFILIADO_DIAS_MIN),
            MaxValueValidator(COOKIE_AFILIADO_DIAS_MAX),
        ],
        verbose_name="Prazo do cookie (dias)",
        help_text=(
            "Por quantos dias depois do clique no link a compra conta para o "
            "afiliado. Vale o último link clicado."
        ),
    )
    url_pagina_vendas = models.URLField(
        blank=True,
        validators=[validar_https],
        verbose_name="Página de vendas externa",
        help_text=(
            "Opcional. Se você tem uma página de vendas fora do Omiva, o link "
            "do afiliado leva para ela; o botão de compra dela deve apontar "
            "para o checkout do produto. Vazio: a página do produto no Omiva."
        ),
    )
    publicado = models.BooleanField(default=False)
    em_alta = models.BooleanField(default=False, verbose_name="Em alta")
    suspenso = models.BooleanField(default=False, editable=False)
    motivo_suspensao = models.TextField(
        blank=True, editable=False, verbose_name="Motivo da suspensão"
    )
    suspenso_em = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name="Suspenso em"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    objects = ProdutoQuerySet.as_manager()

    class Meta:
        verbose_name = "produto"
        verbose_name_plural = "produtos"
        permissions = [
            # Pelo painel da equipe (usuarios.suspensoes), com registro e e-mail.
            ("suspender_produto", "Pode suspender e reativar produto"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(preco__gte=0),
                name="conteudos_produto_preco_nao_negativo",
            ),
            models.CheckConstraint(
                condition=Q(suspenso=False, suspenso_em__isnull=True)
                | Q(suspenso=True, suspenso_em__isnull=False),
                name="conteudos_produto_suspenso_com_data",
            ),
            models.CheckConstraint(
                condition=Q(
                    comissao_afiliado__gte=COMISSAO_AFILIADO_MIN,
                    comissao_afiliado__lte=COMISSAO_AFILIADO_MAX,
                ),
                name="conteudos_produto_comissao_afiliado_na_faixa",
            ),
            models.CheckConstraint(
                condition=Q(
                    cookie_afiliado_dias__gte=COOKIE_AFILIADO_DIAS_MIN,
                    cookie_afiliado_dias__lte=COOKIE_AFILIADO_DIAS_MAX,
                ),
                name="conteudos_produto_cookie_afiliado_na_faixa",
            ),
        ]

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _slug_unico(self.nome, excluir_pk=self.pk)
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.pk:
            tipo_no_banco = (
                Produto.objects.filter(pk=self.pk)
                .values_list("tipo", flat=True)
                .first()
            )
            if tipo_no_banco and tipo_no_banco != self.tipo:
                raise ValidationError(
                    {"tipo": "O tipo do produto não muda depois de criado."}
                )

    @property
    def a_venda(self):
        """Regra única de "à venda": publicado, não suspenso, preço maior
        que zero, dono ativo e não suspenso como produtor (#11), com conta de recebimento (em verificação ou
        ativa) no gateway padrão escolhido no painel — sem gateway padrão,
        nada está à venda. Preço 0 nunca é vendido: um produto de graça
        ou ainda sem preço entraria num pedido e liberaria conteúdo pago
        junto com o resto dele. Vale na vitrine, no checkout e no
        pagamento; a versão em consulta é ProdutoQuerySet.a_venda()."""
        from omiva.financeiro.services import conta_que_vende
        from omiva.pagamentos.gateways import provedor_padrao

        if not (
            self.publicado
            and not self.suspenso
            and self.preco > 0
            and not self.produtor.suspenso
            and self.produtor.usuario.is_active
        ):
            return False
        provedor = provedor_padrao()
        return bool(provedor) and conta_que_vende(self.produtor.usuario_id, provedor)

    @property
    def eh_curso(self):
        return self.tipo == self.Tipo.CURSO

    def get_absolute_url(self):
        return reverse("produtos:detalhar", kwargs={"pk": self.pk})

    @property
    def tem_vendas(self):
        """Se alguém já comprou ou possui o produto. Um produto assim não é
        apagado: o acesso é vitalício (e o banco protege com PROTECT)."""
        return self.posses.exists() or self.pedido_itens.exists()

    def pendencias_para_publicar(self):
        """O que falta para o produto poder ser publicado, em frases para o
        produtor. Vazia quando pode publicar."""
        pendencias = []
        if self.produtor.suspenso:
            pendencias.append(
                "Suas vendas estão suspensas pela equipe: não dá para publicar "
                "enquanto a suspensão durar."
            )
        minimo = ConfiguracaoVendas.carregar().preco_minimo_produto
        if self.preco < minimo:
            valor = f"{minimo:.2f}".replace(".", ",")
            pendencias.append(f"Defina um preço de pelo menos R$ {valor}.")
        if not self.descricao.strip():
            pendencias.append("Escreva a descrição.")
        if not self.foto:
            pendencias.append("Envie a imagem de capa.")
        if self.eh_curso:
            if not Aula.objects.filter(modulo__produto=self).exists():
                pendencias.append("Cadastre ao menos uma aula.")
        elif not self.arquivos.exists():
            pendencias.append("Envie ao menos um arquivo.")
        return pendencias

    def publicar(self):
        """Publica na hora, sem aprovação, se não houver pendências."""
        pendencias = self.pendencias_para_publicar()
        if pendencias:
            raise ValidationError(pendencias)
        self.publicado = True
        self.save(update_fields=["publicado", "data_atualizacao"])

    def despublicar(self):
        """Volta a rascunho: sai da vitrine e da venda; quem comprou mantém
        o acesso."""
        self.publicado = False
        self.save(update_fields=["publicado", "data_atualizacao"])

    def suspender(self, motivo):
        """Suspende pela staff. Quem já comprou mantém o acesso. Só o estado;
        quem suspende é `usuarios.suspensoes`, que registra e avisa."""
        motivo = motivo.strip()
        if not motivo:
            msg = "Informe o motivo da suspensão."
            raise ValidationError(msg)
        self.suspenso = True
        self.motivo_suspensao = motivo
        self.suspenso_em = timezone.now()
        self.save(
            update_fields=[
                "suspenso",
                "motivo_suspensao",
                "suspenso_em",
                "data_atualizacao",
            ]
        )

    def reativar(self):
        self.suspenso = False
        self.motivo_suspensao = ""
        self.suspenso_em = None
        self.save(
            update_fields=[
                "suspenso",
                "motivo_suspensao",
                "suspenso_em",
                "data_atualizacao",
            ]
        )


class Modulo(models.Model):
    """Seção de um curso, que agrupa as aulas.

    Attributes:
        produto (Produto): Curso ao qual o módulo pertence
        nome (str): Nome do módulo
        ordem (int): Posição do módulo no curso (crescente)
    """

    produto = models.ForeignKey(
        Produto, on_delete=models.CASCADE, related_name="modulos"
    )
    nome = models.CharField(max_length=100)
    descricao = models.TextField(blank=True, verbose_name="Descrição")
    ordem = models.PositiveIntegerField(default=0)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "módulo"
        verbose_name_plural = "módulos"
        ordering = ["ordem", "pk"]

    def __str__(self):
        return self.nome

    def clean(self):
        super().clean()
        if self.produto_id and not self.produto.eh_curso:
            raise ValidationError({"produto": "Só um curso tem módulos."})


class Aula(models.Model):
    """Aula de um módulo.

    Pode trocar de módulo, mas só dentro do mesmo curso: o acesso é pelo
    produto (ProdutoUsuario), e mover a aula para outro curso a daria a quem
    não comprou.

    Attributes:
        modulo (Modulo): Módulo ao qual a aula pertence
        nome (str): Nome da aula
        descricao (str): Descrição da aula
        ordem (int): Posição da aula no módulo (crescente)
    """

    modulo = models.ForeignKey(
        Modulo, on_delete=models.CASCADE, related_name="aulas", verbose_name="Módulo"
    )
    nome = models.CharField(max_length=100)
    descricao = models.TextField(verbose_name="Descrição")
    ordem = models.PositiveIntegerField(default=0)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["modulo__ordem", "modulo_id", "ordem", "pk"]

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if not self._state.adding and (
            update_fields is None or "modulo" in update_fields
        ):
            self._impedir_troca_de_produto()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if not self._state.adding and self.modulo_id:
            self._impedir_troca_de_produto()

    def _impedir_troca_de_produto(self):
        produto_no_banco = (
            Aula.objects.filter(pk=self.pk)
            .values_list("modulo__produto_id", flat=True)
            .first()
        )
        if produto_no_banco is None:
            return
        produto_novo = (
            Modulo.objects.filter(pk=self.modulo_id)
            .values_list("produto_id", flat=True)
            .first()
        )
        if produto_novo != produto_no_banco:
            msg = "A aula só pode ir para outro módulo do mesmo curso."
            raise ValidationError({"modulo": msg})


class Arquivo(models.Model):
    """Arquivo de um produto: o conteúdo de um e-book, material de apoio
    do curso (sem aula) ou de uma aula.

    Attributes:
        produto (Produto): Produto ao qual o arquivo pertence
        aula (Aula): Aula do mesmo produto, se for material dela
        nome (str): Nome mostrado e usado no download
        arquivo_url (FileField): O arquivo, na mídia protegida
    """

    produto = models.ForeignKey(
        Produto, on_delete=models.CASCADE, related_name="arquivos"
    )
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="arquivos",
    )
    nome = models.CharField(max_length=100)
    arquivo_url = models.FileField(
        upload_to=gerar_caminho_midia_protegida_arquivo,
        storage=storage_midia_protegida,
        max_length=255,
        verbose_name="Arquivo",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nome", "pk"]

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        self._exigir_aula_do_produto()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.produto_id:
            self._exigir_aula_do_produto()

    def _exigir_aula_do_produto(self):
        if self.aula_id is None:
            return
        produto_da_aula = (
            Aula.objects.filter(pk=self.aula_id)
            .values_list("modulo__produto_id", flat=True)
            .first()
        )
        if produto_da_aula != self.produto_id:
            msg = "A aula precisa ser do mesmo produto do arquivo."
            raise ValidationError({"aula": msg})

    @property
    def extensao(self):
        """Extensão do arquivo enviado, sem o ponto e em maiúsculas (ex.: "PDF")."""
        return os.path.splitext(self.arquivo_url.name)[1].lstrip(".").upper()

    @property
    def tamanho(self):
        """Tamanho em bytes, ou None se o arquivo não estiver no storage."""
        try:
            return self.arquivo_url.size
        except OSError, ValueError:
            return None

    @property
    def nome_download(self):
        """Nome sugerido no download: o nome do Arquivo com a extensão real."""
        extensao = os.path.splitext(self.arquivo_url.name)[1]
        if extensao and not self.nome.lower().endswith(extensao.lower()):
            return f"{self.nome}{extensao}"
        return self.nome


class Video(models.Model):
    """Representa o vídeo de uma aula (no máximo um por aula)

    O .mp4 enviado (video_url) nunca é servido: na ingestão, a task
    gerar_hls_video gera uma playlist HLS em diretorio_hls, e o aluno só
    recebe a playlist e os segmentos pelas views de mídia protegida.

    Attributes:
        nome (str): Nome do vídeo
        video_url (FileField): Path do vídeo original
        status_hls (str): Situação da geração do HLS
        duracao_segundos (int): Duração lida pelo ffprobe na geração do HLS.
            Vazia se o ffprobe falhar; "Gerar o HLS de novo" no admin a
            preenche
    """

    class StatusHLS(models.TextChoices):
        PENDENTE = "PENDENTE", "Pendente"
        PROCESSANDO = "PROCESSANDO", "Processando"
        PRONTO = "PRONTO", "Pronto"
        ERRO = "ERRO", "Erro"

    aula = models.OneToOneField(
        Aula,
        on_delete=models.CASCADE,
        related_name="video",
    )
    nome = models.CharField(max_length=100)
    video_url = models.FileField(
        upload_to=gerar_caminho_midia_protegida_video,
        storage=storage_midia_protegida,
        max_length=255,
    )
    status_hls = models.CharField(
        max_length=11,
        choices=StatusHLS.choices,
        default=StatusHLS.PENDENTE,
        verbose_name="Status do HLS",
    )
    duracao_segundos = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Duração (segundos)"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    PLAYLIST_HLS = "index.m3u8"

    def __str__(self):
        return self.nome

    @property
    def diretorio_hls(self):
        """Diretório do HLS, relativo ao storage de mídia protegida."""
        return posixpath.join(posixpath.dirname(self.video_url.name), "hls")

    @property
    def hls_pronto(self):
        return self.status_hls == self.StatusHLS.PRONTO


class ProdutoUsuario(models.Model):
    """Posse de um produto: dá acesso a tudo dele (aulas, vídeos e
    arquivos), inclusive ao que o produtor acrescentar depois. Vitalícia;
    só um estorno ou chargeback a revoga (Pedido.revogar_acesso).

    Um produto com comprador não pode ser apagado (PROTECT).
    """

    usuario = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name="posses"
    )
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT, related_name="posses"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "posse de produto"
        verbose_name_plural = "posses de produtos"
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "produto"], name="conteudos_posse_unica"
            )
        ]

    def __str__(self):
        return f"{self.usuario} - {self.produto}"


class Progresso(models.Model):
    """Progresso de um usuário numa aula.

    Attributes:
        posicao_segundos (int): Último ponto do vídeo informado pelo player,
            de onde a aula é retomada. Pode voltar.
        posicao_maxima_segundos (int): Ponto mais avançado já atingido. Só
            cresce.
        percentual (int): posicao_maxima_segundos sobre a duração do vídeo,
            de 0 a 100. Só cresce. Zera, junto com as posições, quando o vídeo
            da aula é trocado ou removido.
        concluido (bool): Atingiu o limiar de ConfiguracaoConteudos, ou foi
            marcada à mão (aula sem vídeo). Nunca é desfeito.
    """

    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="progresso",
    )
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="progresso",
    )
    posicao_segundos = models.PositiveIntegerField(default=0)
    posicao_maxima_segundos = models.PositiveIntegerField(default=0)
    percentual = models.PositiveSmallIntegerField(default=0)
    concluido = models.BooleanField(default=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)
    data_conclusao = models.DateTimeField(blank=True, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "aula"], name="progresso_unico_por_usuario_aula"
            )
        ]

    def __str__(self):
        return f"""{self.usuario.nome_completo} - {self.aula.nome} - {
            "Concluído" if self.concluido else "Em andamento"
        }"""


class Envio(models.Model):
    """Upload em partes de um vídeo ou arquivo, ainda sem destino.

    O navegador cria o envio com o nome e o tamanho do arquivo e manda as
    partes em ordem (conteudos/envios.py). Completo, o envio é consumido
    pelo form da aula ou do arquivo, que move o conteúdo para o caminho
    definitivo e apaga o registro. Envio esquecido é apagado pela task
    `limpar_envios_abandonados`.

    Attributes:
        usuario (Usuario): Quem envia. Só ele manda partes e consome o envio
        finalidade (str): Vídeo de aula ou arquivo, que definem o limite de
            tamanho e as extensões aceitas
        nome_original (str): Nome do arquivo no computador de quem enviou
        tamanho (int): Tamanho total anunciado, em bytes
        recebido (int): Bytes já gravados. A próxima parte começa aqui
        caminho (str): Onde as partes são gravadas, relativo à mídia
            protegida
    """

    class Finalidade(models.TextChoices):
        VIDEO = "video", "Vídeo"
        ARQUIVO = "arquivo", "Arquivo"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name="envios"
    )
    finalidade = models.CharField(max_length=10, choices=Finalidade.choices)
    nome_original = models.CharField(max_length=255)
    tamanho = models.PositiveBigIntegerField()
    recebido = models.PositiveBigIntegerField(default=0)
    caminho = models.CharField(max_length=255, editable=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(recebido__lte=models.F("tamanho")),
                name="conteudos_envio_recebido_ate_o_tamanho",
            ),
        ]

    def __str__(self):
        return self.nome_original

    def save(self, *args, **kwargs):
        if not self.caminho:
            self.caminho = f"envios/{self.id.hex}.parte"
        super().save(*args, **kwargs)

    @property
    def completo(self):
        return self.recebido == self.tamanho

    @property
    def extensao(self):
        """Extensão do nome original, com o ponto e em minúsculas."""
        return os.path.splitext(self.nome_original)[1].lower()
