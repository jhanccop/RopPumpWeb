from django.db import migrations


def fix_icon(apps, schema_editor):
    # fa-water no está en el subconjunto local de Font Awesome; fa-tint (gota) sí
    Application = apps.get_model('users', 'Application')
    Application.objects.filter(Code='hidromet', Icon='fas fa-water').update(Icon='fas fa-tint')


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0006_add_hidromet_application'),
    ]

    operations = [
        migrations.RunPython(fix_icon, migrations.RunPython.noop),
    ]
