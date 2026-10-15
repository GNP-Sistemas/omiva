from django import forms
from django.db.models import fields as model_fields
from django.forms import inlineformset_factory
from django.forms import modelformset_factory

from gnp_lms.conteudos.models import Arquivo
from gnp_lms.conteudos.models import Modulo
from gnp_lms.conteudos.models import Pacote
from gnp_lms.usuarios.models import Usuario
from gnp_lms.vendas.models import Cupom
from gnp_lms.vendas.models import PedidoItem
from gnp_lms.vendas.models import Promocao
from gnp_lms.vendas.models import PromocaoItem

_DATA_WIDGETS = {
    "data_inicio": forms.DateTimeInput(attrs={"type": "datetime-local"}),
    "data_fim": forms.DateTimeInput(attrs={"type": "datetime-local"}),
}


def _validar_periodo_e_valor(cleaned_data, add_error):
    data_inicio = cleaned_data.get("data_inicio")
    data_fim = cleaned_data.get("data_fim")
    if data_inicio and data_fim and data_fim <= data_inicio:
        add_error("data_fim", "A data de fim deve ser posterior à data de início.")

    tipo = cleaned_data.get("tipo")
    valor = cleaned_data.get("valor")
    if valor is not None and valor <= 0:
        add_error("valor", "O valor deve ser maior que zero.")
    elif tipo == "percentual" and valor is not None and valor > 100:
        add_error("valor", "Um desconto percentual não pode ser maior que 100.")


class CupomForm(forms.ModelForm):
    class Meta:
        model = Cupom
        fields = [
            "codigo",
            "tipo",
            "valor",
            "data_inicio",
            "data_fim",
            "uso_maximo",
            "ativo",
        ]
        widgets = _DATA_WIDGETS

    def clean(self):
        cleaned_data = super().clean()
        _validar_periodo_e_valor(cleaned_data, self.add_error)
        return cleaned_data


class PromocaoForm(forms.ModelForm):
    """Dados da promoção. Os produtos aos quais ela se aplica são editados
    na mesma tela pelo PromocaoItemFormSet."""

    class Meta:
        model = Promocao
        fields = [
            "nome",
            "descricao",
            "tipo",
            "valor",
            "data_inicio",
            "data_fim",
            "ativo",
        ]
        widgets = _DATA_WIDGETS

    def clean(self):
        cleaned_data = super().clean()
        _validar_periodo_e_valor(cleaned_data, self.add_error)
        return cleaned_data


# Tipos de produto na ordem dos grupos do select (ver ProdutoChoiceField).
_TIPOS_PRODUTO = (
    ("modulo", "Módulos", Modulo),
    ("arquivo", "Arquivos", Arquivo),
    ("pacote", "Pacotes", Pacote),
)


def carregar_produtos():
    """Todos os módulos, arquivos e pacotes, por nome, agrupados por tipo,
    com as promoções pré-carregadas (o select mostra `preco_promocional`).
    Inclui os que não estão à venda: o admin pode dar um de cortesia."""
    return [
        (rotulo, list(modelo.objects.com_promocao().order_by("nome", "pk")))
        for _tipo, rotulo, modelo in _TIPOS_PRODUTO
    ]


def valor_do_produto(produto):
    """Valor da opção do produto no select: "tipo:pk" (ex.: "modulo:12")."""
    return f"{produto.tipo_produto}:{produto.pk}"


