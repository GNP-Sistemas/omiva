import django.db.models.deletion
from django.db import migrations
from django.db import models


def apagar_cupons_sem_produtor(apps, schema_editor):
    """Cupons globais da staff deixam de existir (issue #5): todo cupom é
    de um produtor. Nenhum ambiente com dados reais tem cupom antes desta
    migration (o omiva_prod nunca subiu); os de desenvolvimento são
    apagados, com os descontos de pedido que os usavam."""
    Cupom = apps.get_model("vendas", "Cupom")
    PedidoDesconto = apps.get_model("vendas", "PedidoDesconto")
    PedidoDesconto.objects.filter(cupom__produtor__isnull=True).delete()
    Cupom.objects.filter(produtor__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0002_envio"),
        ("usuarios", "0002_papeis_e_dados_cadastrais"),
        ("vendas", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="cupom",
            options={"verbose_name": "cupom", "verbose_name_plural": "cupons"},
        ),
        migrations.AddField(
            model_name="cupom",
            name="produtor",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="cupons",
                to="usuarios.produtor",
            ),
        ),
        migrations.RunPython(apagar_cupons_sem_produtor, migrations.RunPython.noop),
    ]
