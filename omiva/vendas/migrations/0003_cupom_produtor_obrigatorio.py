from django.db import migrations
from django.db import models
import django.db.models.deletion


# Separada da 0002: no PostgreSQL, apagar linhas e alterar a tabela na mesma
# transação pode falhar com "pending trigger events".
class Migration(migrations.Migration):
    dependencies = [
        ("vendas", "0002_cupom_do_produtor"),
    ]

    operations = [
        migrations.AlterField(
            model_name="cupom",
            name="produtor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="cupons",
                to="usuarios.produtor",
            ),
        ),
        migrations.AddField(
            model_name="cupom",
            name="produtos",
            field=models.ManyToManyField(
                blank=True,
                help_text="Deixe vazio para valer em todos os seus produtos.",
                related_name="cupons",
                to="conteudos.produto",
            ),
        ),
        migrations.AlterField(
            model_name="cupom",
            name="codigo",
            field=models.CharField(max_length=50, verbose_name="Código"),
        ),
        migrations.AddConstraint(
            model_name="cupom",
            constraint=models.UniqueConstraint(
                fields=("produtor", "codigo"),
                name="vendas_cupom_codigo_unico_por_produtor",
            ),
        ),
    ]
