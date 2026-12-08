from django import forms

from omiva.conteudos.models import Produto


class ConfiguracaoAfiliacaoForm(forms.ModelForm):
    """Afiliação do produto, na aba "Afiliados" do produtor (#10)."""

    class Meta:
        model = Produto
        fields = [
            "afiliacao",
            "comissao_afiliado",
            "cookie_afiliado_dias",
            "url_pagina_vendas",
        ]
        widgets = {
            "url_pagina_vendas": forms.URLInput(
                attrs={"placeholder": "https://", "inputmode": "url"}
            ),
        }
