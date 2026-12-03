"""Storage da mídia protegida (vídeos e arquivos pagos).

O resto do código usa só a API de storage do Django (open, exists, delete,
size). Este é o único módulo que sabe que a mídia fica em disco local:
o caminho absoluto que o ffmpeg lê e escreve, a remoção do diretório de um
vídeo e a entrega pelo nginx (X-Accel-Redirect). Trocar o disco por um
storage de objetos (S3/R2) muda este módulo, não as views.
"""

import os
import posixpath
import shutil
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.files.storage import storages
from django.db import transaction
from django.http import FileResponse
from django.http import HttpResponse
from django.utils.functional import cached_property


class MidiaProtegidaStorage(FileSystemStorage):
    """Storage dos vídeos e arquivos pagos, fora do volume servido em /midia/.

    A raiz vem de settings.MIDIA_PROTEGIDA_ROOT, lida na hora (e não fixada
    em OPTIONS["location"]), para que override_settings nos testes também
    valha para os FileFields — que guardam a instância do storage desde o
    carregamento dos models.

    Mídia protegida não tem URL pública: o acesso passa sempre pelas views de
    omiva/conteudos/midia_protegida.py, que checam a posse a cada
    requisição. Por isso url() devolve vazio em vez de um caminho servível.
    """

    @cached_property
    def base_location(self):
        return self._value_or_setting(self._location, settings.MIDIA_PROTEGIDA_ROOT)

    def _clear_cached_properties(self, setting, **kwargs):
        super()._clear_cached_properties(setting, **kwargs)
        if setting == "MIDIA_PROTEGIDA_ROOT":
            self.__dict__.pop("base_location", None)
            self.__dict__.pop("location", None)

    def url(self, name):
        return ""


def storage_midia_protegida():
    return storages["midia_protegida"]


def caminho_local(nome):
    """Caminho absoluto de `nome` no disco, para programas externos (ffmpeg,
    ffprobe) que não falam com o storage do Django."""
    return Path(storage_midia_protegida().path(nome))


def apagar_midia_de_video(nome):
    """Remove o diretório de um vídeo (original + HLS) depois do commit.

    `nome` é o `video_url.name`.
    """
    if not nome:
        return
    storage = storage_midia_protegida()
    diretorio = caminho_local(posixpath.dirname(nome))
    raiz = caminho_local("videos")
    if diretorio.parent != raiz:
        # Caminho fora do padrão videos/<uuid>/original.ext: apaga só o
        # arquivo, nunca um diretório compartilhado.
        storage.delete(nome)
        return
    transaction.on_commit(lambda: shutil.rmtree(diretorio, ignore_errors=True))


def apagar_arquivo(nome):
    """Remove um arquivo da mídia protegida depois do commit (se a
    transação voltar atrás, o registro continua e o arquivo também)."""
    if not nome:
        return
    transaction.on_commit(lambda: storage_midia_protegida().delete(nome))


def gravar_parte(nome, inicio, parte):
    """Grava `parte` (um UploadedFile) em `nome` a partir do byte `inicio`,
    descartando o que houver depois dele.

    Quem chama garante, sob lock, que `inicio` é o total já confirmado: uma
    parte que caiu no meio da gravação é sobrescrita quando reenviada.
    """
    caminho = caminho_local(nome)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("r+b" if caminho.exists() else "wb") as destino:
        destino.seek(inicio)
        destino.truncate()
        for pedaco in parte.chunks():
            destino.write(pedaco)
    caminho.chmod(_permissoes_de_arquivo())


def mover(origem, destino):
    """Move `origem` para `destino` (nomes da mídia protegida), criando o
    diretório de destino. Usado para transformar um envio completo no
    arquivo definitivo sem copiar gigabytes."""
    caminho_destino = caminho_local(destino)
    caminho_destino.parent.mkdir(parents=True, exist_ok=True)
    os.replace(caminho_local(origem), caminho_destino)


def apagar_agora(nome):
    """Remove `nome` da mídia protegida na hora, fora de transação (limpeza
    de envios abandonados)."""
    if nome:
        storage_midia_protegida().delete(nome)


def _permissoes_de_arquivo():
    return storage_midia_protegida().file_permissions_mode or 0o644


def resposta_de_entrega(nome, *, content_type):
    """Resposta que entrega o arquivo `nome`: em produção, o nginx o lê do
    disco (X-Accel-Redirect para o location `internal`); sem ele, o próprio
    Django o envia."""
    if settings.MIDIA_PROTEGIDA_USAR_X_ACCEL:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = (
            f"{settings.MIDIA_PROTEGIDA_X_ACCEL_PREFIX}{quote(nome)}"
        )
        return response
    return FileResponse(
        storage_midia_protegida().open(nome, "rb"), content_type=content_type
    )
