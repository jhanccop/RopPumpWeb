from django.db import migrations, models
from django.db.models import F


def copy_wind_direction(apps, schema_editor):
    # Las estaciones que ya tenían "Sensor Viento" medían velocidad y dirección
    HydroStation = apps.get_model('hidromet', 'HydroStation')
    HydroStation.objects.update(HasWindDirection=F('HasWindSpeed'))


class Migration(migrations.Migration):

    dependencies = [
        ('hidromet', '0002_level_tare_raw_distance'),
    ]

    operations = [
        migrations.RenameField(
            model_name='hydrostation',
            old_name='HasWind',
            new_name='HasWindSpeed',
        ),
        migrations.AlterField(
            model_name='hydrostation',
            name='HasWindSpeed',
            field=models.BooleanField(default=False, verbose_name='Sensor Velocidad de Viento'),
        ),
        migrations.AddField(
            model_name='hydrostation',
            name='HasWindDirection',
            field=models.BooleanField(default=False, verbose_name='Sensor Dirección de Viento'),
        ),
        migrations.RunPython(copy_wind_direction, migrations.RunPython.noop),
    ]
