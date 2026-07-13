import os

from django.db import models


def gerar_caminho_midia_protegida(instance, filename):
    """Gera o caminho para salvar arquivos de mídia protegida.

    Args:
        instance: A instância do modelo que está salvando o arquivo.
        filename: O nome original do arquivo.

    Returns:
        str: O caminho completo para salvar o arquivo.
    """
    midia_protegida_root = os.environ.get("MIDIA_PROTEGIDA_ROOT")
    return f"{midia_protegida_root}/{filename}"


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
    descricao = models.TextField()
    foto = models.ImageField(upload_to="modulos/fotos/", blank=True, null=True)
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        if not self.nome_original:
            self.nome_original = self.nome
        super().save(*args, **kwargs)


class Aula(models.Model):
    """Representa uma aula dentro de um módulo

    Attributes:
        modulo (Modulo): Módulo ao qual a aula pertence
        nome (str): Nome da aula
        descricao (str): Descrição da aula
        video_url (FileField): Caminho do arquivo do vídeo da aula
        data_criacao (datetime): Data de criação da aula
        data_atualizacao (datetime): Data de atualização da aula
    """

    modulo = models.ForeignKey(Modulo, on_delete=models.CASCADE, related_name="aulas")
    nome = models.CharField(max_length=100)
    descricao = models.TextField()
    video_url = models.FileField(upload_to="aulas/videos/", blank=True, null=True)
    arquivos = models.ManyToManyField(
        "Arquivo",
        through="AulaArquivo",
        related_name="aulas",
    )
    videos = models.ManyToManyField(
        "Video",
        through="AulaVideo",
        related_name="aulas",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class Arquivo(models.Model):
    """Representa um arquivo de arquivo de aula

    Attributes:
        nome (str): Nome do arquivo
        arquivo (FileField): Arquivo em si
        data_criacao (datetime): Data de criação do arquivo
        data_atualizacao (datetime): Data de atualização do arquivo
    """

    nome = models.CharField(max_length=100)
    arquivo = models.FileField(upload_to="arquivos/")
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class AulaArquivo(models.Model):
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="arquivos",
        null=True,
        blank=True,
    )
    arquivo = models.ForeignKey(
        Arquivo,
        on_delete=models.CASCADE,
        related_name="aulas",
        null=True,
        blank=True,
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class Video(models.Model):
    """Representa um vídeo de arquivo de aula

    Attributes:
        nome (str): Nome do vídeo
        video_url (FileField): Path do vídeo
        data_criacao (datetime): Data de criação do vídeo
        data_atualizacao (datetime): Data de atualização do vídeo
    """

    nome = models.CharField(max_length=100)
    video_url = models.FileField(upload_to="aulas/videos/")
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome


class AulaVideo(models.Model):
    aula = models.ForeignKey(
        Aula,
        on_delete=models.CASCADE,
        related_name="videos",
    )
    video = models.ForeignKey(
        Video,
        on_delete=models.CASCADE,
        related_name="aulas",
    )
    data_criacao = models.DateTimeField(auto_now_add=True)
    data_atualizacao = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.aula.nome + " - " + self.video.nome


class ModuloUsuario(models.Model):
    usuario = models.ForeignKey(
        "usuarios.Usuario",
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
        "usuarios.Usuario",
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


class Progresso(models.Model):
    usuario = models.ForeignKey(
        "usuarios.Usuario",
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
