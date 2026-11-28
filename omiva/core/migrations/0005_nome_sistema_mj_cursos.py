from django.db import migrations
from django.db import models

NOME_ANTIGO = "JM Cursos"
NOME_NOVO = "MJ Cursos"


def renomear(apps, schema_editor, de, para):
    """Troca só o registro que ainda tem o nome padrão; um nome já
    personalizado no painel fica como está."""
    ConfiguracaoSistema = apps.get_model("core", "ConfiguracaoSistema")
    ConfiguracaoSistema.objects.filter(nome_sistema=de).update(nome_sistema=para)


def avancar(apps, schema_editor):
    renomear(apps, schema_editor, NOME_ANTIGO, NOME_NOVO)


def reverter(apps, schema_editor):
    renomear(apps, schema_editor, NOME_NOVO, NOME_ANTIGO)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0004_configuracaosistema_singleton"),
    ]

    operations = [
        migrations.AlterField(
            model_name="configuracaosistema",
            name="nome_sistema",
            field=models.CharField(
                default="MJ Cursos",
                help_text="Exibido no título das páginas e na barra de navegação.",
                max_length=255,
                verbose_name="Nome do sistema",
            ),
        ),
        migrations.RunPython(avancar, reverter),
    ]