class ProdutoSelect(forms.Select):
    """Select com o preço promocional de cada produto em `data-preco`, lido
    pelo itens_formset.js para a prévia do total (só exibição)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.precos = {}

    def create_option(self, name, value, *args, **kwargs):
        opcao = super().create_option(name, value, *args, **kwargs)
        preco = self.precos.get(str(value))
        if preco is not None:
            opcao["attrs"]["data-preco"] = str(preco)
        return opcao


class ProdutoChoiceField(forms.ChoiceField):
    """Um único campo para escolher um módulo, um arquivo ou um pacote: select
    agrupado por tipo com valor "tipo:pk". `clean` devolve a instância do
    produto. As opções vêm de `definir_produtos` (ver carregar_produtos)."""

    widget = ProdutoSelect

    def __init__(self, **kwargs):
        kwargs.setdefault("label", "Produto")
        super().__init__(**kwargs)
        self.widget.attrs["class"] = "form-select"
        self.produtos_por_valor = {}

    def definir_produtos(self, grupos):
        self.produtos_por_valor = {}
        choices = [("", model_fields.BLANK_CHOICE_LABEL)]
        for rotulo, produtos in grupos:
            opcoes = []
            for produto in produtos:
                valor = valor_do_produto(produto)
                self.produtos_por_valor[valor] = produto
                nome = str(produto)
                if not produto.a_venda:
                    nome += " (fora de venda)"
                opcoes.append((valor, nome))
            if opcoes:
                choices.append((rotulo, opcoes))
        self.choices = choices
        self.widget.precos = {
            valor: produto.preco_promocional
            for valor, produto in self.produtos_por_valor.items()
        }

    def clean(self, value):
        valor = super().clean(value)
        return self.produtos_por_valor.get(valor)


class ProdutoRefForm(forms.ModelForm):
    """Linha de item (ProdutoRefBase) com o campo único `produto`, que vira o
    FK certo (modulo, arquivo ou pacote) da instância. Quem monta várias
    linhas passa `produtos` (carregar_produtos) para não repetir as consultas
    em cada uma."""

    produto = ProdutoChoiceField()

    class Meta:
        fields = []

    def __init__(self, *args, produtos=None, **kwargs):
        super().__init__(*args, **kwargs)
        if produtos is None:
            produtos = carregar_produtos()
        self.fields["produto"].definir_produtos(produtos)
        if self.instance.produto is not None:
            self.initial.setdefault("produto", valor_do_produto(self.instance.produto))

    def _post_clean(self):
        produto = self.cleaned_data.get("produto")
        if produto is None:
            # O campo já tem o erro; a validação do modelo ("exatamente um
            # produto") só o repetiria em campos que este form não tem.
            return
        for tipo, _rotulo, _modelo in _TIPOS_PRODUTO:
            setattr(
                self.instance, tipo, produto if tipo == produto.tipo_produto else None
            )
        super()._post_clean()


class ProdutoRefFormSetMixin:
    """Formset de ProdutoRefForm: carrega os produtos uma vez para todas as
    linhas e recusa o mesmo produto em duas linhas, com o erro na repetida."""

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        if not hasattr(self, "_produtos"):
            self._produtos = carregar_produtos()
        kwargs["produtos"] = self._produtos
        return kwargs

    def clean(self):
        super().clean()
        vistos = set()
        for form in self.forms:
            if not form.cleaned_data or self._should_delete_form(form):
                continue
            produto = form.cleaned_data.get("produto")
            if produto is None:
                continue
            if produto in vistos:
                form.add_error("produto", "Este produto já está em outra linha.")
            vistos.add(produto)


class PromocaoItemForm(ProdutoRefForm):
    class Meta(ProdutoRefForm.Meta):
        model = PromocaoItem


class BasePromocaoItemFormSet(ProdutoRefFormSetMixin, forms.BaseInlineFormSet):
    pass


PromocaoItemFormSet = inlineformset_factory(
    Promocao,
    PromocaoItem,
    form=PromocaoItemForm,
    formset=BasePromocaoItemFormSet,
    extra=1,
    can_delete=True,
)


class CarrinhoCupomForm(forms.Form):
    """Formulário simples para aplicar um cupom ao carrinho (não é ModelForm:
    a validação de negócio — ativo, período, uso máximo — é feita na view,
    que já tem acesso ao carrinho para calcular o valor do desconto).
    """

    codigo = forms.CharField(max_length=50)


class PedidoAdminForm(forms.Form):
    """Dados do pedido em si (fora dos itens) para PedidoAdminCriarView."""

    usuario = forms.ModelChoiceField(queryset=Usuario.objects.all(), label="Usuário")
    pular_pagamento = forms.BooleanField(
        required=False,
        label="Pular pagamento (marcar como pago sem cobrar no gateway)",
    )


class PedidoItemAdminForm(ProdutoRefForm):
    class Meta(ProdutoRefForm.Meta):
        model = PedidoItem


class BasePedidoItemFormSet(ProdutoRefFormSetMixin, forms.BaseModelFormSet):
    pass


# Usado por PedidoAdminCriarView para montar as linhas de item do pedido.
# queryset=PedidoItem.objects.none() é passado na view: este formset só cria
# itens novos, nunca edita/lista os existentes. Por isso não tem DELETE: a
# linha removida na tela sai do POST (itens_formset.js).
PedidoItemFormSet = modelformset_factory(
    PedidoItem,
    form=PedidoItemAdminForm,
    formset=BasePedidoItemFormSet,
    extra=1,
)
