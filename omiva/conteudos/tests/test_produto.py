"""Modelo do produto: regra de "à venda", slug, suspensão e a estrutura do
curso (módulos, aulas e arquivos de um produto só)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.utils import timezone

from omiva.conteudos.models import Arquivo
from omiva.conteudos.models import Aula
from omiva.conteudos.models import Modulo
from omiva.conteudos.models import Produto
from omiva.conteudos.tests.factories import ArquivoFactory
from omiva.conteudos.tests.factories import AulaFactory
from omiva.conteudos.tests.factories import EbookFactory
from omiva.conteudos.tests.factories import ModuloFactory
from omiva.conteudos.tests.factories import ProdutoFactory
from omiva.conteudos.tests.factories import ProdutoUsuarioFactory
from omiva.core.models import ConfiguracaoPagamentos
from omiva.core.models import ConfiguracaoVendas
from omiva.financeiro.tests.factories import ContaRecebimentoFactory
from omiva.pagamentos.gateways import SituacaoRecebedor
from omiva.usuarios.tests.factories import ProdutorFactory

pytestmark = pytest.mark.django_db


def _suspenso():
    produto = ProdutoFactory()
    produto.suspender("Denúncia")
    return produto


def _com_conta(situacao=SituacaoRecebedor.ATIVA, provedor="falso"):
    produto = ProdutoFactory(produtor__conta_recebimento=False)
    ContaRecebimentoFactory(
        usuario=produto.produtor.usuario, situacao=situacao, provedor=provedor
    )
    return produto


def _sem_gateway_padrao():
    produto = ProdutoFactory()
    ConfiguracaoPagamentos.objects.update_or_create(
        pk=1, defaults={"gateway_padrao": ""}
    )
    return produto


FORA_DE_VENDA = {
    "rascunho": lambda: ProdutoFactory(publicado=False),
    "suspenso": _suspenso,
    "preco_zero": lambda: ProdutoFactory(preco=Decimal("0.00")),
    "dono_inativo": lambda: ProdutoFactory(produtor__usuario__is_active=False),
    "dono_sem_conta": lambda: ProdutoFactory(produtor__conta_recebimento=False),
    "conta_recusada": lambda: _com_conta(SituacaoRecebedor.RECUSADA),
    "conta_em_outro_gateway": lambda: _com_conta(provedor="outro"),
    "sem_gateway_padrao": _sem_gateway_padrao,
}


class TestAVenda:
    @pytest.mark.parametrize("fabricar", [ProdutoFactory, EbookFactory])
    def test_publicado_com_preco_e_dono_ativo_esta_a_venda(self, fabricar):
        produto = fabricar()

        assert produto.a_venda
        assert list(Produto.objects.a_venda()) == [produto]

    def test_conta_em_verificacao_ja_vende(self):
        """Decisão 12 da #6: a conta pendente de verificação não segura a
        venda; só o repasse espera a conta ativa."""
        produto = _com_conta(SituacaoRecebedor.PENDENTE)

        assert produto.a_venda
        assert list(Produto.objects.a_venda()) == [produto]

    @pytest.mark.parametrize(
        "fabricar", FORA_DE_VENDA.values(), ids=FORA_DE_VENDA.keys()
    )
    def test_fora_de_venda(self, fabricar):
        produto = fabricar()

        assert not produto.a_venda
        assert not Produto.objects.a_venda().exists()

    def test_produto_novo_nasce_rascunho(self):
        assert Produto().publicado is False
        assert Produto().em_alta is False


class TestSlug:
    def test_gerado_do_nome(self):
        assert ProdutoFactory(nome="Curso de Excel Avançado").slug == (
            "curso-de-excel-avancado"
        )

    def test_nome_repetido_ganha_sufixo(self):
        primeiro = ProdutoFactory(nome="Excel")
        segundo = ProdutoFactory(nome="Excel")
        terceiro = ProdutoFactory(nome="Excel")

        assert [primeiro.slug, segundo.slug, terceiro.slug] == [
            "excel",
            "excel-2",
            "excel-3",
        ]

    def test_nao_muda_quando_o_nome_muda(self):
        produto = ProdutoFactory(nome="Excel")
        produto.nome = "Planilhas"
        produto.save()

        produto.refresh_from_db()
        assert produto.slug == "excel"

    def test_nome_sem_letras_vira_produto(self):
        assert ProdutoFactory(nome="!!!").slug == "produto"


class TestSuspensao:
    def test_suspender_registra_motivo_e_data(self):
        produto = ProdutoFactory()
        antes = timezone.now()

        produto.suspender("  Conteúdo copiado  ")

        produto.refresh_from_db()
        assert produto.suspenso
        assert produto.motivo_suspensao == "Conteúdo copiado"
        assert produto.suspenso_em >= antes

    def test_suspender_exige_motivo(self):
        produto = ProdutoFactory()

        with pytest.raises(ValidationError):
            produto.suspender("   ")

        produto.refresh_from_db()
        assert not produto.suspenso

    def test_reativar_limpa_a_suspensao(self):
        produto = _suspenso()

        produto.reativar()

        produto.refresh_from_db()
        assert not produto.suspenso
        assert produto.motivo_suspensao == ""
        assert produto.suspenso_em is None
        assert produto.a_venda

    def test_banco_recusa_suspenso_sem_data(self):
        with pytest.raises(IntegrityError):
            ProdutoFactory(suspenso=True)


class TestDono:
    def test_produtor_com_produto_nao_pode_ser_apagado(self):
        produto = ProdutoFactory()

        with pytest.raises(ProtectedError):
            produto.produtor.delete()

    def test_produto_com_comprador_nao_pode_ser_apagado(self):
        posse = ProdutoUsuarioFactory()

        with pytest.raises(ProtectedError):
            posse.produto.delete()

    def test_produtor_tem_varios_produtos(self):
        produtor = ProdutorFactory()
        ProdutoFactory.create_batch(2, produtor=produtor)

        assert produtor.produtos.count() == 2


class TestEstruturaDoCurso:
    def test_modulos_e_aulas_saem_na_ordem(self):
        curso = ProdutoFactory()
        segundo = ModuloFactory(produto=curso, ordem=2)
        primeiro = ModuloFactory(produto=curso, ordem=1)
        aula_b = AulaFactory(modulo=primeiro, ordem=2)
        aula_a = AulaFactory(modulo=primeiro, ordem=1)
        aula_c = AulaFactory(modulo=segundo, ordem=0)

        assert list(curso.modulos.all()) == [primeiro, segundo]
        assert list(Aula.objects.filter(modulo__produto=curso)) == [
            aula_a,
            aula_b,
            aula_c,
        ]

    def test_ebook_nao_tem_modulo(self):
        modulo = Modulo(produto=EbookFactory(), nome="Capítulo 1")

        with pytest.raises(ValidationError) as erro:
            modulo.full_clean()

        assert "produto" in erro.value.message_dict

    @pytest.mark.parametrize("factory", [ProdutoFactory, EbookFactory])
    def test_tipo_nao_muda_depois_de_criado(self, factory):
        produto = factory()
        produto.tipo = Produto.Tipo.EBOOK if produto.eh_curso else Produto.Tipo.CURSO

        with pytest.raises(ValidationError) as erro:
            produto.full_clean()

        assert "tipo" in erro.value.message_dict

    def test_curso_com_modulo_nao_vira_ebook(self):
        curso = ModuloFactory().produto
        curso.tipo = Produto.Tipo.EBOOK

        with pytest.raises(ValidationError) as erro:
            curso.full_clean()

        assert "tipo" in erro.value.message_dict

    def test_aula_muda_de_modulo_no_mesmo_curso(self):
        aula = AulaFactory()
        outro_modulo = ModuloFactory(produto=aula.modulo.produto)

        aula.modulo = outro_modulo
        aula.full_clean()
        aula.save()

        assert Aula.objects.get(pk=aula.pk).modulo == outro_modulo

    def test_aula_nao_vai_para_outro_curso(self):
        aula = AulaFactory()
        modulo_original = aula.modulo
        aula.modulo = ModuloFactory()

        with pytest.raises(ValidationError) as erro:
            aula.save()

        assert "modulo" in erro.value.message_dict
        assert Aula.objects.get(pk=aula.pk).modulo == modulo_original

    def test_salvar_aula_sem_mexer_no_modulo_nao_confere(
        self, django_assert_num_queries
    ):
        aula = AulaFactory()
        aula.nome = "Outro nome"

        with django_assert_num_queries(1):
            aula.save(update_fields=["nome"])

    def test_arquivo_de_aula_do_mesmo_produto(self):
        aula = AulaFactory()

        arquivo = ArquivoFactory(produto=aula.modulo.produto, aula=aula)

        assert list(aula.arquivos.all()) == [arquivo]

    def test_arquivo_nao_aponta_para_aula_de_outro_produto(self):
        with pytest.raises(ValidationError) as erro:
            ArquivoFactory(produto=ProdutoFactory(), aula=AulaFactory())

        assert "aula" in erro.value.message_dict

    def test_apagar_o_curso_apaga_modulos_aulas_e_arquivos(self):
        aula = AulaFactory()
        curso = aula.modulo.produto
        ArquivoFactory(produto=curso, aula=aula)

        curso.delete()

        assert not Modulo.objects.exists()
        assert not Aula.objects.exists()
        assert not Arquivo.objects.exists()


class TestPublicacao:
    """Requisitos para publicar (#5): preço mínimo do painel, descrição,
    capa e ao menos uma aula (curso) ou um arquivo (e-book)."""

    def _curso_pronto(self, **kwargs):
        curso = ProdutoFactory(
            publicado=False, foto="produtos/fotos/capa.png", **kwargs
        )
        AulaFactory(modulo=ModuloFactory(produto=curso))
        return curso

    def test_curso_completo_nao_tem_pendencias(self):
        assert self._curso_pronto().pendencias_para_publicar() == []

    def test_lista_tudo_o_que_falta(self):
        curso = ProdutoFactory(publicado=False, preco=Decimal("0"), descricao=" ")

        assert curso.pendencias_para_publicar() == [
            "Defina um preço de pelo menos R$ 5,00.",
            "Escreva a descrição.",
            "Envie a imagem de capa.",
            "Cadastre ao menos uma aula.",
        ]

    def test_ebook_precisa_de_arquivo(self):
        ebook = EbookFactory(publicado=False, foto="produtos/fotos/capa.png")
        assert ebook.pendencias_para_publicar() == ["Envie ao menos um arquivo."]

        ArquivoFactory(produto=ebook)

        assert ebook.pendencias_para_publicar() == []

    def test_preco_minimo_vem_do_painel(self):
        configuracao = ConfiguracaoVendas.carregar()
        configuracao.preco_minimo_produto = Decimal("150.00")
        configuracao.save()

        assert self._curso_pronto().pendencias_para_publicar() == [
            "Defina um preço de pelo menos R$ 150,00."
        ]

    def test_publicar_com_pendencia_nao_publica(self):
        curso = ProdutoFactory(publicado=False)

        with pytest.raises(ValidationError):
            curso.publicar()

        curso.refresh_from_db()
        assert not curso.publicado

    def test_publicar_e_despublicar(self):
        curso = self._curso_pronto()

        curso.publicar()
        assert Produto.objects.a_venda().filter(pk=curso.pk).exists()

        curso.despublicar()
        assert not Produto.objects.a_venda().filter(pk=curso.pk).exists()

    def test_tem_vendas(self):
        curso = ProdutoFactory()
        assert not curso.tem_vendas

        ProdutoUsuarioFactory(produto=curso)

        assert curso.tem_vendas
