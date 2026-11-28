from __future__ import annotations

import factory
from factory import SubFactory
from factory.django import DjangoModelFactory
from factory.django import FileField

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import ArquivoUsuario
from omiva.conteudos.models import Aula
from omiva.conteudos.models import AulaUsuario
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import ModuloUsuario
from omiva.conteudos.models import Pacote
from omiva.conteudos.models import Video
from omiva.usuarios.tests.factories import UsuarioFactory


class ModuloFactory(DjangoModelFactory):
    nome = factory.Sequence(lambda n: f"Módulo {n}")
    descricao = factory.Faker("paragraph")

    class Meta:
        model = Modulo


class AulaFactory(DjangoModelFactory):
    modulo = SubFactory(ModuloFactory)
    nome = factory.Sequence(lambda n: f"Aula {n}")
    descricao = factory.Faker("paragraph")

    class Meta:
        model = Aula


class ArquivoFactory(DjangoModelFactory):
    nome = factory.Sequence(lambda n: f"Arquivo {n}")
    arquivo_url = FileField(filename="arquivo.pdf")

    class Meta:
        model = Arquivo


class VideoFactory(DjangoModelFactory):
    aula = SubFactory(AulaFactory)
    nome = factory.Sequence(lambda n: f"Vídeo {n}")
    video_url = FileField(filename="video.mp4")

    class Meta:
        model = Video


class ModuloUsuarioFactory(DjangoModelFactory):
    usuario = SubFactory(UsuarioFactory)
    modulo = SubFactory(ModuloFactory)

    class Meta:
        model = ModuloUsuario


class AulaUsuarioFactory(DjangoModelFactory):
    usuario = SubFactory(UsuarioFactory)
    aula = SubFactory(AulaFactory)

    class Meta:
        model = AulaUsuario


class ArquivoUsuarioFactory(DjangoModelFactory):
    usuario = SubFactory(UsuarioFactory)
    arquivo = SubFactory(ArquivoFactory)

    class Meta:
        model = ArquivoUsuario


class PacoteFactory(DjangoModelFactory):
    nome = factory.Sequence(lambda n: f"Pacote {n}")
    descricao = factory.Faker("paragraph")

    class Meta:
        model = Pacote
