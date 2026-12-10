from django import forms


class MotivoForm(forms.Form):
    """Motivo da suspensão (obrigatório) ou da reativação (opcional) no
    painel da equipe. O texto vai no e-mail ao atingido."""

    motivo = forms.CharField(
        label="Motivo",
        widget=forms.Textarea(attrs={"rows": 4, "class": "form-control"}),
        help_text="Fica no registro e vai no e-mail a quem foi atingido.",
    )

    def __init__(self, *args, obrigatorio=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["motivo"].required = obrigatorio
        if not obrigatorio:
            self.fields["motivo"].label = "Motivo (opcional)"


class NotaConferenciaForm(forms.Form):
    nota = forms.CharField(
        label="O que foi conferido",
        widget=forms.Textarea(attrs={"rows": 4, "class": "form-control"}),
        help_text=(
            "Ex.: a diferença é um estorno que o gateway ainda não descontou. "
            "A conferência é definitiva."
        ),
    )
