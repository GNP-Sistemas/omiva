import os

from django.db import models
from django.utils.text import slugify

from gnp_lms.usuarios.models import Usuario


def gerar_caminho_midia_protegida_arquivo(instance, filename):
    """Gera o caminho para salvar arquivos de mídia protegida.

    Args:
        instance: A instância do modelo que está salvando o arquivo.
        filename: O nome original do arquivo.

    Returns:
        str: O caminho completo para salvar o arquivo.
    """
    midia_protegida_root = os.environ.get("MIDIA_PROTEGIDA_ROOT")
    return f"{midia_protegida_root}/arquivos/{filename}"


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


def gerar_caminho_midia_protegida_video(instance, filename):
    """Gera o caminho para salvar vídeos de mídia protegida.

    Args:
        instance: A instância do modelo que está salvando o vídeo.
        filename: O nome original do vídeo.

    Returns:
        str: O caminho completo para salvar o vídeo.
    """
    midia_protegida_root = os.environ.get("MIDIA_PROTEGIDA_ROOT")
    return f"{midia_protegida_root}/videos/{filename}"


class Modulo(models.Model):
    """Representa um módulo de curso

    Attributes:
        nome_original (str): Nome original do módulo (para evitar perda de dados
                                                        caso o nome seja alterado)
        nome (str): Nome do módulo
        descricao (str): Descrição do módulo
        foto (ImageField): Foto do módulo
        data_criacao (datetime): Data de criação do módulo
        data_atualizacao (datetime): Data de atualização do módulo
    """

    nome_original = models.CharField(max_length=100, blank=True)
    nome = models.CharField(max_length=100, unique=True)
    em_alta = models.BooleanField(default=False)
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


class Arquivo(models.Model):
    """Representa um arquivo de arquivo de aula

    Attributes:
        nome (str): Nome do arquivo
        arquivo (FileField): Arquivo em si
        data_criacao (datetime): Data de criação do arquivo
        data_atualizacao (datetime): Data de atualização do arquivo
    """

    nome = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, unique=True)
    arquivo_url = models.FileField(
        upload_to=gerar_caminho_midia_protegida_arquivo, verbose_name="Arquivo"
    )
    preco = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, verbose_name="Preço"
    )
    disponivel_avulso = models.BooleanField(
        default=False, verbose_name="Disponível avulso"
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.nome)
        super().save(*args, **kwargs)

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


class Pacote(models.Model):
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

        super().save(*args, **kwargs)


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
    """Representa um vídeo de arquivo de aula

    Attributes:
        nome (str): Nome do vídeo
        video_url (FileField): Path do vídeo
        data_criacao (datetime): Data de criação do vídeo
        data_atualizacao (datetime): Data de atualização do vídeo
    """

    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="videos",
    )
    nome = models.CharField(max_length=100)
    video_url = models.FileField(upload_to=gerar_caminho_midia_protegida_video)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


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
    valido_ate = models.DateTimeField(blank=True, null=True)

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
    valido_ate = models.DateTimeField(blank=True, null=True)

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
    valido_ate = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"{self.usuario.nome} - {self.pacote.nome}"


class Progresso(models.Model):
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
    concluido = models.BooleanField(default=False)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)
    data_conclusao = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"""{self.usuario.nome} - {self.aula.nome} - {
            "Concluído" if self.concluido else "Em andamento"
        }"""
