import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    dependencies = [
        ("conteudos", "0015_um_video_por_aula_dados"),
    ]

    operations = [
        migrations.AlterField(
            model_name="video",
            name="aula",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="video",
                to="conteudos.aula",
            ),
        ),
    ]
