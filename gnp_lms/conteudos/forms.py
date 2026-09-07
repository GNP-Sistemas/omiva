from django import forms

from .models import Arquivo
from .models import Aula
from .models import Modulo


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            result = [single_file_clean(d, initial) for d in data]
        else:
            result = [single_file_clean(data, initial)]
        return result


class ModuloForm(forms.ModelForm):
    arquivos = MultipleFileField(required=False)

    class Meta:
        model = Modulo
        fields = ["nome", "descricao", "foto", "preco", "em_alta"]


class AulaForm(forms.ModelForm):
    arquivos = MultipleFileField(required=False)
    video = forms.FileField(
        required=False, widget=forms.ClearableFileInput(attrs={"accept": "video/*"})
    )

    class Meta:
        model = Aula
        fields = ["modulo", "nome", "descricao"]


class ArquivoForm(forms.ModelForm):
    modulos = forms.ModelMultipleChoiceField(
        queryset=Modulo.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    aulas = forms.ModelMultipleChoiceField(
        queryset=Aula.objects.all(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = Arquivo
        fields = ["nome", "arquivo_url", "preco", "disponivel_avulso"]
