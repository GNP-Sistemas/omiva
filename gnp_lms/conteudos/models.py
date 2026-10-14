import os
import posixpath
import uuid

from django.contrib.postgres.lookups import Unaccent
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Case
from django.db.models import Q
from django.db.models import Value
from django.db.models import When
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils.text import slugify

from gnp_lms.conteudos.storage import storage_midia_protegida
from gnp_lms.usuarios.models import Usuario


def gerar_caminho_midia_protegida_arquivo(instance, filename):
    """Caminho, relativo ao storage de mídia protegida, de um Arquivo.

    O nome original não entra no caminho (vira uuid): assim não dá para
    adivinhar o arquivo de outro curso. O nome que o aluno vê no download
    vem de Arquivo.nome_download.
    """
    extensao = os.path.splitext(filename)[1].lower()
    return f"arquivos/{uuid.uuid4().hex}{extensao}"


def _menor_preco_promocional(preco, promocao_itens):
    """Retorna o menor preço entre `preco` e o resultado de aplicar cada
    promoção vigente em `promocao_itens` (queryset de PromocaoItem).
    """
    menor_preco = preco
    for item in promocao_itens:
        promocao = item.promocao
        if promocao.vigente:
            preco_com_desconto = promocao.calcular_preco(preco)
            if preco_com_desconto < menor_preco:
                menor_preco = preco_com_desconto
    return menor_preco


class ProdutoQuerySet(models.QuerySet):
    def a_venda(self):
        """Só o que pode entrar no carrinho (ver ProdutoAVendaMixin)."""
        return self.filter(**{self.model.CAMPO_A_VENDA: True}, preco__gt=0)

    def com_promocao(self):
        """Pré-carrega as promoções lidas por `preco_promocional`/`em_promocao`
        (sem isso, cada card faz uma consulta)."""
        return self.prefetch_related(
            f"vendas_promocaoitem_{self.model._meta.model_name}__promocao"
        )

    def buscar(self, termo, *, so_nome=False):
        """Filtra pelo `termo` em `CAMPOS_BUSCA` (ou só no nome), sem
        diferenciar maiúsculas nem acentos, e ordena pela relevância: casar
        no nome vem antes de casar só na descrição; depois, ordem alfabética.

        Termo vazio não filtra. Não aplica `a_venda()`: quem expõe o
        resultado ao público encadeia as duas (issue #246).
        """
        termo = termo.strip()
        consulta = self.annotate(ordem_nome=Lower(Unaccent("nome")))
        if not termo:
            return consulta.annotate(relevancia=Value(0)).order_by("ordem_nome", "pk")
        campos = ("nome",) if so_nome else self.model.CAMPOS_BUSCA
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


class ProdutoAVendaMixin:
    """Regra única de "à venda" de Modulo, Arquivo e Pacote: a flag de
    disponibilidade do produto (`CAMPO_A_VENDA`) ligada e preço maior que
    zero. Preço 0 nunca é vendido: um produto de graça ou ainda sem preço
    entraria no carrinho e liberaria conteúdo pago junto com o resto do
    pedido (issue #198). Vale no carrinho, no checkout e no pagamento.
    """

    CAMPO_A_VENDA = "ativo"
    CAMPOS_BUSCA = ("nome", "descricao")

    @property
    def a_venda(self):
        return getattr(self, self.CAMPO_A_VENDA) and self.preco > 0

    @property
    def tipo_produto(self):
        """Tipo do produto no catálogo público: "modulo", "arquivo" ou "pacote"."""
        return self._meta.model_name

    def get_absolute_url(self):
        """Página pública de detalhe do produto (issue #248)."""
        return reverse(
            f"conteudos:{self.tipo_produto}_detalhar", kwargs={"pk": self.pk}
        )


def gerar_caminho_midia_protegida_video(instance, filename):
    """Caminho do .mp4 original de um Video, relativo à mídia protegida.

    Cada vídeo ganha um diretório próprio (uuid): o original fica ali e o
    HLS gerado a partir dele em <diretório>/hls/ (ver Video.diretorio_hls).
    """
    extensao = os.path.splitext(filename)[1].lower()
    return f"videos/{uuid.uuid4().hex}/original{extensao}"


