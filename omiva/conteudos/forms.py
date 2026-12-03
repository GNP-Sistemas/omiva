"""Forms da área do produtor (issue #5).

Vídeo e arquivo não chegam pelo POST do form: o navegador os envia antes, em
partes (conteudos/envios.py), e o form recebe só o id do Envio completo.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile

from omiva.conteudos import envios
from omiva.conteudos.models import Produto
from omiva.core.models import ConfiguracaoConteudos
from omiva.core.models import ConfiguracaoVendas

FORMATOS_CAPA = {"JPEG", "PNG", "WEBP"}


class ProdutoForm(forms.ModelForm):
    """Cadastro e edição do produto pelo dono. O tipo só aparece na criação
    (não muda depois); "em alta" e a suspensão são só da staff."""

    class Meta:
        model = Produto
        fields = ["tipo", "nome", "descricao", "foto", "preco"]
        labels = {"foto": "Imagem de capa", "preco": "Preço (R$)"}
        help_texts = {
            "tipo": "Curso tem módulos e aulas; e-book tem arquivos. Não muda depois.",
            "descricao": "Texto simples; as quebras de linha são mantidas.",
        }
        widgets = {
            "descricao": forms.Textarea(attrs={"rows": 6}),
            "foto": forms.ClearableFileInput(
                attrs={"accept": "image/jpeg,image/png,image/webp"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["tipo"]
        self.preco_minimo = ConfiguracaoVendas.carregar().preco_minimo_produto
        valor = f"{self.preco_minimo:.2f}".replace(".", ",")
        self.fields["preco"].help_text = f"Mínimo de R$ {valor}."

    def clean_preco(self):
        preco = self.cleaned_data["preco"]
        if preco is not None and preco < self.preco_minimo:
            valor = f"{self.preco_minimo:.2f}".replace(".", ",")
            msg = f"O preço mínimo é R$ {valor}."
            raise ValidationError(msg)
        return preco

    def clean_foto(self):
        foto = self.cleaned_data.get("foto")
        if not isinstance(foto, UploadedFile):
            return foto
        limite_mb = ConfiguracaoConteudos.carregar().capa_tamanho_maximo_mb
        if foto.size > limite_mb * envios.MB:
            msg = f"A imagem passa do limite de {limite_mb} MB."
            raise ValidationError(msg)
        imagem = getattr(foto, "image", None)
        if imagem is None or imagem.format not in FORMATOS_CAPA:
            msg = "Envie a capa em JPG, PNG ou WebP."
            raise ValidationError(msg)
        return foto
