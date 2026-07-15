from django import forms

from .models import Aula
from .models import Modulo


class ModuloForm(forms.ModelForm):
    class Meta:
        model = Modulo
        fields = ["nome", "descricao", "foto"]


class AulaForm(forms.ModelForm):
    class Meta:
        model = Aula
        fields = ["modulo", "nome", "descricao", "arquivos"]