class Modulo(ProdutoAVendaMixin, models.Model):
    """Representa um módulo de curso

    Attributes:
        nome_original (str): Nome original do módulo (para evitar perda de dados
                                                        caso o nome seja alterado)
        nome (str): Nome do módulo
        descricao (str): Descrição do módulo
        foto (ImageField): Foto do módulo
        ativo (bool): Se o módulo está publicado e à venda. Inativo, some da
            vitrine e só staff e quem já o possui veem a página dele
        data_criacao (datetime): Data de criação do módulo
        data_atualizacao (datetime): Data de atualização do módulo
    """

    nome_original = models.CharField(max_length=100, blank=True)
    nome = models.CharField(max_length=100, unique=True)
    em_alta = models.BooleanField(default=False)
    ativo = models.BooleanField(default=True)
    slug = models.SlugField(max_length=100, unique=True)
    descricao = models.TextField(verbose_name="Descrição")
    foto = models.ImageField(upload_to="modulos/fotos/", blank=True, null=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)
    usuarios = models.ManyToManyField(
        Usuario,
        through="ModuloUsuario",
        through_fields=("modulo", "usuario"),
        related_name="modulos",
        blank=True,
    )
    preco = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Preço"
    )
    arquivos = models.ManyToManyField(
        "Arquivo",
        through="ModuloArquivo",
        through_fields=("modulo", "arquivo"),
        related_name="modulos",
        blank=True,
    )

    objects = ProdutoQuerySet.as_manager()

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.nome_original:
            self.nome_original = self.nome
        if not self.slug:
            self.slug = slugify(self.nome)
        super().save(*args, **kwargs)

    @property
    def preco_promocional(self):
        return _menor_preco_promocional(
            self.preco, self.vendas_promocaoitem_modulo.all()
        )

    @property
    def em_promocao(self):
        return self.preco_promocional < self.preco


class Arquivo(ProdutoAVendaMixin, models.Model):
    """Representa um arquivo de arquivo de aula

    Attributes:
        nome (str): Nome do arquivo
        descricao (str): Descrição mostrada na página do arquivo (opcional)
        arquivo (FileField): Arquivo em si
        data_criacao (datetime): Data de criação do arquivo
        data_atualizacao (datetime): Data de atualização do arquivo
    """

    nome = models.CharField(max_length=100)
    descricao = models.TextField(blank=True, verbose_name="Descrição")
    slug = models.SlugField(max_length=100, unique=True)
    arquivo_url = models.FileField(
        upload_to=gerar_caminho_midia_protegida_arquivo,
        storage=storage_midia_protegida,
        max_length=255,
        verbose_name="Arquivo",
    )
    preco = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Preço"
    )
    disponivel_avulso = models.BooleanField(
        default=False, verbose_name="Disponível avulso"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    objects = ProdutoQuerySet.as_manager()

    CAMPO_A_VENDA = "disponivel_avulso"

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.nome)
        super().save(*args, **kwargs)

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

    @property
    def preco_promocional(self):
        return _menor_preco_promocional(
            self.preco, self.vendas_promocaoitem_arquivo.all()
        )

    @property
    def em_promocao(self):
        return self.preco_promocional < self.preco


class ModuloArquivo(models.Model):
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.CASCADE,
        related_name="modulo_arquivos",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.CASCADE,
        related_name="modulo_arquivos",
        null=True,
        blank=True,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("modulo", "arquivo")

    def __str__(self):
        return f"{self.modulo} - {self.arquivo}"


class Pacote(ProdutoAVendaMixin, models.Model):
    """Representa um pacote/mix de módulos e arquivos vendidos em conjunto

    Attributes:
        nome (str): Nome do pacote
        descricao (str): Descrição do pacote
        foto (ImageField): Foto do pacote
        preco (Decimal): Preço do pacote (independente da soma dos itens)
        ativo (bool): Se o pacote está disponível para venda
        modulos (Modulo): Módulos incluídos no pacote
        arquivos (Arquivo): Arquivos incluídos no pacote
        data_criacao (datetime): Data de criação do pacote
        data_atualizacao (datetime): Data de atualização do pacote
    """

    nome = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    descricao = models.TextField()
    foto = models.ImageField(upload_to="pacotes/fotos/", blank=True, null=True)
    preco = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    ativo = models.BooleanField(default=True)
    modulos = models.ManyToManyField(
        Modulo,
        through="PacoteModulo",
        through_fields=("pacote", "modulo"),
        related_name="pacotes",
        blank=True,
    )
    arquivos = models.ManyToManyField(
        Arquivo,
        through="PacoteArquivo",
        through_fields=("pacote", "arquivo"),
        related_name="pacotes",
        blank=True,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    objects = ProdutoQuerySet.as_manager()

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.nome)
        super().save(*args, **kwargs)

    @property
    def preco_promocional(self):
        return _menor_preco_promocional(
            self.preco, self.vendas_promocaoitem_pacote.all()
        )

    @property
    def em_promocao(self):
        return self.preco_promocional < self.preco


class PacoteModulo(models.Model):
    pacote = models.ForeignKey(
        Pacote,
        on_delete=models.CASCADE,
        related_name="pacote_modulos",
    )
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.CASCADE,
        related_name="pacote_modulos",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("pacote", "modulo")

    def __str__(self):
        return f"{self.pacote} - {self.modulo}"


