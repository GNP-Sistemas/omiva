# Nome completo único na conta (#30): Usuario.nome vira nome_completo, com a
# validação de nome e sobrenome, e o nome sai dos dados cadastrais.
# Só esquema: não havia nada em produção.

from django.db import migrations
from django.db import models

import omiva.usuarios.validadores


class Migration(migrations.Migration):
    dependencies = [
        ("usuarios", "0004_suspensao_do_produtor"),
    ]

    operations = [
        migrations.RenameField(
            model_name="usuario",
            old_name="nome",
            new_name="nome_completo",
        ),
        migrations.AlterField(
            model_name="usuario",
            name="nome_completo",
            field=models.CharField(
                blank=True,
                max_length=255,
                validators=[omiva.usuarios.validadores.validar_nome_completo],
                verbose_name="Nome completo",
            ),
        ),
        migrations.RemoveField(
            model_name="dadoscadastrais",
            name="nome_completo",
        ),
    ]
