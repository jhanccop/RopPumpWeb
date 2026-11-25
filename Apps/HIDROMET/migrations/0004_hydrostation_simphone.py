import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hidromet', '0003_split_wind_sensor'),
    ]

    operations = [
        migrations.AddField(
            model_name='hydrostation',
            name='SimPhone',
            field=models.CharField(
                blank=True, null=True, max_length=20,
                verbose_name='N° celular del chip',
                help_text='Opcional. Solo si la estación se comunica por chip celular (GSM/LTE).',
                validators=[django.core.validators.RegexValidator(
                    '^\\+?[0-9 ()-]{6,19}$',
                    'Ingresa un número válido, p. ej. +51 987 654 321.')],
            ),
        ),
    ]
