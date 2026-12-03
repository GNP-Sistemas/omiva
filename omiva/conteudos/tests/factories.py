from __future__ import annotations

from decimal import Decimal

import factory
from factory import SubFactory
from factory.django import DjangoModelFactory
from factory.django import FileField

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.models import ProdutoUsuario
from omiva.conteudos.models import Video
from omiva.usuarios.tests.factories import ProdutorFactory
from omiva.usuarios.tests.factories import UsuarioFactory


class ProdutoFactory(DjangoModelFactory):
    """Curso publicado e com preço: à venda, salvo quando o teste muda."""

    produtor = SubFactory(ProdutorFactory)
    tipo = Produto.Tipo.CURSO
    nome = factory.Sequence(lambda n: f"Produto {n}")
    descricao = factory.Faker("paragraph")
    preco = Decimal("100.00")
    publicado = True

    class Meta:
        model = Produto


class EbookFactory(ProdutoFactory):
    tipo = Produto.Tipo.EBOOK
    nome = factory.Sequence(lambda n: f"E-book {n}")


class ModuloFactory(DjangoModelFactory):
    produto = SubFactory(ProdutoFactory)
    nome = factory.Sequence(lambda n: f"Módulo {n}")

    class Meta:
        model = Modulo


class AulaFactory(DjangoModelFactory):
    modulo = SubFactory(ModuloFactory)
    nome = factory.Sequence(lambda n: f"Aula {n}")
    descricao = factory.Faker("paragraph")

    class Meta:
        model = Aula


class ArquivoFactory(DjangoModelFactory):
    produto = SubFactory(EbookFactory)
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


class ProdutoUsuarioFactory(DjangoModelFactory):
    usuario = SubFactory(UsuarioFactory)
    produto = SubFactory(ProdutoFactory)

    class Meta:
        model = ProdutoUsuario
