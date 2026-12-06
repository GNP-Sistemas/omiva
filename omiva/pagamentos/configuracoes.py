from dataclasses import dataclass
from functools import partial

from django import forms
from django.db import transaction

from omiva.core.configuracoes import AbaConfiguracao
from omiva.core.configuracoes import registrar_aba
from omiva.core.configuracoes import registrar_tarefa
from omiva.core.models import ConfiguracaoPagamentos
from omiva.financeiro.services import contagem_produtores_com_conta
from omiva.pagamentos.gateways import gateways_disponiveis


class ConfiguracaoPagamentosForm(forms.ModelForm):
    """Aba "Pagamentos": o gateway padrão só aceita um provedor disponível
    (registrado, com as capacidades e os segredos), e cada opção mostra
    quantos produtores já têm conta de recebimento nele. Trocar um gateway
    já escolhido exige confirmação: os produtos de quem não tem conta no
    gateway novo saem da venda até a conta ser criada."""

    gateway_padrao = forms.ChoiceField(required=False)
    confirmar_troca = forms.BooleanField(
        required=False,
        label="Confirmo a troca do gateway padrão",
        help_text=(
            "Ao trocar, os produtos de quem ainda não tem conta de recebimento no "
            "gateway novo saem da venda até a conta ser criada (o sistema a cria "
            "em seguida, para cada produtor). Os pagamentos já feitos continuam no "
            "gateway antigo."
        ),
    )
    field_order = ["gateway_padrao", "confirmar_troca"]

    class Meta:
        model = ConfiguracaoPagamentos
        fields = [
            "gateway_padrao",
            "taxa_percentual",
            "taxa_fixa",
            "juros_mensal",
            "valor_minimo_parcela",
            "taxa_saque",
            "saque_minimo",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.disponiveis = gateways_disponiveis()
        campo_modelo = ConfiguracaoPagamentos._meta.get_field("gateway_padrao")
        campo = self.fields["gateway_padrao"]
        campo.label = campo_modelo.verbose_name.capitalize()
        campo.help_text = campo_modelo.help_text
        escolhas = [("", "Nenhum (nada fica à venda)")]
        for provedor, classe in self.disponiveis.items():
            com_conta, total = contagem_produtores_com_conta(provedor)
            escolhas.append(
                (
                    provedor,
                    f"{classe.nome}: {com_conta} de {total} produtores com conta "
                    "de recebimento",
                )
            )
        atual = self.instance.gateway_padrao
        if atual and atual not in self.disponiveis:
            escolhas.append((atual, f"{atual} (indisponível)"))
        campo.choices = escolhas

    def clean_gateway_padrao(self):
        provedor = self.cleaned_data["gateway_padrao"]
        if provedor and provedor not in self.disponiveis:
            msg = (
                "Este gateway não está disponível: falta registrá-lo, configurar os "
                "segredos dele ou ele não tem as capacidades obrigatórias."
            )
            raise forms.ValidationError(msg)
        return provedor

    def clean(self):
        dados = super().clean()
        anterior = self.initial.get("gateway_padrao") or ""
        novo = dados.get("gateway_padrao", anterior)
        if anterior and novo != anterior and not dados.get("confirmar_troca"):
            self.add_error(
                "confirmar_troca",
                "Confirme a troca: os produtos de quem não tem conta no gateway novo "
                "saem da venda.",
            )
        return dados


@dataclass(frozen=True)
class AbaPagamentos(AbaConfiguracao):
    def criar_form(self, data=None):
        return ConfiguracaoPagamentosForm(
            data, instance=ConfiguracaoPagamentos.carregar(), prefix=self.slug
        )

    def salvar(self, form, usuario):
        # Import tardio: financeiro.tasks importa os services, que importam
        # este app.
        from omiva.financeiro.tasks import criar_contas_do_gateway

        anterior = form.initial.get("gateway_padrao") or ""
        super().salvar(form, usuario)
        novo = form.cleaned_data["gateway_padrao"]
        if novo and novo != anterior:
            transaction.on_commit(partial(criar_contas_do_gateway.delay, novo))


registrar_aba(
    AbaPagamentos(
        slug="pagamentos",
        titulo="Pagamentos",
        ordem=25,
        modelo=ConfiguracaoPagamentos,
    )
)

# Tarefas criadas em pagamentos/migrations/0002_agendar_tarefas.py, na ordem
# em que aparecem no painel.
registrar_tarefa(
    "pagamentos-reconciliar-pendentes",
    "Conferir pagamentos pendentes",
    "Consulta o gateway de pagamento sobre pagamentos pendentes cujo aviso não chegou e "
    "atualiza o status.",
)
registrar_tarefa(
    "pagamentos-cancelar-pedidos-vencidos",
    "Cancelar pedidos vencidos",
    "Cancela os pedidos cujo prazo de pagamento venceu sem pagamento e libera "
    "o cupom usado neles.",
)
registrar_tarefa(
    "pagamentos-reconciliar-estornos-disputas",
    "Conferir estornos e contestações",
    "Confere, pagamento a pagamento, estornos e contestações dos últimos 120 "
    "dias que o gateway não avisou. Consulta mais pesada, pensada para rodar "
    "uma vez por dia.",
)