class PacoteArquivo(models.Model):
    pacote = models.ForeignKey(
        Pacote,
        on_delete=models.CASCADE,
        related_name="pacote_arquivos",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.CASCADE,
        related_name="pacote_arquivos",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("pacote", "arquivo")

    def __str__(self):
        return f"{self.pacote} - {self.arquivo}"


class Aula(models.Model):
    """Representa uma aula dentro de um módulo

    Attributes:
        modulo (Modulo): Módulo ao qual a aula pertence
        nome (str): Nome da aula
        descricao (str): Descrição da aula
        video (FileField): Caminho do arquivo do vídeo da aula
        data_criacao (datetime): Data de criação da aula
        data_atualizacao (datetime): Data de atualização da aula
    """

    modulo = models.ForeignKey(
        Modulo, on_delete=models.CASCADE, related_name="aulas", verbose_name="Módulo"
    )
    nome = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, unique=True)
    descricao = models.TextField(verbose_name="Descrição")
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)
    arquivos = models.ManyToManyField(
        Arquivo,
        through="AulaArquivo",
        through_fields=("aula", "arquivo"),
        related_name="aulas",
        blank=True,
    )

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.nome)

        update_fields = kwargs.get("update_fields")
        if not self._state.adding and (
            update_fields is None or "modulo" in update_fields
        ):
            self._impedir_troca_de_modulo()

        super().save(*args, **kwargs)

    def _impedir_troca_de_modulo(self):
        """O acesso a uma aula (AulaUsuario) é concedido e revogado pelo
        módulo dela; trocá-lo deixaria os compradores do módulo antigo com
        acesso e os do novo sem (issue #202). Para mover uma aula, ela deve
        ser criada de novo no outro módulo."""
        modulo_id_no_banco = (
            Aula.objects.filter(pk=self.pk).values_list("modulo_id", flat=True).first()
        )
        if modulo_id_no_banco is not None and modulo_id_no_banco != self.modulo_id:
            msg = "O módulo de uma aula não pode ser trocado depois de criada."
            raise ValidationError({"modulo": msg})


class AulaArquivo(models.Model):
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="aula_arquivos",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.CASCADE,
        related_name="aula_arquivos",
        null=True,
        blank=True,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("aula", "arquivo")

    def __str__(self):
        return f"{self.aula} - {self.arquivo}"


class AulaUsuario(models.Model):
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="aulas_usuarios",
    )
    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="aulas_usuarios",
        null=True,
        blank=True,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("aula", "usuario")

    def __str__(self):
        return f"{self.aula} - {self.usuario}"


class Video(models.Model):
    """Representa o vídeo de uma aula (no máximo um por aula, issue #234)

    O .mp4 enviado (video_url) nunca é servido: na ingestão, a task
    gerar_hls_video gera uma playlist HLS em diretorio_hls, e o aluno só
    recebe a playlist e os segmentos pelas views de mídia protegida.

    Attributes:
        nome (str): Nome do vídeo
        video_url (FileField): Path do vídeo original
        status_hls (str): Situação da geração do HLS
        duracao_segundos (int): Duração lida pelo ffprobe na geração do HLS.
            Vazia em vídeos processados antes dela existir ou se o ffprobe
            falhar; "Gerar o HLS de novo" no admin a preenche
        data_criacao (datetime): Data de criação do vídeo
        data_atualizacao (datetime): Data de atualização do vídeo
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


class ModuloUsuario(models.Model):
    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="modulos_liberados",
    )
    modulo = models.ForeignKey(
        Modulo,
        on_delete=models.CASCADE,
        related_name="usuarios_liberados",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.modulo.nome}"


class ArquivoUsuario(models.Model):
    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="materiais_liberados",
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.CASCADE,
        related_name="usuarios_liberados",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.arquivo.nome}"


class PacoteUsuario(models.Model):
    """Registra a compra de um pacote por um usuário.

    Não é consultada para controle de acesso: ao comprar um pacote, o acesso
    real aos módulos e arquivos incluídos é concedido criando os registros
    correspondentes em ModuloUsuario e ArquivoUsuario. Este modelo serve
    apenas como histórico/comprovante da compra do pacote em si.
    """

    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name="pacotes_comprados",
    )
    pacote = models.ForeignKey(
        Pacote,
        on_delete=models.CASCADE,
        related_name="usuarios_compradores",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.pacote.nome}"


class Progresso(models.Model):
    """Progresso de um usuário numa aula (issue #223).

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
        return f"""{self.usuario.nome} - {self.aula.nome} - {
            "Concluído" if self.concluido else "Em andamento"
        }"""
